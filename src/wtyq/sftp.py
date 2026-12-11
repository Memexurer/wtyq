from __future__ import annotations

import asyncio
import os
from pathlib import PurePosixPath
from stat import S_IMODE, S_ISDIR, S_ISLNK, S_ISREG
from typing import Self

import paramiko

from .config import SftpConfig
from .files import Entry, RemoteDirectory, RemoteFile


class _Lease:
    def __init__(self, files: SftpFileSystem) -> None:
        self.files = files
        self.transport: paramiko.Transport | None = None
        self.sftp: paramiko.SFTPClient | None = None

    async def __aenter__(self) -> paramiko.SFTPClient:
        await self.files._slots.acquire()
        try:
            self.transport, self.sftp = await asyncio.to_thread(self.files._connect)
            return self.sftp
        except BaseException:
            self.files._slots.release()
            raise

    async def __aexit__(self, *_: object) -> None:
        assert self.transport is not None and self.sftp is not None
        try:
            await asyncio.to_thread(self.sftp.close)
        finally:
            self.transport.close()
            self.files._slots.release()


class SftpFileSystem:
    def __init__(self, config: SftpConfig) -> None:
        if config.max_connections < 1:
            raise ValueError("max_connections must be at least 1")
        self.config = config
        self._slots = asyncio.Semaphore(config.max_connections)

    def file(self, path: str) -> RemoteFile:
        return RemoteFile(self, path)

    def directory(self, path: str) -> RemoteDirectory:
        return RemoteDirectory(self, path)

    def _connect(self) -> tuple[paramiko.Transport, paramiko.SFTPClient]:
        transport = paramiko.Transport((self.config.host, self.config.port))
        transport.banner_timeout = self.config.timeout
        transport.auth_timeout = self.config.timeout
        try:
            transport.connect(username=self.config.username, password=self.config.password)
            return transport, paramiko.SFTPClient.from_transport(transport)
        except BaseException:
            transport.close()
            raise

    async def setup(self) -> None:
        async with _Lease(self):
            pass

    async def aclose(self) -> None:
        pass

    async def stat(self, path: str) -> Entry:
        async with _Lease(self) as sftp:
            info = await asyncio.to_thread(sftp.stat, path)
        name = PurePosixPath(path).name
        kind = (
            "directory" if S_ISDIR(info.st_mode or 0) else "file" if S_ISREG(info.st_mode or 0) else "other"
        )
        modified_ns = int(info.st_mtime * 1_000_000_000) if info.st_mtime is not None else None
        return Entry(path, name, kind, info.st_size, modified_ns, S_IMODE(info.st_mode) if info.st_mode is not None else None)

    async def scandir(self, path: str) -> list[Entry]:
        async with _Lease(self) as sftp:
            rows = await asyncio.to_thread(sftp.listdir_attr, path)
        entries = []
        for info in rows:
            if info.filename in (".", "..") or "/" in info.filename or "\0" in info.filename:
                continue
            mode = info.st_mode or 0
            kind = "directory" if S_ISDIR(mode) else "file" if S_ISREG(mode) else "symlink" if S_ISLNK(mode) else "other"
            modified_ns = int(info.st_mtime * 1_000_000_000) if info.st_mtime is not None else None
            entries.append(Entry(str(PurePosixPath(path) / info.filename), info.filename, kind, info.st_size, modified_ns, S_IMODE(mode)))
        return sorted(entries, key=lambda entry: entry.name)

    async def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        async with _Lease(self) as sftp:
            await asyncio.to_thread(sftp.mkdir, path, mode)

    async def remove(self, path: str) -> None:
        async with _Lease(self) as sftp:
            info = await asyncio.to_thread(sftp.stat, path)
            await asyncio.to_thread(sftp.rmdir if S_ISDIR(info.st_mode or 0) else sftp.remove, path)

    async def rename(self, source: str, destination: str) -> None:
        async with _Lease(self) as sftp:
            await asyncio.to_thread(sftp.rename, source, destination)

    async def readlink(self, path: str) -> str:
        async with _Lease(self) as sftp:
            return await asyncio.to_thread(sftp.readlink, path)

    async def symlink(self, target: str, path: str) -> None:
        async with _Lease(self) as sftp:
            await asyncio.to_thread(sftp.symlink, target, path)

    def open_read(self, path: str) -> SftpReader:
        return SftpReader(self, path)

    def open_write(self, path: str) -> SftpWriter:
        return SftpWriter(self, path)


class SftpReader:
    def __init__(self, files: SftpFileSystem, path: str) -> None:
        self._lease, self._path = _Lease(files), path

    async def __aenter__(self) -> Self:
        sftp = await self._lease.__aenter__()
        self._file = await asyncio.to_thread(sftp.open, self._path, "rb")
        return self

    def __aiter__(self):
        return self._chunks()

    async def _chunks(self):
        while chunk := await asyncio.to_thread(self._file.read, 256 * 1024):
            yield chunk

    async def __aexit__(self, *_: object) -> None:
        try:
            await asyncio.to_thread(self._file.close)
        finally:
            await self._lease.__aexit__()


class SftpWriter:
    def __init__(self, files: SftpFileSystem, path: str) -> None:
        self._lease, self._path = _Lease(files), path
        self._temp = f"{path}.dracula-{os.urandom(6).hex()}"
        self._committed = False

    async def __aenter__(self) -> Self:
        sftp = await self._lease.__aenter__()
        self._sftp = sftp
        self._file = await asyncio.to_thread(sftp.open, self._temp, "wb")
        return self

    async def write(self, chunk: bytes) -> None:
        await asyncio.to_thread(self._file.write, chunk)

    async def commit(self) -> None:
        await asyncio.to_thread(self._file.close)
        try:
            await asyncio.to_thread(self._sftp.remove, self._path)
        except FileNotFoundError:
            pass
        await asyncio.to_thread(self._sftp.rename, self._temp, self._path)
        self._committed = True

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        try:
            if exc_type is None and not self._committed:
                await self.commit()
            elif not self._committed:
                await asyncio.to_thread(self._file.close)
                try:
                    await asyncio.to_thread(self._sftp.remove, self._temp)
                except FileNotFoundError:
                    pass
        finally:
            await self._lease.__aexit__()
