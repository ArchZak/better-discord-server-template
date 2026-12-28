"""Dedicated lab source setup for fixtures and role ordering."""

import asyncio

from discord.http import Route

from guildclone.models import Problem, Snapshot

SCENARIOS = ("basic", "permissions", "large", "community")
SOURCE = "GuildClone — Source"
TARGET = "GuildClone — Target"


def fixture(name, guild, owner):
    prefix = f"gc-{name}-"
    count = 21 if name == "large" else 5
    roles = [
        prefix + label for label in ("member", "vip", "moderator", "staff", "muted")
    ]
    roles.extend(prefix + str(i) for i in range(5, count))
    for role in roles:
        yield "roles", dict(name=role, permissions="0")
    categories = [prefix + str(i) for i in range(3)]
    for category in categories:
        yield "channels", dict(name=category, type=4)
    for i in range(51 if name == "large" else 10):
        overwrites = []
        if name == "large":
            overwrites = [dict(id=r, type=0, allow="0", deny="2048") for r in roles]
        if name == "permissions":
            overwrites = [
                dict(id=guild, type=0, deny="1024", allow="0"),
                dict(id=roles[i % 4], type=0, allow="3072", deny="0"),
                dict(id=roles[4], type=0, allow="0", deny="2048"),
                dict(id=owner, type=1, allow="1024", deny="0"),
            ]
        yield (
            "channels",
            dict(
                name=prefix + "room-" + str(i),
                type=15 if name == "community" else 0,
                parent_id=categories[i % 3],
                permission_overwrites=overwrites,
            ),
        )
    if name == "community":
        yield (
            "rules",
            dict(
                name=prefix + "keyword",
                event_type=1,
                trigger_type=1,
                trigger_metadata={"keyword_filter": ["gc-test-word"]},
                actions=[{"type": 1}],
                enabled=False,
            ),
        )


def pending(src: Snapshot, name):
    if src.guild["name"] != SOURCE:
        raise Problem("Unexpected fixture source")
    if name == "community" and "COMMUNITY" not in src.guild["features"]:
        raise Problem("Enable Community on the source before seeding forums")
    ids = {}
    tasks = []
    for kind, body in fixture(name, src.id, src.guild["owner_id"]):
        matches = [r for r in src.items[kind] if r["name"] == body["name"]]
        if len(matches) > 1:
            raise Problem("Duplicate fixture resource")
        if matches:
            current = matches[0]
            if kind == "channels":
                expected = resolve(body, ids)
                fields = ("type", "parent_id")
                if any(current.get(k) != expected.get(k) for k in fields) or sorted(
                    current["permission_overwrites"], key=lambda o: o["id"]
                ) != sorted(
                    expected.get("permission_overwrites", []), key=lambda o: o["id"]
                ):
                    raise Problem("Fixture channel changed")
            elif kind == "roles" and (
                current["managed"] or int(current["permissions"])
            ):
                raise Problem("Fixture role changed")
            ids[body["name"]] = current["id"]
        else:
            tasks.append((kind, body))
    return ids, tasks


def resolve(body, ids):
    if "parent_id" not in body:
        return body
    return dict(
        body,
        parent_id=ids.get(body["parent_id"], body["parent_id"]),
        permission_overwrites=[
            dict(o, id=ids.get(o["id"], o["id"])) for o in body["permission_overwrites"]
        ],
    )


async def seed(session, token, src, name):
    ids, tasks = pending(src, name)
    for kind, body in tasks:
        path = {
            "roles": "roles",
            "channels": "channels",
            "rules": "auto-moderation/rules",
        }[kind]
        for attempt in range(6):
            async with session.post(
                f"{Route.BASE}/guilds/{src.id}/{path}",
                headers={
                    "Authorization": "Bot " + token,
                    "X-Audit-Log-Reason": "guildclone-fixture",
                },
                json=resolve(body, ids),
                allow_redirects=False,
            ) as response:
                if response.status == 429:
                    await asyncio.sleep(float((await response.json())["retry_after"]))
                    continue
                if not 200 <= response.status < 300:
                    raise Problem(
                        f"Fixture {kind} creation failed HTTP {response.status}"
                    )
                ids[body["name"]] = (await response.json())["id"]
                if response.headers.get("X-RateLimit-Remaining") == "0":
                    await asyncio.sleep(
                        float(response.headers.get("X-RateLimit-Reset-After", "1"))
                    )
                break
        else:
            raise Problem("Fixture rate limit retries exhausted")
    return len(tasks)


def fixture_order(src):
    """Expand tied positions without changing the effective lab role order."""
    from guildclone.plan import ordered

    roles = ordered(src, "roles")
    if len({r["position"] for r in roles}) == len(roles):
        return []
    if (
        src.guild["name"] != SOURCE
        or roles[-1].get("tags", {}).get("bot_id") != src.guild["_bot_id"]
        or roles[0]["id"] != src.id
    ):
        raise Problem("Expected the lab bot above all fixture roles")
    allowed = {
        body["name"]
        for name in SCENARIOS
        for kind, body in fixture(name, src.id, src.guild["owner_id"])
        if kind == "roles"
    }
    if any(
        r["managed"] or r["name"] not in allowed or int(r["permissions"])
        for r in roles[1:-1]
    ):
        raise Problem("Refusing to reorder non-fixture roles")
    return [dict(id=r["id"], position=i) for i, r in enumerate(roles[1:-1], 1)]
