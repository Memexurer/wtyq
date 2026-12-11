import asyncio
import hashlib
import os
import shutil
import platform
from pathlib import Path

from wtyq._agent.client import AgentSession
from wtyq._agent.files import AgentFileSystem


AGENT = Path(__file__).parents[1] / "src" / "wtyq" / "_agent" / "_bin" / f"wtyq-agent-linux-{'amd64' if platform.machine() == 'x86_64' else 'arm64'}"


def test_real_agent_commands_and_files(tmp_path: Path) -> None:
    async def run() -> None:
        agent = tmp_path / "agent"
        shutil.copy2(AGENT, agent)
        socket_path = tmp_path / "agent.sock"
        accepted = asyncio.get_running_loop().create_future()

        async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            accepted.set_result((reader, writer))

        server = await asyncio.start_unix_server(accept, socket_path)
        process = await asyncio.create_subprocess_exec(str(agent), str(socket_path), "secret")
        reader, writer = await asyncio.wait_for(accepted, 5)
        session = AgentSession(reader, writer)
        try:
            await session.request({"op": "hello", "token": "secret"})
            assert not socket_path.exists()
            assert agent.exists()
            argv = ["python3", "-c", "import json,sys; print(json.dumps(sys.argv[1:]))", "", "a b", "'", "$x", "line\nfeed"]
            value, stdout, stderr = await session.request({"op": "run", "argv": argv})
            assert value["returncode"] == 0 and stderr == b""
            assert stdout.decode() == '["", "a b", "\'", "$x", "line\\nfeed"]\n'

            files = AgentFileSystem(session, 0)
            directory = tmp_path / "tree"
            await files.mkdir(str(directory))
            payload = os.urandom(700_000)
            await files.file(str(directory / "data.bin")).write_bytes(payload)
            assert await files.file(str(directory / "data.bin")).read_bytes() == payload
            assert (await files.stat(str(directory / "data.bin"))).size == len(payload)
            assert [entry.name for entry in await files.scandir(str(directory))] == ["data.bin"]

            destination = tmp_path / "copy"
            await files.directory(str(directory)).copy_to(files.directory(str(destination)))
            assert (destination / "data.bin").read_bytes() == payload
            assert hashlib.sha256(payload).digest() == hashlib.sha256((destination / "data.bin").read_bytes()).digest()
        finally:
            await session.close()
            await asyncio.wait_for(process.wait(), 5)
            server.close()
            await server.wait_closed()

    asyncio.run(run())
