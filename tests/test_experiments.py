import asyncio
from argparse import Namespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from experiments import __main__ as runner
from experiments.seed import SOURCE, TARGET, fixture, pending, resolve, seed
from guildclone.inventory import scan
from guildclone.models import Problem
from guildclone.state import State

from .test_inventory import inventory, reader
from .test_restore import Sim


def lab_data(scenario):
    data = inventory()
    data[""]["name"] = SOURCE
    data[""]["roles"][1]["position"] = 22
    ids = {}
    for i, (kind, body) in enumerate(fixture(scenario, "1", "20")):
        row = dict(resolve(body, ids), id=str(i + 100), position=i + 1)
        ids[row["name"]] = row["id"]
        if kind == "roles":
            data[""]["roles"].append(dict(row, managed=False))
        else:
            row.setdefault("permission_overwrites", [])
            row.setdefault("parent_id", None)
            data["channels"].append(row)
    return asyncio.run(scan(reader(data), "1"))


@pytest.mark.parametrize("scenario", ["basic", "large", "permissions"])
def test_fixture(scenario):
    src = lab_data(scenario)
    assert not pending(src, scenario)[1]
    session = Mock()
    assert asyncio.run(seed(session, "unused", src, scenario)) == 0
    session.post.assert_not_called()
    if scenario == "large":
        assert (
            sum(len(c["permission_overwrites"]) for c in src.items["channels"]) == 1071
        )
    if scenario == "permissions":
        src.items["channels"][-1]["permission_overwrites"].pop()
        with pytest.raises(Problem):
            pending(src, scenario)


def test_guards(tmp_path):
    with pytest.raises(ValueError):
        runner.Lab(bot="55", source="1", target="1", sandbox="3")
    src = lab_data("basic")
    with pytest.raises(Problem):
        runner.starter_ids(src, src)
    src.guild["name"] = "production"
    with pytest.raises(Problem):
        pending(src, "basic")
    state = State(tmp_path)
    state.protect("2")
    api = Mock()
    with pytest.raises(Problem):
        asyncio.run(
            runner.experiment(
                Namespace(command="run"),
                runner.Lab(bot="55", source="1", target="2", sandbox="3"),
                state,
                api,
                "",
                tmp_path,
                {},
            )
        )
    api.get.assert_not_called()


def test_cycle(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "BASE", tmp_path)
    src = lab_data("basic")
    dst = asyncio.run(scan(reader(inventory("2")), "2"))
    dst.guild["name"] = TARGET
    state = State(tmp_path)
    lab = runner.Lab(bot="55", source="1", target="2", sandbox="3")

    class LabWriter(Sim):
        async def send(self, kind, action, dest, body, token, file):
            if kind == "guild":
                self.target.guild.update(body)
                return {}
            return await super().send(kind, action, dest, body, token, file)

    api = Mock(get=AsyncMock(side_effect=lambda *_: dst.items["channels"]))

    def invoke(command):
        stats = {}
        with (
            patch.object(runner, "scan", AsyncMock(side_effect=[src, dst, dst, src])),
            patch.object(runner, "Writer", return_value=LabWriter(dst)) as writer,
        ):
            ok = asyncio.run(
                runner.experiment(
                    Namespace(command=command, scenario="basic"),
                    lab,
                    state,
                    api,
                    "",
                    tmp_path,
                    stats,
                )
            )
            if command == "plan":
                writer.assert_not_called()
            assert ok, stats
        return stats

    assert invoke("plan")["operations"] > 0
    stats = invoke("run")
    assert (
        stats["parity"] == 100
        and stats["source_unchanged"]
        and stats["repeat_operations"] == 0
    )
    assert invoke("run")["operations"] == 0
    assert (tmp_path / "reports/2/verification.html").exists()


def test_cli_guards(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "BASE", tmp_path)
    (tmp_path / "lab.toml").write_text('bot="55"\nsource="1"\ntarget="2"\nsandbox="3"')
    with patch.object(runner, "connect", AsyncMock(return_value=True)) as connect:
        for args in (
            "run basic --confirm 2",
            "run basic --live --sandbox --confirm 2",
            "seed large --live --confirm 2",
        ):
            monkeypatch.setattr("sys.argv", ["experiment", *args.split()])
            with pytest.raises(SystemExit):
                runner.main()
        connect.assert_not_called()
        monkeypatch.setattr(
            "sys.argv", "experiment run basic --live --sandbox --confirm 3".split()
        )
        assert runner.main() == 0
        assert connect.call_args.args[-1]["target"] == "3"
        monkeypatch.setattr("sys.argv", ["experiment", "report"])
        assert runner.main() == 0
        connect.assert_awaited_once()


def test_private_token(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "BASE", tmp_path)
    monkeypatch.delenv("DISCORD_EXPERIMENT_BOT_TOKEN", raising=False)
    path = tmp_path / "bot.token"
    path.write_text("dummy\n")
    path.chmod(0o644)
    with pytest.raises(Problem):
        runner.bot_token()
    path.chmod(0o600)
    assert runner.bot_token() == "dummy"
    monkeypatch.setenv("DISCORD_EXPERIMENT_BOT_TOKEN", "override")
    assert runner.bot_token() == "override"


def test_seeder_resolves_ids_and_retries_only_rate_limits():
    from .test_transport import Response

    data = inventory()
    data[""]["name"] = SOURCE
    src = asyncio.run(scan(reader(data), "1"))
    session = Mock()

    class JsonResponse(Response):
        async def json(self):
            return self.payload

    session.post.side_effect = [
        JsonResponse(429, {"retry_after": 0.5}),
        *[JsonResponse(201, {"id": str(100 + i)}) for i in range(18)],
    ]
    with patch("experiments.seed.asyncio.sleep", new_callable=AsyncMock) as sleep:
        assert asyncio.run(seed(session, "dummy", src, "permissions")) == 18
        sleep.assert_awaited_once_with(0.5)
    calls = session.post.call_args_list
    assert all(
        "/guilds/1/" in call.args[0] and not call.kwargs["allow_redirects"]
        for call in calls
    )
    room = calls[9].kwargs["json"]
    assert room["parent_id"] == "105"
    assert [o["id"] for o in room["permission_overwrites"]] == ["1", "100", "104", "20"]
    session.post.reset_mock()
    session.post.side_effect = [JsonResponse(503, {})]
    with pytest.raises(Problem, match="503"):
        asyncio.run(seed(session, "dummy", src, "basic"))
    session.post.assert_called_once()


def test_tied_lab_roles():
    from experiments.seed import fixture_order

    src = lab_data("basic")
    assert fixture_order(src) == []
    for role in src.items["roles"][1:]:
        role["position"] = 1
    # Discord resolves ties with older (lower ID) roles above newer ones.
    assert fixture_order(src) == [
        dict(id=str(105 - i), position=i) for i in range(1, 6)
    ]
    src.items["roles"][-1]["name"] = "unrelated"
    with pytest.raises(Problem):
        fixture_order(src)
