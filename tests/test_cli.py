import asyncio
import json
from unittest.mock import patch

import pytest

from guildclone.__main__ import parser, run
from guildclone.models import Config, Problem
from guildclone.state import State

from .test_inventory import inventory, reader, role


def test_cli_offline(tmp_path):
    cfg = Config(directory=str(tmp_path))
    state = State(tmp_path)
    src = inventory()
    dst = inventory("2")

    def invoke(cmd, data):
        return asyncio.run(
            run(parser().parse_args(cmd.split()), cfg, state, reader(data), "fake")
        )

    with patch("guildclone.__main__.Writer") as writer:
        assert invoke("export --guild 1", src) == 0
        with pytest.raises(Problem):
            invoke("restore --guild 1", src)
        dst[""]["roles"].append(role("34"))
        assert invoke("restore --guild 2 --clean --dry-run", dst) == 0
        plan = json.loads((tmp_path / "reports/2/plan.json").read_text())
        assert plan["operations"] == [
            dict(kind="roles", action="delete", key="34", fields=[])
        ]
        with pytest.raises(Problem):
            invoke("restore --guild 2 --clean --confirm-target 3", dst)
        writer.assert_not_called()
    dst[""]["roles"].pop()
    assert invoke("restore --guild 2", dst) == 0
    assert json.loads((tmp_path / "reports/2/verification.json").read_text())["success"]
    state.begin("1", "2", "run", "roles", "66", "create")
    assert invoke("restore --guild 2", dst) == 1
    state.protect("2")
    with pytest.raises(Problem):
        invoke(
            "restore --guild 2 --snapshot " + str(next(tmp_path.glob("snapshots/1/*"))),
            dst,
        )


def test_shared_preflight_requires_explicit_recovery(tmp_path):
    from guildclone.inventory import scan
    from guildclone.plan import preflight
    from guildclone.translate import identities

    state = State(tmp_path)
    src = asyncio.run(scan(reader(inventory()), "1"))
    dst = asyncio.run(scan(reader(inventory("2")), "2"))
    ids = identities(src, dst, {}, {})
    op = state.begin("1", "2", "run", "channels", "66", "create")
    assert preflight(src, dst, ids, state).blockers
    assert preflight(src, dst, ids, state, not_created=("unknown",)).blockers
    plan = preflight(src, dst, ids, state, not_created=(op,))
    assert plan.destructive and not plan.blockers
    assert plan.preview(src, dst)["recovery"] == [(op, None)]
    assert state.uncertain("2")
    dst.issues.append("unsupported destination field")
    assert dst.issues[0] in preflight(src, dst, ids, state).issues
