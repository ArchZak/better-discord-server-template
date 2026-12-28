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
                self.target.guild["_bot_position"] = 22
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


def test_resume_from_confirmed_checkpoint(tmp_path):
    src, dst = fixture()
    state = State(tmp_path)
    api = Mock(get=AsyncMock(side_effect=lambda *_: dst.items["channels"]))
    ids = identities(src, dst, {}, {})

    def interrupt(op):
        if len(dst.items["channels"]) == 12:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(
            execute(
                build(src, dst, ids),
                src,
                dst,
                ids,
                state,
                Sim(dst),
                api,
                tmp_path,
                interrupt,
            )
        )
    state.db.close()
    state = State(tmp_path)
    ids = identities(src, dst, state.mappings("1", "2"), {})
    plan = build(src, dst, ids)
    assert len([o for o in plan.operations if o.action == "create"]) == 39
    asyncio.run(
        execute(plan, src, dst, ids, state, Sim(dst), api, tmp_path, lambda _: None)
    )
    assert compare(src, dst, ids)["success"]


def test_managed_roles_and_quarantine():
    src, dst = fixture()
    src.items["roles"].append(dict(role("80"), managed=True, tags={"bot_id": "888"}))
    src.items["channels"][0]["permission_overwrites"].append(
        dict(id="80", type=0, deny="1024", allow="0")
    )
    ids = identities(src, dst, {}, {})
    assert build(src, dst, ids).blockers
    partial = build(src, dst, ids, True)
    assert len(partial.deferred) == 51
    assert all(op.kind != "channels" for op in partial.operations)


def test_forum_payload_and_asset(tmp_path):
    from guildclone.models import Asset, digest
    from guildclone.plan import Operation
    from guildclone.restore import payload

    src, dst = fixture()
    asset = Asset(sha256=digest(b"test"), size=4, mime="image/png")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / asset.sha256).write_bytes(b"test")
    src.assets["77"] = asset
    src.items["emojis"].append({"id": "77", "name": "ok", "roles": ["100"]})
    ids = {"100": "222", "77": "88", "300": "444"}
    body, _ = payload(
        src, dst, ids, Operation("emojis", "create", "77", ["name", "roles"]), tmp_path
    )
    assert body == {
        "name": "ok",
        "roles": ["222"],
        "image": "data:image/png;base64,dGVzdA==",
    }
    forum = src.items["channels"][1]
    forum.update(
        type=15,
        available_tags=[dict(id="3200", name="status", emoji_id="77", emoji_name=None)],
        default_reaction_emoji=dict(emoji_id="77"),
    )
    body, _ = payload(
        src,
        dst,
        ids,
        Operation(
            "channels",
            "create",
            "301",
            ["type", "parent_id", "available_tags", "default_reaction_emoji"],
        ),
        tmp_path,
    )
    assert body["parent_id"] == "444" and body["available_tags"][0]["emoji_id"] == "88"
    assert "id" not in body["available_tags"][0]


def test_community_order_and_guild_bindings(tmp_path):
    from guildclone.restore import payload

    src, dst = fixture()
    src.guild.update(
        features=["COMMUNITY"],
        rules_channel_id="301",
        public_updates_channel_id="302",
        system_channel_id="303",
        explicit_content_filter=2,
    )
    src.items["channels"][-1]["type"] = 15
    src.settings["welcome-screen"] = dict(
        enabled=True,
        welcome_channels=[
            {"channel_id": "350", "description": "Welcome", "emoji_id": None}
        ],
    )
    ids = identities(src, dst, {}, {})
    plan = build(src, dst, ids)
    assert not plan.blockers
    stages = [(op.kind, op.key) for op in plan.operations]
    assert (
        stages.index(("channels", "301"))
        < stages.index(("guild", "guild"))
        < stages.index(("channels", "350"))
        < stages.index(("welcome-screen", "welcome-screen"))
    )
    ids.update({"301": "201", "302": "202", "303": "203", "350": "250"})
    body, _ = payload(
        src, dst, ids, next(o for o in plan.operations if o.kind == "guild"), tmp_path
    )
    assert (
        body["rules_channel_id"] == "201" and body["public_updates_channel_id"] == "202"
    )
    assert "system_channel_id" not in body
    welcome, _ = payload(
        src,
        dst,
        ids,
        next(o for o in plan.operations if o.kind == "welcome-screen"),
        tmp_path,
    )
    assert welcome["welcome_channels"][0]["channel_id"] == "250"


def test_ambiguous_failure_is_sanitized_and_blocks_replay(tmp_path):
    src, dst = fixture()
    state = State(tmp_path)
    ids = identities(src, dst, {}, {})
    plan = build(src, dst, ids)
    writer = Sim(dst)
    writer.send = AsyncMock(
        side_effect=RuntimeError("fake-credential and private topic")
    )

    def attempt():
        asyncio.run(
            execute(
                plan, src, dst, ids, state, writer, Mock(), tmp_path, lambda _: None
            )
        )

    with pytest.raises(Problem) as error:
        attempt()
    message = str(error.value)
    assert "create roles 100" in message and state.uncertain("2")[0][0] in message
    assert "fake-credential" not in message and "private topic" not in message
    with pytest.raises(Problem, match="Reconcile"):
        attempt()
    writer.send.assert_awaited_once()


def test_managed_bindings_require_discord_identity():
    src, dst = fixture()
    dst.index("roles")["92"]["tags"] = {"bot_id": "56"}
    assert "91" not in identities(src, dst, {"91": "92"}, {})
    with pytest.raises(Problem):
        identities(src, dst, {}, {"91": "92"})
    dst.index("roles")["92"]["tags"] = {"premium_subscriber": None}
    assert "91" not in identities(src, dst, {"91": "92"}, {})
    src.index("roles")["91"]["tags"] = {"premium_subscriber": None}
    assert identities(src, dst, {}, {})["91"] == "92"


def test_nested_identity_tracks_parent_not_list_position():
    from guildclone.translate import nested

    source = dict(
        prompts=[
            dict(
                id="1",
                title="new",
                options=[dict(id="2", title="add"), dict(id="3", title="renamed")],
            )
        ]
    )
    target = dict(
        prompts=[
            dict(id="9", title="other", options=[dict(id="7", title="add")]),
            dict(
                id="4",
                title="old",
                options=[dict(id="6", title="old option"), dict(id="5", title="add")],
            ),
        ]
    )
    assert nested(source, target, {"1": "4", "3": "6"}) == {
        "1": "4",
        "2": "5",
        "3": "6",
    }
    tags = dict(available_tags=[dict(id="1", name="new"), dict(id="2", name="edited")])
    remote = dict(available_tags=[dict(id="3", name="new")])
    assert nested(tags, remote, {"2": "3"}) == {"2": "3"}
    remote["available_tags"].append(dict(id="4", name="new"))
    with pytest.raises(Problem, match="Ambiguous"):
        nested(tags, remote, {})


def test_tied_source_roles_survive_restore_and_rerun(tmp_path):
    from guildclone.plan import ordered

    src, dst = fixture()
    for r in src.items["roles"][1:]:
        r["position"] = 1
    state = State(tmp_path)
    ids = identities(src, dst, {}, {})
    api = Mock(get=AsyncMock(side_effect=lambda *_: dst.items["channels"]))
    plan = build(src, dst, ids)
    assert not plan.blockers
    asyncio.run(
        execute(plan, src, dst, ids, state, Sim(dst), api, tmp_path, lambda _: None)
    )
    assert [r["id"] for r in ordered(dst, "roles")] == [
        ids[r["id"]] for r in ordered(src, "roles")
    ]
    assert compare(src, dst, ids)["success"]
    assert not build(src, dst, ids).operations
    for r in dst.items["roles"][1:]:
        r["position"] = 1
    dst.guild["_bot_position"] = 1
    resume = build(src, dst, ids)
    assert not resume.blockers
    assert [op.key for op in resume.operations] == ["expand-ties", "roles"]


@pytest.mark.parametrize("conflict", [False, True])
def test_community_provisioned_rule(tmp_path, conflict):
    from guildclone.plan import Operation, Plan

    src, dst = fixture()
    src.guild["features"] = ["COMMUNITY"]
    rule = dict(
        id="500", name="Block mentions", trigger_type=5, event_type=1, enabled=True
    )
    src.items["rules"] = [rule]
    ids = identities(src, dst, {}, {})
    plan = Plan(
        operations=[
            Operation("guild", "edit", "guild", ["features"]),
            Operation(
                "rules",
                "create",
                "500",
                ["name", "trigger_type", "event_type", "enabled"],
            ),
        ]
    )
    state = State(tmp_path)
    writer = Mock(src="1", dst="2", send=AsyncMock(return_value={}))
    reader = Mock(
        get=AsyncMock(
            return_value=[dict(rule, id="600", guild_id="2", enabled=not conflict)]
        )
    )
    task = execute(plan, src, dst, ids, state, writer, reader, tmp_path, lambda _: None)
    if conflict:
        with pytest.raises(Problem, match="conflicting AutoMod"):
            asyncio.run(task)
        assert "500" not in state.mappings("1", "2")
    else:
        asyncio.run(task)
        assert state.mappings("1", "2")["500"] == "600"
    writer.send.assert_awaited_once()


def test_channel_ties_only_compare_siblings_in_same_sort_group():
    from guildclone.verify import channel_order

    src, dst = fixture()
    src.items["channels"] = [
        dict(id="1000", type=0, parent_id="500", position=0),
        dict(id="1001", type=15, parent_id="501", position=0),
        dict(id="1002", type=2, parent_id="500", position=0),
    ]
    ids = {"1000": "2002", "1001": "2001", "1002": "2000", "500": "600", "501": "601"}
    dst.items["channels"] = [
        dict(r, id=ids[r["id"]], parent_id=ids[r["parent_id"]])
        for r in src.items["channels"]
    ]
    same = {k: k for k in ids.values()}
    assert channel_order(src, ids) == channel_order(dst, same)
    src.items["channels"][1]["parent_id"] = "500"
    dst.items["channels"][1]["parent_id"] = "600"
    assert channel_order(src, ids) != channel_order(dst, same)
