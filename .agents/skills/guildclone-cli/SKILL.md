---
name: guildclone-cli
description: Explain, operate, or troubleshoot this repository’s Pixi-based GuildClone CLI for Discord configuration exports, restore previews, verification, interrupted restores, and private lab experiments.
---

# GuildClone CLI

Run from the repository root. For questions about behavior, use command help and local code. A request to explain or preview a restore does not authorize applying it.

## Choose the operation

Run `pixi install --locked` for a fresh checkout. Use `pixi run restore --help` or the corresponding task's `--help` offline. Replace uppercase placeholders with decimal guild IDs and trusted local paths. The CLI copies server configuration. It does not migrate messages, invite members, or assign member roles.

| Goal | Command | Effect |
| --- | --- | --- |
| Capture a backup | `pixi run export --guild SOURCE_ID` | Reads Discord, protects the source in SQLite and saves a snapshot and assets |
| Inspect changes | `pixi run restore --guild TARGET_ID --snapshot SNAPSHOT_PATH --dry-run` | Reads the destination, writes local state and a plan |
| Apply an authorized restore | `pixi run restore --guild TARGET_ID --snapshot SNAPSHOT_PATH` | Recalculates the plan, writes to the destination and verifies it against the snapshot |
| Compare current servers | `pixi run verify --source SOURCE_ID --target TARGET_ID` | Reads both live guilds, including changes since export |

Use the same `--config PATH` for every step when overriding `config.toml`. See [the example configuration](../../../config.example.toml) for role profiles and resource mappings. Keep the snapshot directory, assets and workspace database together for recovery. When only one source is registered, omitting `--snapshot` selects its latest complete backup. Pin the same snapshot for preview and apply.

## Check before writing

- Live operations require an official bot with Administrator and Server Members Intent. Use `DISCORD_BOT_TOKEN` in the environment. The CLI does not load .env automatically. Keep the token out of chat, logs and command arguments.
- Confirm a fresh, private destination by ID. Never restore into production. Check the bot role is above roles it must manage. Keep one writer per destination. Source protection is scoped to a workspace.
- Inspect `data/reports/TARGET_ID/plan.json` under the configured workspace (default `data/`). Check source, target, snapshot, blockers, issues and operations. Review everyone permissions, category inheritance, Community and AutoMod changes. Stop on unresolved blockers or changes outside the user's authorization.
- Unmapped destination resources are preserved by default. `--clean` irreversibly deletes unmapped channels, their contents and ordinary roles. Only use it for explicitly authorized deletion after previewing with `--dry-run --clean`. Treat `--confirm-target TARGET_ID` as confirmation of the entire recalculated plan.
- Missing principals normally block writes. If the user accepts partial restoration, `--allow-missing-principals` defers affected new channels and descendants. A gap on a mapped channel still blocks. Never strip an overwrite to proceed.

## Interpret results and recover

Exit 0 means the requested step completed without reported gaps. Preview success establishes feasibility only. Exit 1 indicates gaps or blockers. Exit 2 indicates a command error or missing confirmation. Read the current run's `verification.json` or `verification.html` in the target report directory. Later verification replaces those files. Check `success`, differences, failed operations, unsupported properties and permission discrepancies even when parity rounds to 100%. Effective access is simulated.

After interruption, preview again with the original workspace and snapshot. Preserve `state.sqlite3`. For an uncertain create, inspect the target and audit log for `guildclone-OPERATION`. Map an existing resource explicitly. Only after confirming it was never created, use `--not-created OPERATION` on both preview and apply. If the outcome remains unclear, stop. See [recovery steps](../../../README.md#recover-after-interruption).

## Lab and development

Use `pixi run test` for offline regressions and `pixi run experiment report` for local run history. For requested live experiments, follow [the lab guide](../../../docs/experiments.md). The runner uses a separate bot credential, allowlist and workspace. Only `seed` changes the lab source. Scenarios accumulate, so `run` restores the full source. Check for source drift and an empty repeat plan.

Trace command parsing in [the CLI](../../../guildclone/__main__.py), shared preflight in [the planner](../../../guildclone/plan.py), writes in [the executor](../../../guildclone/restore.py), and parity checks in [the verifier](../../../guildclone/verify.py).
