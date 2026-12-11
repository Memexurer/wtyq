import asyncio
import os

from wtyq import Chdir, SshConfig, SshHost


def test_public_ssh_api_against_real_sshd() -> None:
    async def run() -> None:
        async with SshHost(
            SshConfig(os.environ.get("WTYQ_E2E_SSH", "localhost"), agent_sudo=False)
        ) as host:
            arguments = ("", "a b", "'", "$x", "line\nfeed")
            result = await host.run(
                "python3",
                "-c",
                "import json,sys; print(json.dumps(sys.argv[1:]))",
                *arguments,
                check=True,
            )
            assert result.stdout.decode() == '["", "a b", "\'", "$x", "line\\nfeed"]\n'
            shell_result = await host.shell(
                "printf '%s\\n' 'uname-linux' | grep 'linux'", check=True
            )
            assert shell_result.stdout == b"uname-linux\n"
            combinator = (
                host.cmd["printf"]["%s\\n", "combinator"]
                | host.cmd["grep"]["combinator"]
            )
            combinator_result = await combinator.run(check=True)
            assert combinator_result.stdout == b"combinator\n"

            root = f"/tmp/wtyq-e2e-{os.getpid()}"
            await host.files.mkdir(root)
            work = f"{root}/working dir"
            await host.files.mkdir(work)
            async with host.context(Chdir(work)) as cwd:
                await cwd["touch"]["created here"].run()
            assert (await host.files.stat(f"{work}/created here")).kind == "file"
            await host.files.remove(f"{work}/created here")
            await host.files.remove(work)
            payload = os.urandom(900_000)
            await host.files.file(f"{root}/source.bin").write_bytes(payload)
            await host.files.file(f"{root}/source.bin").copy_to(
                host.files.file(f"{root}/copy.bin")
            )
            assert await host.files.file(f"{root}/copy.bin").read_bytes() == payload
            assert sorted(entry.name for entry in await host.files.scandir(root)) == [
                "copy.bin",
                "source.bin",
            ]
            await host.files.remove(f"{root}/source.bin")
            await host.files.remove(f"{root}/copy.bin")
            await host.files.remove(root)

    asyncio.run(run())
