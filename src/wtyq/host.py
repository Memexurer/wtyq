from __future__ import annotations

import asyncio
import subprocess
from typing import Self

from ._agent.client import AgentConnection, connect_agent
from ._agent.files import AgentFileSystem
from .commands import CommandResult
from .config import FtpConfig, SftpConfig, SshConfig
from .ftp import FtpFileSystem
from .sftp import SftpFileSystem
from .wrappers import Wrapper, wrap


class RemoteProcess:
    def __init__(self, task: asyncio.Task[CommandResult]) -> None:
        self._task = task

    async def wait(self) -> int:
        return (await self._task).returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        result = await self._task
        return result.stdout, result.stderr

    def terminate(self) -> None:
        self._task.cancel()



class RemoteContext:
    def __init__(self, host: SshHost, context_id: int, wrappers: tuple[Wrapper, ...] = ()) -> None:
        self._host = host
        self.context_id = context_id
        self._wrappers = wrappers
        self.files = AgentFileSystem(host._connection.session, context_id)
        self._owned = context_id != 0
    @property
    def cmd(self):
        from .commands import CommandProvider

        return CommandProvider(self)

    def command(self, *argv: str):
        from .commands import Command

        return Command(self, tuple(argv))
    def __getitem__(self, executable: str):
        return self.command(executable)

    async def interactive(self, *argv: str) -> int:
        return await self._host._connection.session.interactive(self.context_id, argv)

    async def rsync_to_local(self, source: str, destination: str) -> int:
        return await self._host._connection.session.interactive(
            self.context_id, ("rsync",), rsync=(source, destination)
        )

    async def run(
        self,
        *argv: str,
        input: bytes | None = None,
        timeout: float | None = None,
        check: bool = False,
    ) -> CommandResult:
        if not argv or any("\0" in argument for argument in argv):
            raise ValueError("argv must be non-empty and contain no NUL")
        if input is not None:
            raise NotImplementedError("command stdin is not implemented")
        request = self._host._connection.session.request({"op": "run", "context": self.context_id, "argv": argv})
        try:
            value, stdout, stderr = await asyncio.wait_for(request, timeout)
        except TimeoutError as error:
            raise subprocess.TimeoutExpired(argv, timeout or 0.0) from error
        result = CommandResult(argv, int(value["returncode"]), stdout, stderr)
        if check:
            result.check_returncode()
        return result
    async def shell(
        self,
        command: str,
        *,
        timeout: float | None = None,
        check: bool = False,
    ) -> CommandResult:
        """Run a command string through the remote POSIX shell.

        Unlike :meth:`run`, ``command`` is intentionally interpreted by ``sh``;
        use it only for shell syntax such as pipelines and redirections.
        """
        return await self.run("sh", "-c", command, timeout=timeout, check=check)


    async def start(self, *argv: str) -> RemoteProcess:
        return RemoteProcess(asyncio.create_task(self.run(*argv)))

    def context(self, *wrappers: Wrapper) -> _ContextManager:
        return _ContextManager(self, wrappers)

    async def aclose(self) -> None:
        if self._owned:
            await self._host._connection.session.request({"op": "close_context", "context": self.context_id})
            self._owned = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


class _ContextManager:
    def __init__(self, parent: RemoteContext, wrappers: tuple[Wrapper, ...]) -> None:
        self._parent, self._wrappers = parent, wrappers
        self._context: RemoteContext | None = None

    async def __aenter__(self) -> RemoteContext:
        sentinel = "__WTYQ_ARGV__"
        recipes: list[list[str]] = []
        for wrapper in self._wrappers:
            wrapped = tuple(wrapper((sentinel,)))
            if wrapped.count(sentinel) != 1:
                raise ValueError("wrapper must preserve argv exactly once")
            recipes.append(list(wrapped))
        value, _, _ = await self._parent._host._connection.session.request(
            {"op": "open_context", "context": self._parent.context_id, "wrappers": recipes}
        )
        self._context = RemoteContext(self._parent._host, int(value["context"]), self._parent._wrappers + self._wrappers)
        return self._context

    async def __aexit__(self, *_: object) -> None:
        assert self._context is not None
        await self._context.aclose()


class SshHost(RemoteContext):
    def __init__(self, config: SshConfig | str) -> None:
        self.config = SshConfig(config) if isinstance(config, str) else config
        self._connection: AgentConnection

    async def interactive(self, *argv: str, wrappers: tuple[Wrapper, ...] = ()) -> int:
        return await RemoteContext(self, 0).interactive(*wrap(tuple(argv), wrappers))

    async def setup(self) -> Self:
        if not hasattr(self, "_connection"):
            self._connection = await connect_agent(self.config)
            super().__init__(self, 0)
        return self

    async def aclose(self) -> None:
        if hasattr(self, "_connection"):
            connection = self._connection
            del self._connection
            await connection.close()

    async def __aenter__(self) -> Self:
        return await self.setup()

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


class FtpHost:
    def __init__(self, config: FtpConfig) -> None:
        self.config = config
        self.files = FtpFileSystem(self.config)

    async def setup(self) -> Self:
        await self.files.setup()
        return self

    async def aclose(self) -> None:
        await self.files.aclose()

    async def __aenter__(self) -> Self:
        return await self.setup()

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


class SftpHost:
    def __init__(self, config: SftpConfig) -> None:
        self.config = config
        self.files = SftpFileSystem(config)

    async def setup(self) -> Self:
        await self.files.setup()
        return self

    async def aclose(self) -> None:
        await self.files.aclose()

    async def __aenter__(self) -> Self:
        return await self.setup()

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()
