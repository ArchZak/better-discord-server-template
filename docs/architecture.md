# Restore design

## Operating model

An operator creates a fresh destination server and installs the bot. [Discord removed guild creation for apps](https://docs.discord.com/developers/change-log#deprecating-guild-creation-by-apps). The tool accepts its ID and supports later runs against that same destination. It preserves unmapped resources, including starter channels, and reports extras. It assumes a fresh staging server without an existing community, so there is no separate indirect-impact approval flow. Destructive edits still require explicit confirmation.

Export durable settings, assets, roles, categories, channels including community types, AutoMod, welcome screen and onboarding. Exclude messages, posts, conversations, member assignments, invites and scheduled events. Member-specific overwrites remain in scope. See the [capability matrix](capabilities.md).

## Boundaries

- Argparse selects the command. Pydantic validates configuration, snapshots and reference types. Rich displays sanitized progress and report summaries.
- A read-only adapter inventories guilds through discord.py and reviewed REST reads. Require Administrator for complete exports and verification. No public widget fetches. Fetch assets from trusted Discord CDN paths without bot credentials.
- A separate destination writer accepts only planned operations. Check protected guilds and target resource ownership before dispatch. Dry runs and verification never obtain a writer.
- Snapshot storage publishes versioned JSON with relative asset paths and checksums after a complete export. SQLite holds local history and mappings. Never store tokens in either.
- One planner generates the dependency order, blockers and changes shared by dry runs and execution. The executor checkpoints operations and rechecks live state on resume.
- Verification rereads the destination against the snapshot after restore. Standalone verification compares live guilds. Both emit JSON and human-readable reports.

## Dependency order

1. Validate snapshot integrity, distinct identities, protected sources, Administrator access, hierarchy, limits, feature prerequisites, mapped resources, member presence and managed role equivalence. Block before writing on known permission gaps. Check the destination bot role is above all roles to manage.
2. Bind everyone, resolve managed roles, create ordinary roles and apply hierarchy. Resolve restricted emoji roles before uploading emoji. Restore stickers independently and soundboard sounds after emoji.
3. Create categories and ordinary channels with complete remapped overwrites in their initial requests. Prepare rules and updates channels and required safety settings before enabling Community. Then create dependent channel types with remapped tags and reactions.
4. Apply positions, parent relationships and explicit synchronization. Resolve forward channel references in topics after IDs exist. Read back every overwrite and stop on unexpected permission differences.
5. Apply remaining guild references and branding, widget settings, AutoMod, welcome and onboarding after their referenced resources exist.
6. Compare raw permission inputs, hierarchy, synchronization and effective access for equivalent role sets and member exceptions. Track missing, extra, mismatched, unsupported and failed items separately. A rounded percentage never determines success.

## Identity and verification

Resolve managed roles using bot identity or the booster tag before applying saved mappings. Compare hierarchy ranks after sorting tied positions by Discord role ID. Preserve the raw positions in the snapshot. Verify raw channel positions and relative order among siblings in the same text or voice group.

Resolve forum tags, onboarding prompts and options within the mapped parent. Keep durable IDs through renames and reordering. Pair previously unbound entries only when the sibling label is unambiguous. Discord can provision an AutoMod rule when Community is enabled. Check the live rules before creating another rule with the same single-rule trigger and stop on conflicting settings.

## Recovery

Serialize writers for each destination. Persist intent before each mutation. Retry rate-limited operations after Discord's delay and use bounded exponential backoff for safe transient retries. Recheck uncertain writes before replay. A crash between remote creation and local commit requires reconciliation before another create. Resume from observed state and durable mappings, never name equality.

## Approved options

Store state.sqlite3, snapshots/<source>/<timestamp>/ and reports/<target>/ under data/. Strict permission preflight is the default. With --allow-missing-principals, defer affected resources and their dependencies, persist pending overwrites and retry on later runs. Never create a channel with a reduced overwrite set. Report feature gaps as incomplete and retry after capacity changes. Optional --clean requires explicit confirmation before removing unmapped channels and ordinary roles. Compare observed role sets, conflicting combinations and individual roles alongside exact raw inputs.
