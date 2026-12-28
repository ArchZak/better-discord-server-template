"""Opt-in live lab. State and historical reports live under data/experiments."""

import argparse
import asyncio
import fcntl
import json
import logging
import os
import stat
import tomllib
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import aiohttp
import discord

from guildclone.api import Reader, Writer
from guildclone.inventory import scan
from guildclone.models import ID, Problem, Strict, save_json
from guildclone.plan import build
from guildclone.restore import execute
from guildclone.state import State
from guildclone.translate import identities
from guildclone.verify import compare, report

from .seed import SCENARIOS, SOURCE, TARGET, fixture_order, pending, seed

BASE = Path("data/experiments")


class Lab(Strict):
    bot: ID
    source: ID
    target: ID
    sandbox: ID

    def model_post_init(self, context):
        if len({self.bot, self.source, self.target, self.sandbox}) != 4:
            raise ValueError("Expected distinct bot and guild IDs")


def starter_ids(src, dst):
    # Only on first use, with pristine, matching Discord starter channels.
    pairs = {}
    for c in dst.items["channels"]:
        key = (c["type"], c["name"].lower())
        matches = [
            s for s in src.items["channels"] if (s["type"], s["name"].lower()) == key
        ]
        if (
            key
            not in {
                (4, "text channels"),
                (4, "voice channels"),
                (0, "general"),
                (2, "general"),
            }
            or len(matches) != 1
            or c["permission_overwrites"]
            or matches[0]["id"] in pairs
        ):
            raise Problem("Unexpected starter channels. Inspect the target.")
        pairs[matches[0]["id"]] = c["id"]
    return pairs


@contextmanager
def timed(stats, phase):
    start = monotonic()
    stats["phase"] = phase
    try:
        yield
    finally:
        stats[phase + "_seconds"] = round(monotonic() - start, 3)


async def experiment(args, lab, state, api, token, folder, stats):
    sandbox = getattr(args, "sandbox", False)
    target = lab.sandbox if sandbox else lab.target
    expected = "GuildClone — Sandbox" if sandbox else TARGET
    state.guard(lab.source, target)
    state.protect(lab.source)
    with timed(stats, "export"):
        src = await scan(api, lab.source, BASE if args.command != "seed" else None)
        _, missing = pending(src, args.scenario)
    if args.command == "seed":
        with timed(stats, "seed"):
            stats["created"] = await seed(api.session, token, src, args.scenario)
            seeded = await scan(api, src.id)
            if positions := fixture_order(seeded):
                # Discord rejects positions above the bot's current numeric
                # position. Reinsert tied roles at their shared position, top first.
                roles = seeded.index("roles")
                moves = [
                    dict(id=p["id"], position=roles[p["id"]]["position"])
                    for p in reversed(positions)
                ]
                try:
                    await api.client.http.move_role_position(
                        int(src.id), moves, reason="guildclone-fixture-order"
                    )
                except discord.HTTPException as exc:
                    raise Problem(
                        f"Role order HTTP {exc.status}, code {exc.code}"
                    ) from None
                seeded = await scan(api, src.id)
                if any(
                    seeded.index("roles")[p["id"]]["position"] != p["position"]
                    for p in positions
                ) or fixture_order(seeded):
                    raise Problem("Fixture ordering failed")
            if pending(seeded, args.scenario)[1]:
                raise Problem("Incomplete fixture")
        return True
    if missing:
        raise Problem("Seed the selected scenario first")
    root = BASE / "snapshots" / src.id / src.captured
    stats["snapshot"] = str(root)
    with timed(stats, "preflight"):
        dst = await scan(api, target)
        saved = state.mappings(src.id, dst.id)
        if dst.guild["owner_id"] != src.guild["owner_id"] or dst.guild["name"] not in (
            [expected, SOURCE] if saved else [expected]
        ):
            raise Problem("Unexpected lab destination")
        ids = identities(src, dst, saved, {} if saved else starter_ids(src, dst))
        plan = build(src, dst, ids)
        if state.uncertain(dst.id):
            plan.blockers.append("Reconcile uncertain creates first")
        plan.issues.extend(src.issues + dst.issues)
        save_json(
            folder / "plan.json",
            dict(
                operations=[asdict(op) for op in plan.operations],
                issues=plan.issues,
                blockers=plan.blockers,
            ),
        )
        stats["operations"] = len(plan.operations)
        if plan.blockers or plan.issues:
            return False
    if args.command == "plan":
        return True
    with timed(stats, "restore"):
        writer = Writer(api.session, token, state, src.id, dst)
        await execute(plan, src, dst, ids, state, writer, api, root, lambda _: None)
    with timed(stats, "verify"):
        fresh = await scan(api, dst.id)
        live = await scan(api, src.id)
        same = {r["id"]: r["id"] for group in src.items.values() for r in group}
        drift = compare(src, live, identities(src, live, same, {}))
        report(folder, drift)
        stats["source_unchanged"] = drift["success"]
        mapped = identities(src, fresh, state.mappings(src.id, dst.id), {})
        result = compare(src, fresh, mapped)
        report(folder, result)
        for key in ("parity", "permission_discrepancies", "exported", "restored"):
            stats[key] = result[key]
    with timed(stats, "repeat"):
        repeat = build(src, fresh, mapped)
        save_json(
            folder / "repeat.json",
            dict(
                operations=[asdict(op) for op in repeat.operations],
                issues=repeat.issues,
                blockers=repeat.blockers,
            ),
        )
        stats["repeat_operations"] = len(repeat.operations)
    return (
        result["success"]
        and drift["success"]
        and not (repeat.operations or repeat.issues or repeat.blockers)
    )


def bot_token():
    token = os.getenv("DISCORD_EXPERIMENT_BOT_TOKEN", "").strip()
    path = BASE / "bot.token"
    if not token and path.exists():
        with os.fdopen(
            os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        ) as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise Problem(
                    "Require a private token file owned by this user (chmod 600 data/experiments/bot.token)"
                )
            token = stream.read().strip()
    if not token or any(c.isspace() for c in token):
        raise Problem("Set DISCORD_EXPERIMENT_BOT_TOKEN to the dedicated bot token")
    return token


async def connect(args, lab, state, folder, stats):
    token = bot_token()
    trace = aiohttp.TraceConfig()

    async def start(session, context, params):
        stats["requests"] += 1

    async def end(session, context, params):
        if params.response.status == 429:
            stats["rate_limits"] += 1
            delay = params.response.headers.get("Retry-After", "0")
            if delay.partition(".")[0].isdigit() and (
                "." not in delay or delay.partition(".")[2].isdigit()
            ):
                stats["retry_after_seconds"] += float(delay)

    trace.on_request_start.append(start)
    trace.on_request_end.append(end)
    async with (
        discord.Client(intents=discord.Intents.none(), http_trace=trace) as client,
        aiohttp.ClientSession(
            trace_configs=[trace], timeout=aiohttp.ClientTimeout(total=60)
        ) as session,
    ):
        await client.login(token)
        if not client.user or not client.user.bot or str(client.user.id) != lab.bot:
            raise Problem("Expected the configured lab bot")
        return await experiment(
            args, lab, state, Reader(client, session), token, folder, stats
        )


def main():
    cli = argparse.ArgumentParser()
    sub = cli.add_subparsers(dest="command", required=True)
    sub.add_parser("report")
    for action in ("seed", "plan", "run"):
        p = sub.add_parser(action)
        p.add_argument("scenario", choices=SCENARIOS)
        p.add_argument("--live", required=True, action="store_true")
        if action != "seed":
            p.add_argument(
                "--sandbox", action="store_true", help="Use the sandbox as destination"
            )
        if action != "plan":
            p.add_argument(
                "--confirm",
                required=True,
                help="Repeat source ID for seed or target ID for run",
            )
    args = cli.parse_args()
    if args.command == "report":
        for path in sorted(BASE.glob("results/*/summary.json")):
            print(path.parent.name, json.loads(path.read_text()))
        return 0
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    try:
        lab = Lab.model_validate(tomllib.loads((BASE / "lab.toml").read_text()))
    except (OSError, ValueError):
        cli.error(
            "Configure distinct bot, source, target and sandbox IDs in data/experiments/lab.toml"
        )
    target = lab.sandbox if getattr(args, "sandbox", False) else lab.target
    if args.command != "plan" and args.confirm != (
        lab.source if args.command == "seed" else target
    ):
        cli.error("Guild confirmation mismatch")
    folder = BASE / "results" / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    stats = dict(
        command=args.command,
        scenario=args.scenario,
        source=lab.source,
        target=target,
        success=False,
        requests=0,
        rate_limits=0,
        retry_after_seconds=0,
    )
    try:
        with (BASE / "workspace.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            state = State(BASE)
            with closing(state.db):
                stats["success"] = asyncio.run(connect(args, lab, state, folder, stats))
    except (Exception, KeyboardInterrupt) as exc:
        stats["error"] = str(exc) if isinstance(exc, Problem) else type(exc).__name__
        return 2
    finally:
        save_json(folder / "summary.json", stats)
        print(folder, stats)
    return int(not stats["success"])


if __name__ == "__main__":
    raise SystemExit(main())
