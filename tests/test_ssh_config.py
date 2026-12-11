import asyncio
from unittest.mock import patch

from wtyq import SshConfig
from wtyq._agent import client


def test_ssh_ports_are_tried_in_order() -> None:
    attempted = []
    expected = object()

    async def connect(config, port):
        attempted.append(port)
        if port == 40022:
            raise ConnectionError("closed")
        return expected

    with patch.object(client, "_connect_agent", connect):
        config = SshConfig("example.com", port=40022, fallback_ports=(22,))
        result = asyncio.run(client.connect_agent(config))

    assert result is expected
    assert attempted == [40022, 22]
