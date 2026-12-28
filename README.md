# Better Discord Server Template

Export a Discord server's configuration, restore it into a fresh guild and verify the result. The CLI creates channels with their individual overwrite arrays. It never submits a Discord template, so the [1,000-overwrite template limit](https://support.discord.com/hc/en-us/articles/360041033511-Server-Templates) does not apply to the aggregate inventory. Discord's individual resource limits still apply.

**Source protection** applies to every source recorded in the workspace, even on later runs with a different snapshot. Inventory uses a list of approved read routes. It excludes the [public widget request](https://docs.discord.com/developers/resources/guild#get-guild-widget), which can generate an invite. The writer checks the destination against the source registry and checks channel ownership before using a channel-specific route. Restore reads the backup locally and contacts only the destination for guild operations.

## Quick start

1. Install [Pixi](https://pixi.sh/). The lockfile covers macOS and Linux on arm64 and x86-64. Run commands from the repository root.
2. Use an official bot you control. Enable **Server Members Intent** in the [Developer Portal](https://discord.com/developers/applications) for the paginated role inventory. Full scans require Administrator because [Discord omits invisible channels](https://docs.discord.com/developers/topics/permissions#channel-visibility). The token itself has substantial power. Restrict it to trusted machines.
3. Create a fresh destination in Discord and install the bot there. [Applications cannot create guilds](https://docs.discord.com/developers/change-log#deprecating-guild-creation-by-apps). Place its role above all roles it must manage. Keep the destination private during reconstruction. Never point the restore command at production.
4. Set `DISCORD_BOT_TOKEN` in the environment using your secret manager. For an interactive zsh session the following reads it without echo or shell history. The CLI does not automatically source dotenv files.

```zsh
pixi install --locked
read -rs 'DISCORD_BOT_TOKEN?Bot token: '
export DISCORD_BOT_TOKEN
```

Replace SOURCE_ID and TARGET_ID with decimal guild IDs. Enable Developer Mode in Discord to copy them.

```sh
pixi run export --guild SOURCE_ID
pixi run restore --guild TARGET_ID --dry-run
pixi run restore --guild TARGET_ID
pixi run verify --source SOURCE_ID --target TARGET_ID
unset DISCORD_BOT_TOKEN
```

Export and verify read live Discord data. A dry run reads the destination and writes local state and a plan. It makes no Discord changes. Inspect the plan before applying it, particularly changes to everyone permissions, discovery, invite availability, Community and AutoMod. An actual restore recalculates the plan, asks for the target ID when confirmation is required, then verifies a fresh destination inventory against the snapshot. Standalone verify compares both live guilds, so it can detect source changes made after export.

## Workspace

Copy [config.example.toml](config.example.toml) to `config.toml` to change the workspace, add role combinations or supply explicit resource mappings. Each command also accepts `--config PATH`.

```text
data/
  state.sqlite3
  snapshots/SOURCE_ID/UTC_TIMESTAMP/
    snapshot.json
    assets/SHA256
  reports/TARGET_ID/
    plan.json
    verification.json
    verification.html
```

The snapshot uses schema version 1. IDs and permission bitfields are decimal strings. Asset records contain a SHA-256 digest, size and media type. Copy the entire timestamp directory to move a snapshot. The latest complete snapshot is selected automatically for a single recorded source. Otherwise use an explicit path.

```sh
pixi run restore --guild TARGET_ID --snapshot /backups/server/snapshot.json --dry-run
```

Keep a separate secure backup of SQLite with the CLI stopped. It holds protected source IDs, ID mappings, operation history and deferred overwrites. A portable snapshot alone cannot identify prior destination copies. Losing state can cause duplicate resources. Workspace protection cannot know about sources recorded only in a different workspace. Treat snapshots as trusted input. Checksums detect damaged files and do not authenticate the author.

Backups and reports can contain private channel topics, member IDs, role combinations and moderation rules. The default workspace is Git-ignored. Protect custom directories separately. Export retains member IDs for member-specific overwrites and deduplicates role combinations for other members. No messages or account tokens are stored.

## Restoration policy

- By default, a missing member or managed role blocks writes. Provision integrations and members independently. Bot roles match by bot identity and booster roles by the Discord tag. Saved and explicit mappings cannot override those checks. Ordinary roles and channels are never adopted by name.
- `--allow-missing-principals` records unresolved overwrites and defers entire new channels and descendants that need them. A gap on an already mapped channel remains blocking. Rerun after the missing principals exist. Review the incomplete report before granting access.
- Unmapped destination resources, including starter channels, are preserved and reported as extras. Use explicit mappings to adopt them. `--clean` requests deletion of **all unmapped destination channels and ordinary roles**, including channel contents. Preview it with `--dry-run --clean`. Deletion is irreversible. Never use it to recover from a lost mapping database.
- Destructive plans require interactive confirmation or `--confirm-target TARGET_ID`. This flag confirms the current plan, including deletion if combined with `--clean`. The CLI assumes a fresh target. Everyone and category edits can affect existing resources indirectly.
- Known feature and capacity gaps such as unavailable icons or insufficient expression slots are reported. Rerun once eligibility changes. Immutable media differences and changed AutoMod trigger types require manual resolution. There is no automatic rollback. Unexpected errors stop the run.
- One workspace operation runs at a time. Avoid concurrent server edits and separate writers using different workspaces. A Discord inventory spans multiple API calls and cannot be transactionally frozen.

## Recover after interruption

Rerun the same command with `--dry-run`. Completed creations have durable mappings. Live inspection determines which edits remain. An uncertain create blocks further writes to that destination because a lost response may conceal a successful operation.

1. Inspect the destination resource and audit log for `guildclone-OPERATION`, using the operation ID from the plan.
2. If the resource exists, add the source and destination ID pair to the corresponding mappings table in your configuration.
3. Only if you have confirmed creation did not occur, add `--not-created OPERATION` to the restore command. Preview again and repeat the option when applying. If uncertain, leave the restore blocked.

## Verification and limits

JSON and HTML show matching resources, missing or extra resources, unsupported properties, failed operations and permission discrepancies. Parity is the percentage of passing checks, including individual fields, raw overwrites, synchronization, order and effective access. The success flag requires zero discrepancies, unsupported findings and failures, regardless of percentage rounding. Reports are replaced on each verification for a target.

Effective access checks cover everyone, individual roles, observed role sets, configured profiles, conflicting role overwrite pairs and specific member exceptions with equivalent source roles. These are structural simulations. Actual assignments, ownership bypass, timeouts and live voice state are outside that comparison. Users must join separately. No member roles are assigned. Server-controlled features and exclusions are listed separately. See the [capability matrix](docs/capabilities.md), [restore design](docs/architecture.md) and [glossary](GLOSSARY.md).

Exit code 0 means the command completed without reported gaps. A successful dry run describes feasibility only. Code 1 means an incomplete comparison, reported gap or blocked plan. Code 2 indicates invalid arguments, missing confirmation or another command error.

## Development

```sh
pixi run test
pixi run lint
pixi run format --check
```

The suite uses synthetic inventories and mocked transport. The large fixture covers 1,071 channel-level overwrites, interruption and resumption, a no-op second restore and detection of a removed deny. GitHub Actions runs offline checks on Ubuntu and macOS. Live tests in private servers reached full parity for the basic, permissions, large and Community fixtures. The cumulative restore passed 6,619 checks across 142 resources. Discord can reject fields based on guild eligibility, changing quotas or API behavior that fixtures cannot reproduce.

For opt-in tests against private Discord servers, see [Live Discord experiments](docs/experiments.md).
