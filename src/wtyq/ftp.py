from __future__ import annotations

import asyncio
import contextlib
import ftplib
import os
import socket
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Self

from .config import FtpConfig
from .files import Entry, RemoteDirectory, RemoteFile


class _Lease:
    def __init__(self, files: FtpFileSystem) -> None:
        self.files = files
        self.ftp: ftplib.FTP | None = None
        self.broken = False

    async def __aenter__(self) -> ftplib.FTP:
        await self.files._slots.acquire()
        try:
            self.ftp = await asyncio.to_thread(self.files._connect)
            return self.ftp
        except BaseException:
            self.files._slots.release()
            raise

    async def __aexit__(self, *_: object) -> None:
        assert self.ftp is not None
        try:
            await asyncio.to_thread(self.ftp.close if self.broken else self.ftp.quit)
        except Exception:
            self.ftp.close()
        finally:
            self.files._slots.release()


class FtpFileSystem:
    def __init__(self, config: FtpConfig) -> None:
        if config.max_connections < 1:
            raise ValueError("max_connections must be at least 1")
        self.config = config
        self._slots = asyncio.Semaphore(config.max_connections)

    def file(self, path: str) -> RemoteFile:
        return RemoteFile(self, path)

    def directory(self, path: str) -> RemoteDirectory:
        return RemoteDirectory(self, path)

    def _connect(self) -> ftplib.FTP:
        cls = ftplib.FTP_TLS if self.config.tls else ftplib.FTP
        ftp = cls(timeout=self.config.timeout)
        ftp.connect(self.config.host, self.config.port)
        ftp.login(self.config.username, self.config.password)
        if isinstance(ftp, ftplib.FTP_TLS):
            ftp.prot_p()
        return ftp

    async def setup(self) -> None:
        async with _Lease(self):
            pass

    async def aclose(self) -> None:
        pass

    async def stat(self, path: str) -> Entry:
        parent, name = str(PurePosixPath(path).parent), PurePosixPath(path).name
        for entry in await self.scandir(parent):
            if entry.name == name:
                return entry
        raise FileNotFoundError(path)

    async def scandir(self, path: str) -> list[Entry]:
        async with _Lease(self) as ftp:
            rows = await asyncio.to_thread(lambda: list(ftp.mlsd(path, facts=["type", "size", "modify", "unix.mode"])))
        entries = []
        for name, facts in rows:
            if name in (".", "..") or "/" in name or "\0" in name:
                continue
            kind = {"dir": "directory", "file": "file"}.get(facts.get("type", ""), "other")
            modified = facts.get("modify")
            modified_ns = int(datetime.strptime(modified, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp() * 1_000_000_000) if modified else None
            entries.append(Entry(str(PurePosixPath(path) / name), name, kind, int(facts["size"]) if "size" in facts else None, modified_ns, int(facts["unix.mode"], 8) if "unix.mode" in facts else None))
        return sorted(entries, key=lambda entry: entry.name)

    async def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        async with _Lease(self) as ftp:
            await asyncio.to_thread(ftp.mkd, path)

    async def remove(self, path: str) -> None:
        async with _Lease(self) as ftp:
            try:
                await asyncio.to_thread(ftp.delete, path)
            except ftplib.error_perm:
                await asyncio.to_thread(ftp.rmd, path)

    async def rename(self, source: str, destination: str) -> None:
        async with _Lease(self) as ftp:
            await asyncio.to_thread(ftp.rename, source, destination)

    async def readlink(self, path: str) -> str:
        raise NotImplementedError("FTP does not support symbolic links")

    async def symlink(self, target: str, path: str) -> None:
        raise NotImplementedError("FTP does not support symbolic links")

    def open_read(self, path: str) -> FtpReader:
        return FtpReader(self, path)

    def open_write(self, path: str) -> FtpWriter:
        return FtpWriter(self, path)


class FtpReader:
    def __init__(self, files: FtpFileSystem, path: str) -> None:
        self._lease, self._path = _Lease(files), path
        self._ftp: ftplib.FTP
        self._socket: socket.socket

    async def __aenter__(self) -> Self:
        self._ftp = await self._lease.__aenter__()
        await asyncio.to_thread(self._ftp.voidcmd, "TYPE I")
        self._socket = await asyncio.to_thread(self._ftp.transfercmd, f"RETR {self._path}")
        return self

    def __aiter__(self):
        return self._chunks()

    async def _chunks(self):
        while chunk := await asyncio.to_thread(self._socket.recv, 256 * 1024):
            yield chunk

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        self._socket.close()
        try:
            if exc_type is None:
                await asyncio.to_thread(self._ftp.voidresp)
            else:
                self._lease.broken = True
        finally:
            await self._lease.__aexit__()


class FtpWriter:
    def __init__(self, files: FtpFileSystem, path: str) -> None:
        self._lease, self._path = _Lease(files), path
        self._ftp: ftplib.FTP
        self._socket: socket.socket
        self._temp = f"{path}.dracula-{os.urandom(6).hex()}"
        self._committed = False

    async def __aenter__(self) -> Self:
        self._ftp = await self._lease.__aenter__()
        await asyncio.to_thread(self._ftp.voidcmd, "TYPE I")
        self._socket = await asyncio.to_thread(self._ftp.transfercmd, f"STOR {self._temp}")
        return self

    async def write(self, chunk: bytes) -> None:
        await asyncio.to_thread(self._socket.sendall, chunk)

    async def commit(self) -> None:
        self._socket.close()
        await asyncio.to_thread(self._ftp.voidresp)
        with contextlib.suppress(ftplib.error_perm):
            await asyncio.to_thread(self._ftp.delete, self._path)
        await asyncio.to_thread(self._ftp.rename, self._temp, self._path)
        self._committed = True

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        try:
            if exc_type is None and not self._committed:
                await self.commit()
            elif not self._committed:
                self._socket.close()
                self._lease.broken = True
        finally:
            await self._lease.__aexit__()
