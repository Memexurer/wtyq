import asyncio
import hashlib
import multiprocessing
import os
import socket
from pathlib import Path

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from wtyq import FtpConfig, FtpHost, SshHost


def _serve(root: str, port: int) -> None:
    authorizer = DummyAuthorizer()
    authorizer.add_user("user", "password", root, perm="elradfmwMT")
    handler = FTPHandler
    handler.authorizer = authorizer
    FTPServer(("127.0.0.1", port), handler).serve_forever()


def test_ftp_directory_copy_to_real_ssh_agent(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "assets").mkdir(parents=True)
    (source / "index.html").write_text("hello")
    payload = os.urandom(750_000)
    (source / "assets" / "data.bin").write_bytes(payload)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = multiprocessing.Process(target=_serve, args=(str(tmp_path), port), daemon=True)
    server.start()

    async def run() -> None:
        for _ in range(50):
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                break
            except OSError:
                await asyncio.sleep(0.02)
        remote_root = f"/tmp/wtyq-ftp-e2e-{os.getpid()}"
        async with FtpHost(FtpConfig("127.0.0.1", "user", "password", port=port)) as ftp, SshHost("localhost") as ssh:
            await ftp.files.directory("/source").copy_to(ssh.files.directory(remote_root), concurrency=2)
            assert await ssh.files.file(f"{remote_root}/index.html").read_text() == "hello"
            copied = await ssh.files.file(f"{remote_root}/assets/data.bin").read_bytes()
            assert hashlib.sha256(copied).digest() == hashlib.sha256(payload).digest(), (len(copied), len(payload))
            await ssh.files.remove(f"{remote_root}/assets/data.bin")
            await ssh.files.remove(f"{remote_root}/assets")
            await ssh.files.remove(f"{remote_root}/index.html")
            await ssh.files.remove(remote_root)

    try:
        asyncio.run(run())
    finally:
        server.terminate()
        server.join(5)
