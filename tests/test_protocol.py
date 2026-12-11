import asyncio

import pytest

from wtyq import CommandResult
from wtyq._agent.protocol import Frame, Kind, encode, read_frame
from wtyq.wrappers import Chdir, LxcAttach, Source, Sudo, wrap


def test_frame_round_trip_and_limit() -> None:
    async def run() -> Frame:
        reader = asyncio.StreamReader()
        reader.feed_data(encode(Frame(Kind.DATA, 42, b"payload", 3)))
        reader.feed_eof()
        return await read_frame(reader)

    assert asyncio.run(run()) == Frame(Kind.DATA, 42, b"payload", 3)
    with pytest.raises(ProtocolError):
        encode(Frame(Kind.DATA, 1, b"x" * (8 * 1024 * 1024 + 1)))


def test_command_result_decodes_output_lossily() -> None:
    result = CommandResult(("command",), 0, b"out\xff", b"err\xfe")

    assert result.stdout_text == "out\ufffd"
    assert result.stderr_text == "err\ufffd"


def test_wrappers_preserve_exact_argv() -> None:
    argv = ("printf", "%s", "space quote' dollar$ newline\n")
    assert wrap(argv, (Sudo("root"), LxcAttach("c1"))) == (
        "sudo", "-n", "-u", "root", "--", "lxc-attach", "-n", "c1", "--", *argv
    )
    assert Source("/etc/profile")(argv)[-len(argv):] == argv
    assert Chdir("space quote' dollar$ newline\n")(argv) == (
        "sh", "-c", 'cd -- "$1" && shift && exec "$@"', "sh", "space quote' dollar$ newline\n", *argv
    )
