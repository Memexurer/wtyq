from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from stat import S_IMODE, S_ISDIR, S_ISLNK, S_ISREG
from typing import Any, BinaryIO, Protocol, Self


@dataclass(frozen=True, slots=True)
class Entry:
    path: str
    name: str
    kind: str
    size: int | None = None
    modified_ns: int | None = None
    mode: int | None = None


class FileSystem(Protocol):
    async def stat(self, path: str) -> Entry: ...
    async def scandir(self, path: str) -> list[Entry]: ...
    async def mkdir(self, path: str, *, mode: int = 0o755) -> None: ...
    async def remove(self, path: str) -> None: ...
    async def rename(self, source: str, destination: str) -> None: ...
    async def readlink(self, path: str) -> str: ...
    async def symlink(self, target: str, path: str) -> None: ...
    def open_read(self, path: str) -> Any: ...
    def open_write(self, path: str) -> Any: ...

    def file(self, path: str) -> RemoteFile:
        return RemoteFile(self, path)

    def directory(self, path: str) -> RemoteDirectory:
        return RemoteDirectory(self, path)



class LocalFileSystem:
    def __init__(self, root: str | Path = ".") -> None:
        self.root = Path(root)

    def _path(self, path: str) -> Path:
        return self.root / path

    def file(self, path: str) -> RemoteFile:
        return RemoteFile(self, path)

    def directory(self, path: str) -> RemoteDirectory:
        return RemoteDirectory(self, path)

    async def stat(self, path: str) -> Entry:
        return await asyncio.to_thread(self._entry, path, self._path(path))

    async def scandir(self, path: str) -> list[Entry]:
        def scan() -> list[Entry]:
            return sorted(
                (self._entry(str(PurePosixPath(path) / child.name), child) for child in self._path(path).iterdir()),
                key=lambda entry: entry.name,
            )

        return await asyncio.to_thread(scan)

    @staticmethod
    def _entry(path: str, local: Path) -> Entry:
        info = local.lstat()
        kind = (
            "directory"
            if S_ISDIR(info.st_mode)
            else "file"
            if S_ISREG(info.st_mode)
            else "symlink"
            if S_ISLNK(info.st_mode)
            else "other"
        )
        return Entry(path, local.name, kind, info.st_size, info.st_mtime_ns, S_IMODE(info.st_mode))

    async def mkdir(self, path: str, *, mode: int = 0o755) -> None:
        await asyncio.to_thread(self._path(path).mkdir, mode)

    async def remove(self, path: str) -> None:
        def remove() -> None:
            local = self._path(path)
            (local.rmdir if local.is_dir() else local.unlink)()

        await asyncio.to_thread(remove)

    async def rename(self, source: str, destination: str) -> None:
        await asyncio.to_thread(self._path(source).rename, self._path(destination))

    async def readlink(self, path: str) -> str:
        return str(await asyncio.to_thread(self._path(path).readlink))

    async def symlink(self, target: str, path: str) -> None:
        await asyncio.to_thread(self._path(path).symlink_to, target)

    def open_read(self, path: str) -> LocalReader:
        return LocalReader(self._path(path))

    def open_write(self, path: str) -> LocalWriter:
        return LocalWriter(self._path(path))


class LocalReader:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._file: BinaryIO

    async def __aenter__(self) -> Self:
        self._file = await asyncio.to_thread(self._path.open, "rb")
        return self

    def __aiter__(self) -> AsyncIterator[bytes]:
        return self._chunks()

    async def _chunks(self) -> AsyncIterator[bytes]:
        while chunk := await asyncio.to_thread(self._file.read, 256 * 1024):
            yield chunk

    async def __aexit__(self, *_: object) -> None:
        await asyncio.to_thread(self._file.close)


class LocalWriter:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._file: BinaryIO

    async def __aenter__(self) -> Self:
        self._file = await asyncio.to_thread(self._path.open, "wb")
        return self

    async def write(self, chunk: bytes) -> None:
        await asyncio.to_thread(self._file.write, chunk)

    async def __aexit__(self, *_: object) -> None:
        await asyncio.to_thread(self._file.close)


@dataclass(frozen=True, slots=True)
class RemoteFile:
    files: FileSystem
    path: str

    async def stat(self) -> Entry:
        return await self.files.stat(self.path)

    async def read_bytes(self, *, max_bytes: int | None = None) -> bytes:
        chunks = bytearray()
        async with self.files.open_read(self.path) as reader:
            async for chunk in reader:
                chunks.extend(chunk)
                if max_bytes is not None and len(chunks) > max_bytes:
                    raise ValueError("file exceeds max_bytes")
        return bytes(chunks)

    async def write_bytes(self, data: bytes) -> None:
        async with self.files.open_write(self.path) as writer:
            await writer.write(data)

    async def read_text(self, *, encoding: str = "utf-8", max_bytes: int | None = None) -> str:
        return (await self.read_bytes(max_bytes=max_bytes)).decode(encoding)

    async def write_text(self, text: str, *, encoding: str = "utf-8") -> None:
        await self.write_bytes(text.encode(encoding))

    async def copy_to(self, destination: RemoteFile) -> None:
        # Open the destination first so a bounded reader queue cannot stall its setup response.
        async with destination.files.open_write(destination.path) as writer, self.files.open_read(self.path) as reader:
            async for chunk in reader:
                await writer.write(chunk)


@dataclass(frozen=True, slots=True)
class RemoteDirectory:
    files: FileSystem
    path: str

    async def scandir(self) -> list[Entry]:
        return await self.files.scandir(self.path)

    async def copy_to(self, destination: RemoteDirectory, *, concurrency: int = 4) -> None:
        source_root, destination_root = PurePosixPath(self.path), PurePosixPath(destination.path)
        directories: list[PurePosixPath] = []
        files: list[PurePosixPath] = []
        symlinks: list[tuple[PurePosixPath, str]] = []

        async def walk(path: PurePosixPath) -> None:
            for entry in await self.files.scandir(str(path)):
                child = PurePosixPath(entry.path)
                relative = child.relative_to(source_root)
                if entry.kind == "directory":
                    directories.append(relative)
                    await walk(child)
                elif entry.kind == "file":
                    files.append(relative)
                elif entry.kind == "symlink":
                    symlinks.append((relative, await self.files.readlink(str(child))))
                else:
                    raise ValueError(f"unsupported entry kind: {entry.kind}")

        with contextlib.suppress(OSError):
            await destination.files.mkdir(str(destination_root))
        await walk(source_root)
        for relative in directories:
            with contextlib.suppress(OSError):
                await destination.files.mkdir(str(destination_root / relative))
        semaphore = asyncio.Semaphore(concurrency)

        async def copy(relative: PurePosixPath) -> None:
            async with semaphore:
                await self.files.file(str(source_root / relative)).copy_to(destination.files.file(str(destination_root / relative)))

        async with asyncio.TaskGroup() as group:
            for relative in files:
                group.create_task(copy(relative))
        for relative, target in symlinks:
            await destination.files.symlink(target, str(destination_root / relative))
