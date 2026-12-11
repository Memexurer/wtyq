import asyncio
from pathlib import Path

from wtyq import LocalFileSystem


def test_local_filesystem_copies_nested_directory_and_bytes(tmp_path: Path) -> None:
    async def run() -> None:
        source = LocalFileSystem(tmp_path / "source")
        destination = LocalFileSystem(tmp_path / "destination")
        await source.mkdir(".")
        await source.mkdir("nested")
        payload = bytes(range(256)) * 2049
        await source.file("nested/data.bin").write_bytes(payload)
        (tmp_path / "source" / "link").symlink_to("nested")

        await source.directory(".").copy_to(destination.directory("."))

        assert await destination.file("nested/data.bin").read_bytes() == payload
        assert [entry.name for entry in await destination.scandir("nested")] == ["data.bin"]
        assert (tmp_path / "destination" / "link").is_symlink()
        assert (tmp_path / "destination" / "link").readlink() == Path("nested")

    asyncio.run(run())
