import pytest
from pydantic import ValidationError

from guildclone.models import Overwrite, Problem
from guildclone.permissions import effective, raw, synced
from guildclone.state import State


def test_permissions():
    high = 1 << 82

    def rule(key, allow=0, deny=0, t=0):
        o = Overwrite(id=key, type=t, allow=str(allow), deny=str(deny))
        return Overwrite.model_validate_json(o.model_dump_json()).model_dump()

    channel = dict(
        type=0,
        parent_id="5",
        permission_overwrites=[
            rule("1", high),
            rule("2", deny=2048),
            rule("3", 2048),
            rule("4", deny=2048, t=1),
        ],
    )
    roles = {"1": 1024, "2": 0, "3": 0}
    assert effective("1", roles, ("2", "3"), channel) == high + 3072
    assert effective("1", roles, ("2", "3"), channel, "4") == high + 1024
    assert synced(channel, {"5": channel.copy()})
    other = {
        **channel,
        "permission_overwrites": [*channel["permission_overwrites"], rule("6")],
    }
    assert not synced(channel, {"5": other})
    assert raw(other) - raw(channel) == {(0, "6", 0, 0)}
    with pytest.raises(ValidationError):
        rule("1", 1, 1)


def test_interrupted_create(tmp_path):
    state = State(tmp_path)
    state.protect("1")
    token = state.begin("1", "2", "run", "roles", "3", "create")
    state.db.close()
    state = State(tmp_path)
    assert state.uncertain("2") == [(token, "1", "roles", "3")]
    state.finish(token, "4")
    assert not state.uncertain("2")
    assert state.mappings("1", "2") == {"3": "4"}
    with pytest.raises(Problem):
        state.guard("9", "1")
    with pytest.raises(Problem):
        state.guard("2", "2")
