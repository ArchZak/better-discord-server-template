import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from guildclone.inventory import scan
from guildclone.models import Problem
from guildclone.plan import build
from guildclone.restore import execute
from guildclone.state import State
from guildclone.translate import identities, project
from guildclone.verify import compare, report

from .test_inventory import inventory, reader, role


def fixture():
    data = inventory()
    data[""]["roles"] += [role(str(100 + i), pos=i + 1) for i in range(21)]
    data[""]["roles"][1]["position"] = 22
    for i in range(51):
        data["channels"].append(
            dict(
                id=str(300 + i),
                type=4 if i == 0 else 0,
                position=i,
                parent_id="300" if i else None,
                name="channel",
                permission_overwrites=[
                    dict(
                        type=0,
                        id=str(100 + j),
                        allow="0",
                        deny="1024" if i != 50 or j else "2048",
                    )
                    for j in range(21)
                ],
            )
        )
    return asyncio.run(scan(reader(data), "1")), asyncio.run(
        scan(reader(inventory("2")), "2")
    )


class Sim:
    src = "1"
    dst = "2"

    def __init__(self, target):
        self.target = target

    async def send(self, kind, action, dest, body, token, file):
        if action == "order":
            for r in body["_order"]:
                self.target.index(kind)[r["id"]].update(r)
            if kind == "roles":
                self.target.index("roles")["92"]["position"] = 22
            return {}
        assert action == "create"
        item = dict(body, id=str(1000 + self.target.count()))
        if kind == "roles":
            item.update(position=1, managed=False)
        else:
            item.setdefault("parent_id", None)
        self.target.items[kind].append(item)
        return item


def test_large_restore(tmp_path):
    src, dst = fixture()
    state = State(tmp_path)
    ids = identities(src, dst, {}, {})
    plan = build(src, dst, ids)
    assert not plan.blockers
    assert plan.operations[0].kind == "roles"
    assert next(o for o in plan.operations if o.kind == "channels").key == "300"
    api = Mock(get=AsyncMock(side_effect=lambda *_: dst.items["channels"]))
    asyncio.run(
        execute(plan, src, dst, ids, state, Sim(dst), api, tmp_path, lambda _: None)
    )
    ids = identities(src, dst, state.mappings("1", "2"), {})
    assert not build(src, dst, ids).operations
    result = compare(src, dst, ids)
    assert result["success"], result["differences"][:4]
    dst.items["channels"][2]["permission_overwrites"].pop()
    result = compare(src, dst, ids)
    assert not result["success"] and result["permission_discrepancies"] >= 2
    report(tmp_path, result)
    assert (tmp_path / "reports/2/verification.html").exists()


def test_defer(tmp_path):
    src, dst = fixture()
    src.items["channels"][1]["permission_overwrites"].append(
        dict(id="78", type=1, allow="0", deny="1024")
    )
    ids = identities(src, dst, {}, {})
    assert build(src, dst, ids).blockers
    plan = build(src, dst, ids, True)
    assert not plan.blockers and plan.deferred
    assert not any(op.key == "301" for op in plan.operations)
    dst.members["78"] = []
    assert not build(src, dst, ids).blockers
    with pytest.raises(Problem):
        identities(src, dst, {}, {"301": "91"})


def test_references():
    src, _ = fixture()
    ids = {"1": "2", "100": "200", "300": "400", "301": "401", "500": "600"}
    rule = dict(
        trigger_type=1,
        actions=[{"type": 2, "metadata": {"channel_id": "301"}}],
        exempt_roles=["100"],
        exempt_channels=["300"],
    )
    body = project("rules", rule, src, ids)
    assert body["actions"][0]["metadata"]["channel_id"] == "401"
    assert body["exempt_roles"] == ["200"]
    prompt = {
        "prompts": [
            {
                "id": "71",
                "options": [
                    {
                        "role_ids": ["100"],
                        "channel_ids": ["301"],
                        "emoji": {"id": "500"},
                    }
                ],
            }
        ]
    }
    assert (
        project("onboarding", prompt, src, ids)["prompts"][0]["options"][0]["emoji_id"]
        == "600"
    )
    assert (
        project("channels", {"topic": "<#301> <@&100> <:a:500>"}, src, ids)["topic"]
        == "<#401> <@&200> <:a:600>"
    )
