import asyncio
import contextlib
import hashlib
import os
import pytest

from wtyq import Chdir, LxcAttach, Source, SshHost, Sudo
from wtyq.errors import RemoteError



@pytest.mark.skipif(
    not (os.environ.get("WTYQ_E2E_SSH") and os.environ.get("WTYQ_E2E_LXC_CONTAINER")),
    reason="set WTYQ_E2E_SSH and WTYQ_E2E_LXC_CONTAINER for real LXC verification",
)
def test_public_context_runs_commands_and_files_in_lxc() -> None:
    async def run() -> None:
        container_name = os.environ["WTYQ_E2E_LXC_CONTAINER"]
        path = f"/tmp/wtyq-lxc-e2e-{os.getpid()}.bin"
        base = f"/tmp/wtyq-lxc-e2e-{os.getpid()}"
        payload = os.urandom(1_000_000) + b"\0lxc-context\xff"
        async with SshHost(os.environ["WTYQ_E2E_SSH"]) as host:
            async with host.context(Sudo(), LxcAttach(container_name)) as container:
                result = await container["cat"]["/etc/hostname"].run(check=True)
                assert result.stdout.decode().strip() == container_name
                await container.files.mkdir(base)
                try:
                    await container.files.file(path).write_bytes(payload)
                    assert await container.files.file(path).read_bytes() == payload
                    assert (await container.files.stat(path)).size == len(payload)
                    await container.files.rename(path, f"{base}/renamed.bin")
                    assert [entry.name for entry in await container.files.scandir(base)] == ["renamed.bin"]
                    await container.files.file(f"{base}/profile").write_text("export WTYQ_CONTEXT_SOURCE=inside-lxc\n")
                    with pytest.raises(RemoteError):
                        await host.files.stat(path)
                    async with container.context(Chdir(base), Source("./profile")) as nested:
                        assert (await nested["pwd"].run(check=True)).stdout.decode().strip() == base
                        assert (await nested["sh"]["-c", "printf %s \"$WTYQ_CONTEXT_SOURCE\""].run(check=True)).stdout == b"inside-lxc"
                        await nested.files.file("relative.bin").write_bytes(payload)
                        assert await nested.files.file("relative.bin").read_bytes() == payload
                        assert (await nested.files.stat("relative.bin")).size == len(payload)
                    copy = f"{base}-copy"
                    await container.files.directory(base).copy_to(container.files.directory(copy))
                    assert await container.files.file(f"{copy}/renamed.bin").read_bytes() == payload
                    assert await container.files.file(f"{copy}/relative.bin").read_bytes() == payload
                    await container.files.remove(f"{copy}/renamed.bin")
                    await container.files.remove(f"{copy}/relative.bin")
                    await container.files.remove(f"{copy}/profile")
                    await container.files.remove(copy)
                    await container.files.remove(f"{base}/renamed.bin")
                    await container.files.remove(f"{base}/relative.bin")
                    await container.files.remove(f"{base}/profile")
                finally:
                    with contextlib.suppress(Exception):
                        await container.files.remove(path)
                    with contextlib.suppress(Exception):
                        await container.files.remove(base)

    asyncio.run(run())
