from __future__ import annotations

import asyncio
import shlex
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .host import RemoteContext, RemoteProcess


class _Check:
    pass


class _Background:
    pass


check = _Check()
background = _Background()

class CommandResult(subprocess.CompletedProcess[bytes]):
    @property
    def stdout_text(self) -> str:
        return self.stdout.decode(errors="replace")

    @property
    def stderr_text(self) -> str:
        return self.stderr.decode(errors="replace")


@dataclass(frozen=True, slots=True)
class Command:
    context: RemoteContext
    argv: tuple[str, ...] = ()
    script: str | None = None

    def __post_init__(self) -> None:
        if (not self.argv) == (self.script is None):
            raise ValueError("command must contain argv or a shell script")

    def __getitem__(self, args: Any) -> Command:
        if self.script is not None:
            raise TypeError("cannot bind arguments to a compound command")
        if not isinstance(args, (tuple, list)):
            args = (args,)
        return Command(self.context, (*self.argv, *(str(arg) for arg in args)))

    def __call__(
        self,
        *args: Any,
        timeout: float | None = None,
        check: bool = True,
    ) -> Any:
        return self.run(args, timeout=timeout, check=check)

    async def run(
        self,
        args: tuple[Any, ...] = (),
        *,
        timeout: float | None = None,
        check: bool = True,
    ) -> CommandResult:
        if self.script is not None:
            if args:
                raise TypeError("cannot pass arguments to a compound command")
            return await self.context.shell(self.script, timeout=timeout, check=check)
        argv = (*self.argv, *(str(arg) for arg in args))
        return await self.context.run(*argv, timeout=timeout, check=check)

    def start(self, *args: Any, timeout: float | None = None) -> RemoteProcess:
        return self._process(self.run(args, timeout=timeout, check=False))

    def __and__(self, modifier: Any) -> Any:
        if modifier is check:
            return self.run(check=True)
        if modifier is background:
            return self.start()
        raise TypeError(f"unsupported command modifier: {modifier!r}")

    def __or__(self, other: Command) -> Command:
        return self._compound(f"{self._formulate()} | {other._formulate()}")

    def __gt__(self, target: str) -> Command:
        return self._compound(f"{self._formulate()} > {shlex.quote(target)}")

    def __rshift__(self, target: str) -> Command:
        return self._compound(f"{self._formulate()} >> {shlex.quote(target)}")

    def __ge__(self, target: str) -> Command:
        return self._compound(f"{self._formulate()} 2> {shlex.quote(target)}")

    def __lt__(self, target: str) -> Command:
        return self._compound(f"{self._formulate()} < {shlex.quote(target)}")

    def __lshift__(self, data: str) -> Command:
        if "\0" in data:
            raise ValueError("command input must not contain NUL")
        return self._compound(f"printf %s {shlex.quote(data)} | {self._formulate()}")

    def _formulate(self) -> str:
        return shlex.join(self.argv) if self.script is None else self.script

    def _compound(self, script: str) -> Command:
        return Command(self.context, script=script)

    @staticmethod
    def _process(awaitable: Any) -> RemoteProcess:
        from .host import RemoteProcess

        return RemoteProcess(asyncio.create_task(awaitable))

    def __str__(self) -> str:
        return self._formulate()


@dataclass(frozen=True, slots=True)
class CommandProvider:
    context: RemoteContext

    def __getitem__(self, executable: str) -> Command:
        return self.context.command(executable)
