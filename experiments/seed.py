"""Dedicated lab source setup for live fixtures."""

import asyncio

import discord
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
    shared = []
    if name == "large":
        shared = [dict(id=r, type=0, allow="0", deny="2048") for r in roles]
        shared.append(dict(id=owner, type=1, allow="2048", deny="0"))
    for category in categories:
        yield "channels", dict(name=category, type=4, permission_overwrites=shared)
    for i in range(51 if name == "large" else 10):
        overwrites = list(shared)
        if name == "large" and i == 50:
            overwrites[0] = dict(overwrites[0], deny="1024")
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
                **(
                    {"available_tags": [{"name": "Open"}, {"name": "Resolved"}]}
                    if name == "community"
                    else {}
                ),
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


def community_channels(guild):
    for suffix, deny in (("rules", "2048"), ("updates", "1024")):
        yield (
            "channels",
            dict(
                name="gc-community-" + suffix,
                type=0,
                permission_overwrites=[dict(id=guild, type=0, allow="0", deny=deny)],
            ),
        )


def pending(src: Snapshot, name):
    if src.guild["name"] != SOURCE:
        raise Problem("Unexpected fixture source")
    if name == "community" and "COMMUNITY" not in src.guild["features"]:
        raise Problem("Enable Community on the source before seeding forums")
    return missing_resources(src, fixture(name, src.id, src.guild["owner_id"]))


def missing_resources(src, resources):
    ids = {}
    tasks = []
    for kind, body in resources:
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
                if "available_tags" in expected and [
                    t["name"] for t in current.get("available_tags", [])
                ] != [t["name"] for t in expected["available_tags"]]:
                    raise Problem("Fixture forum tags changed")
            elif kind == "rules" and (
                current["enabled"]
                or current["trigger_type"] != body["trigger_type"]
                or current["trigger_metadata"].get("keyword_filter")
                != body["trigger_metadata"]["keyword_filter"]
            ):
                raise Problem("Fixture moderation rule changed")
            elif kind == "roles" and (
                current["managed"] or int(current["permissions"])
            ):
                raise Problem("Fixture role changed")
            ids[body["name"]] = current["id"]
        else:
            tasks.append((kind, body))
    return ids, tasks


def resolve(body, ids):
    if "permission_overwrites" not in body:
        return body
    if "parent_id" in body:
        body = dict(body, parent_id=ids[body["parent_id"]])
    return dict(
        body,
        permission_overwrites=[
            dict(o, id=ids.get(o["id"], o["id"])) for o in body["permission_overwrites"]
        ],
    )


async def seed(session, token, src, name):
    return await create_resources(session, token, src, *pending(src, name))


async def enable_community(api, token, src):
    if src.guild["name"] != SOURCE or "COMMUNITY" in src.guild["features"]:
        raise Problem("Expected a non-Community lab source")
    ids, tasks = missing_resources(src, community_channels(src.id))
    await create_resources(api.session, token, src, ids, tasks)
    try:
        await api.client.http.edit_guild(
            int(src.id),
            reason="guildclone-lab-community",
            features=[*src.guild["features"], "COMMUNITY"],
            verification_level=max(1, src.guild["verification_level"]),
            explicit_content_filter=2,
            default_message_notifications=1,
            rules_channel_id=ids["gc-community-rules"],
            public_updates_channel_id=ids["gc-community-updates"],
        )
    except discord.HTTPException as exc:
        raise Problem(f"Community setup HTTP {exc.status}, code {exc.code}") from None
    return len(tasks)


async def create_resources(session, token, src, ids, tasks):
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
