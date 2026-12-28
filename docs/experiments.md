# Live Discord experiments

Use three private disposable servers owned by the same account. Start with the personal server template and leave its starter channels intact. Install a dedicated private bot with Administrator and Server Members Intent on all three. Do not install it on production. The experiment commands share a lock and a separate SQLite database under the Git-ignored `data/experiments/` directory. Keep this directory private and preserve it across runs.

Create `data/experiments/lab.toml` with the bot user ID and guild IDs as strings. Use the following names exactly.

```toml
bot = "100000000000000001"
source = "100000000000000002"  # GuildClone — Source
target = "100000000000000003"  # GuildClone — Target
sandbox = "100000000000000004" # GuildClone — Sandbox
```

Set `DISCORD_EXPERIMENT_BOT_TOKEN` in the process environment using your secret manager. Alternatively, save the raw token to `data/experiments/bot.token` with mode 600. The environment takes precedence. The runner checks bot identity before accessing any guild.

## First run

Replace SOURCE_ID and TARGET_ID with the corresponding IDs from the file.

```sh
pixi run experiment seed basic --live --confirm SOURCE_ID
pixi run experiment plan basic --live
# Inspect the printed results directory's plan.json before applying.
pixi run experiment run basic --live --confirm TARGET_ID
pixi run experiment report
```

Only `seed` changes the lab source. It creates missing fixture resources and makes tied fixture role positions explicit, preserving their relative order. It refuses to reorder unrelated roles. After a timeout, inspect the server and audit log before retrying. Seeding is cumulative. The scenario argument checks that its fixture is present, and restoration covers the entire server. Run basic first for an isolated baseline.

| Scenario | Added resources |
| --- | --- |
| basic | Five roles, three categories and ten text channels |
| permissions | Five roles and ten private rooms with opposing role overrides and an owner override |
| large | 51 rooms with 21 role overwrites each, totaling 1,071 |
| community | Forum channels and a disabled keyword rule. Enable Community on the source first |

The first plan pairs unique matching default text and voice channels and categories. Other mappings come from the restore database. **A successful restore copies the source name onto the destination.** Use IDs to distinguish them. No experiment invokes cleanup. Add `--sandbox` to plan and run and confirm the sandbox ID to use the alternate destination.

## Reading the results

Each invocation writes a timestamped summary under `data/experiments/results/`. The offline report command lists these summaries. Request counts include login and downloads. Retry seconds sum numeric Retry-After headers on HTTP 429 responses, excluding proactive waits. Timings include elapsed waits.

A run stops before writes on plan blockers or unsupported findings. After restoration, inspect the HTML and JSON under `reports/TARGET_ID` for snapshot parity and `reports/SOURCE_ID` for source drift. Any discrepancy fails the run. The second plan in `repeat.json` must be empty. Rerun the same command to exercise a second actual restore. Exit codes are 0 for success, 1 for failed checks and 2 for command errors.

For a practical check, assign a non-admin tester the permissions fixture's member role on both servers. They should see room 0 and be unable to see room 1. Add the muted role and verify the explicit member allow still permits sending in room 0. Check both clients before removing the roles. The owner bypasses channel restrictions.

For recovery testing, interrupt a sandbox restore and preview again. For uncertain creates follow [the recovery procedure](../README.md#recover-after-interruption) using a separate CLI config with `directory = "data/experiments"` and the experiment snapshot. Keep the normal CLI and runner sequential. Never delete the mapping database to unblock a run.
