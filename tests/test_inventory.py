import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest

from guildclone.api import Reader, Writer
from guildclone.inventory import scan
from guildclone.models import Problem, load_snapshot
from guildclone.state import State


def role(key, bits="0", pos=1):
    return dict(id=key, name="r" + key, position=pos, managed=False, permissions=bits)


def inventory(key="1"):
    return {
        "": dict(
            id=key,
            name="test",
            roles=[
                role(key, "1024", 0),
                dict(
                    role("9" + key, "8", 10),
                    name="bot",
                    managed=True,
                    tags={"bot_id": "55"},
                ),
            ],
            owner_id="20",
            features=[],
            premium_tier=0,
        ),
        "members/@me": {"roles": ["9" + key], "user": {"id": "55"}},
        "members": [],
        "emojis": [],
        "stickers": [],
        "soundboard-sounds": {"items": []},
        "channels": [],
        "auto-moderation/rules": [],
        "widget": {"enabled": False, "channel_id": None},
        "welcome-screen": {},
        "onboarding": {},
    }


def reader(data):
    return Mock(
        get=AsyncMock(side_effect=lambda g, p="", **kw: deepcopy(data[p])),
        download=AsyncMock(return_value=b"asset"),
    )


def test_inventory(tmp_path):
    data = inventory()
    data["emojis"] = [{"id": "87", "name": "OK", "roles": []}]
    data["members"] = [
        {"user": {"id": "7321", "username": "personal"}, "roles": ["91"]}
    ]
    snap = asyncio.run(scan(reader(data), "1", tmp_path))
    copy, root = load_snapshot(tmp_path, None, {"1"})
    assert snap == copy and snap.profiles == [["91"]]
    assert "personal" not in (root / "snapshot.json").read_text()
    next((root / "assets").iterdir()).write_bytes(b"other")
    with pytest.raises(Problem):
        load_snapshot(tmp_path, None, {"1"})
    with pytest.raises(Problem):
        load_snapshot(tmp_path, None, {"1", "2"})


def test_boundary(tmp_path):
    state = State(tmp_path)
    data = inventory("2")
    client = Mock()
    with pytest.raises(Problem):
        asyncio.run(Reader(client, Mock()).get("1", "widget.json"))
    client.http.request.assert_not_called()
    dst = asyncio.run(scan(reader(data), "2"))
    writer = Writer(Mock(), "dummy", state, "1", dst)
    with pytest.raises(Problem):
        asyncio.run(writer.send("channels", "edit", "123", {}, "test"))
    state.protect("2")
    with pytest.raises(Problem):
        asyncio.run(writer.send("guild", "edit", None, {}, "test"))
    writer.session.request.assert_not_called()
    data[""]["roles"][1]["permissions"] = "0"
    with pytest.raises(Problem):
        asyncio.run(scan(reader(data), "2"))


def test_unknown_setting_and_recovered_registry(tmp_path):
    data = inventory()
    data[""]["new_config"] = True
    src = asyncio.run(scan(reader(data), "1", tmp_path))
    assert src.issues == ["guild 1 unsupported property new_config"]
    with pytest.raises(Problem):
        State(tmp_path).guard("7", "1")


def test_compare_only_fields():
    from guildclone.plan import build
    from guildclone.translate import identities
    from guildclone.verify import compare

    data = inventory()
    data[""]["owner_configured_content_level"] = 0
    data[""]["roles"][0]["description"] = None
    data["onboarding"]["responses"] = []
    src = asyncio.run(scan(reader(data), "1"))
    dst = src.model_copy(deep=True)
    dst.guild["id"] = "2"
    dst.items["roles"][0]["id"] = "2"
    ids = identities(src, dst, {}, {})
    assert not src.issues and not build(src, dst, ids).issues
    assert compare(src, dst, ids)["success"]
    dst.guild["owner_configured_content_level"] = 1
    plan = build(src, dst, ids)
    assert plan.issues and not plan.operations
    assert not compare(src, dst, ids)["success"]
