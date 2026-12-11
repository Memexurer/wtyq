import json

from wtyq import Chdir, LocalFileSystem, LxcAttach, Source, SshConfig, SshHost, Sudo


async def debug_build(build_id: str, report_path: str) -> int:
    async with SshHost(SshConfig("ci@dispatcher.example.com", agent_sudo=False)) as dispatcher:
        runs = json.loads(await dispatcher.files.file("/srv/ci/runs.json").read_text())
        run = runs[build_id]

    async with SshHost(SshConfig(run["worker"], agent_sudo=False)) as worker:
        async with worker.context(
            Sudo(), LxcAttach(run["container"]), Sudo(user="builder"),
            Chdir("/workspace"), Source("/etc/ci/debug.env"),
        ) as build:
            await build.files.file("test-results.xml").copy_to(
                LocalFileSystem().file(report_path)
            )
            return await build.interactive("bash", "--noprofile", "--norc")