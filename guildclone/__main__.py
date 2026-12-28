"""Pixi entry points. No network work happens during argument parsing."""

import argparse
import asyncio
import fcntl
import logging
import os
import re
import tomllib
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

import aiohttp
import discord
from pydantic import ValidationError
from rich.console import Console
from rich.progress import Progress
from rich.prompt import Prompt

from .api import Reader, Writer
from .inventory import scan
from .models import Config, Problem, Row, load_snapshot, save_json
from .plan import build
from .restore import execute
from .state import State
from .translate import identities
from .verify import EXCLUDED, compare, report

out = Console(markup=False)


def snowflake(value: str) -> str:
    if not re.fullmatch("[1-9][0-9]{0,19}", value) or int(value) >= 2**64:
        raise argparse.ArgumentTypeError("Expected a Discord snowflake")
    return value


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        prog="guildclone",
        description="Portable structural backups for Discord bot accounts",
    )
    sub = cli.add_subparsers(dest="command", required=True)
    for name in ("export", "restore", "verify"):
        p = sub.add_parser(name)
        p.add_argument(
            "--config",
            type=Path,
            help="TOML configuration, defaults to config.toml if present",
        )
        if name == "verify":
            p.add_argument("--source", type=snowflake, required=True)
            p.add_argument("--target", type=snowflake, required=True)
        else:
            p.add_argument("--guild", type=snowflake, required=True)
        if name == "restore":
            p.add_argument(
                "--snapshot", type=Path, help="Snapshot JSON or its directory"
            )
            p.add_argument(
                "--dry-run",
                action="store_true",
                help="Plan only, without Discord writes",
            )
            p.add_argument(
                "--clean",
                action="store_true",
                help="Remove unmapped channels and ordinary roles after confirmation",
            )
            p.add_argument(
                "--allow-missing-principals",
                action="store_true",
                help="Defer new channels with missing members or roles",
            )
            p.add_argument(
                "--confirm-target",
                type=snowflake,
                help="Confirm destructive changes by repeating destination ID",
            )
            p.add_argument(
                "--not-created",
                action="append",
                default=[],
                metavar="OPERATION",
                help="Confirm an uncertain operation did not create a resource",
            )
    return cli


def summarize(base: Path, result: Row) -> int:
    report(base, result)
    if result["parity"] is None:
        out.print("Verification unavailable. Inspect failed operations.", style="red")
    else:
        out.print(
            f"Verified {result['restored']}/{result['exported']} resources. Parity {result['parity']}%. Permission discrepancies {result['permission_discrepancies']}."
        )
    out.print("Reports", base / "reports" / result["target"])
    out.print(
        "Full parity" if result["success"] else "Incomplete",
        style="green" if result["success"] else "red",
    )
    return 0 if result["success"] else 1


async def run(
    args: argparse.Namespace, cfg: Config, state: State, api: Reader, token: str
) -> int:
    base = Path(cfg.directory)
    if args.command == "export":
        state.protect(args.guild)
        with out.status("Reading guild and assets"):
            src = await scan(api, args.guild, base, cfg.profiles)
        path = base / "snapshots" / src.id / src.captured
        out.print(
            f"Exported {src.count()} resources and {len(src.assets)} assets", path
        )
        out.print("Excluded", ", ".join(EXCLUDED))
        for issue in src.issues:
            out.print(issue, style="yellow")
        return int(bool(src.issues))
    if args.command == "verify":
        state.protect(args.source)
        if args.source == args.target:
            raise Problem("Expected two different guilds")
        src = await scan(api, args.source, profiles=cfg.profiles)
        target = args.target
    else:
        src, root = load_snapshot(base, args.snapshot, state.sources())
        state.protect(src.id)
        target = args.guild
        state.guard(src.id, target)
    dst = await scan(api, target)
    explicit = cfg.mappings.get(src.id, {}).get(target, {})
    ids = identities(src, dst, state.mappings(src.id, target), explicit)
    if args.command == "verify":
        return summarize(base, compare(src, dst, ids))
    plan = build(src, dst, ids, args.allow_missing_principals, args.clean)
    plan.issues.extend(src.issues)
    recovery = []
    for op, source, kind, key in state.uncertain(target):
        if source == src.id and key in explicit and op not in args.not_created:
            recovery.append((op, explicit[key]))
        elif source == src.id and op in args.not_created and key not in ids:
            recovery.append((op, None))
        else:
            plan.blockers.append(
                f"Uncertain {kind} create {op} for source {source} resource {key}. Map it explicitly or confirm --not-created {op} after inspection."
            )
    if recovery:
        plan.destructive = True
    if args.not_created and set(args.not_created) - {
        o for o, v in recovery if v is None
    }:
        plan.blockers.append("Unknown or contradictory --not-created token")
    save_json(
        base / "reports" / target / "plan.json",
        dict(
            source=src.id,
            target=target,
            snapshot=src.captured,
            operations=[asdict(op) for op in plan.operations],
            issues=plan.issues,
            blockers=plan.blockers,
            recovery=recovery,
        ),
    )
    out.print(f"Snapshot {src.captured} from {src.id} → {target}")
    for op in plan.operations:
        out.print(op.action, op.kind, op.key, ", ".join(op.fields))
    for msg in plan.issues:
        out.print(msg, style="yellow")
    for msg in plan.blockers:
        out.print(msg, style="red")
    if plan.blockers:
        return summarize(base, compare(src, dst, ids, plan.issues, plan.blockers))
    if args.dry_run:
        out.print(
            f"Dry run. {len(plan.operations)} planned operations. No Discord writes."
        )
        return int(bool(plan.issues))
    if args.confirm_target is not None and args.confirm_target != target:
        raise Problem("Confirmation mismatch")
    if plan.destructive:
        if not args.confirm_target and (
            not out.is_terminal
            or Prompt.ask("Confirm changes by entering destination ID") != target
        ):
            raise Problem(
                "Confirmation required. Use --confirm-target with the destination ID"
            )
    for op, val in recovery:
        state.finish(op, val, "reconciled" if val else "absent")
    writer = Writer(api.session, token, state, src.id, dst)
    failures = []
    with Progress(console=out) as progress:
        task = progress.add_task("Restoring", total=len(plan.operations))
        try:
            await execute(
                plan,
                src,
                dst,
                ids,
                state,
                writer,
                api,
                root,
                lambda _: progress.advance(task),
            )
        except Exception as exc:
            failures.append(
                str(exc) if isinstance(exc, Problem) else type(exc).__name__
            )
            out.print("Stopped", failures[-1], style="red")
    try:
        fresh = await scan(api, target)
    except Exception as exc:
        failures.append("Post-restore inventory unavailable " + type(exc).__name__)
        result = dict(
            source=src.id,
            target=target,
            exported=src.count(),
            failed=failures,
            unsupported=plan.issues,
            success=False,
            excluded=EXCLUDED,
            restored=0,
            parity=None,
            differences=[],
            checks=0,
            matched=0,
            permission_discrepancies=None,
        )
        return summarize(base, result)
    return summarize(base, compare(src, fresh, ids, plan.issues, failures))


async def connect(args: argparse.Namespace, cfg: Config, state: State) -> int:
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token or any(c.isspace() for c in token):
        raise Problem("Set DISCORD_BOT_TOKEN to a raw bot token")
    async with (
        discord.Client(intents=discord.Intents.none()) as client,
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as session,
    ):
        await client.login(token)
        if not client.user or not client.user.bot:
            raise Problem("Bot account required")
        return await run(args, cfg, state, Reader(client, session), token)


def main() -> int:
    args = parser().parse_args()
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    try:
        path = args.config or Path("config.toml")
        cfg = Config.model_validate(
            tomllib.loads(path.read_text()) if args.config or path.exists() else {}
        )
        base = Path(cfg.directory)
        base.mkdir(parents=True, exist_ok=True)
        with (base / "workspace.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem("Another operation is using this workspace") from None
            state = State(base)
            with closing(state.db):
                return asyncio.run(connect(args, cfg, state))
    except Problem as exc:
        out.print(str(exc), style="red")
    except ValidationError as exc:
        for e in exc.errors(include_input=False):
            out.print("Invalid configuration or snapshot", e["loc"], e["type"])
    except KeyboardInterrupt:
        out.print("Interrupted. Inspect the next dry run before resuming.")
    except Exception as exc:
        out.print("Command failed", type(exc).__name__, style="red")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
