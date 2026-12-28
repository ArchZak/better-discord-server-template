import asyncio
import json
from unittest.mock import AsyncMock, Mock, patch

import pytest

from guildclone.api import Failure, Writer
from guildclone.inventory import scan
from guildclone.state import State

from .test_inventory import inventory, reader


class Response:
    def __init__(self, status, payload):
        self.status = status
        self.headers = {}
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def read(self):
        return json.dumps(self.payload).encode()


def test_rate_limits_and_ambiguous_post(tmp_path):
    session = Mock()
    target = asyncio.run(scan(reader(inventory("2")), "2"))
    writer = Writer(session, "dummy", State(tmp_path), "1", target)
    session.request.side_effect = [
        Response(429, {"retry_after": 1.25}),
        Response(503, {}),
        Response(200, {"id": "2"}),
    ]
    with patch("guildclone.api.asyncio.sleep", new_callable=AsyncMock) as sleep:
        asyncio.run(writer.send("guild", "edit", None, {"name": "demo"}, "abc"))
        assert [c.args[0] for c in sleep.await_args_list] == [1.25, 2]
    assert all(
        c.args[1].endswith("/guilds/2") and not c.kwargs["allow_redirects"]
        for c in session.request.call_args_list
    )
    session.request.reset_mock()
    session.request.side_effect = [Response(502, {}), Response(200, {})]
    with pytest.raises(Failure):
        asyncio.run(writer.send("roles", "create", None, {}, "def"))
    session.request.assert_called_once()
