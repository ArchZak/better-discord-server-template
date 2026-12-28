# Better Discord Server Template

## Credit

OpenAI Codex contributed to the implementation, tests, documentation, and live Discord experiments for this project. Maintainers review changes and decide when to publish.

## Working in this repository

- Use the [GuildClone CLI skill](.agents/skills/guildclone-cli/SKILL.md) for command selection, restore previews, verification, recovery, and lab experiments.
- Read [the README](README.md), [restore design](docs/architecture.md), and relevant [decision records](docs/adr/) before changing restoration behavior. Check [the capability matrix](docs/capabilities.md) for Discord-specific constraints.
- Inspect the branch, upstream, and working tree first. Keep work on its intended branch and preserve unrelated edits. For a new feature branch, fetch the intended base and branch from its updated tip.
- Make small local commits at coherent checkpoints. Run relevant checks, inspect the staged diff, and use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/). Use `feat` for features and `fix` for fixes. Mark breaking changes with `!` or a breaking-change footer.
- Keep changes local until the maintainer requests a push, tag, or release.

## Local checks

Run from the repository root. The default tests use synthetic inventories and simulated HTTP responses.

```sh
pixi install --locked
pixi run lint
pixi run format --check
pixi run test
```

Add regression tests for changed behavior. Update the relevant docs when a command, safety check, or supported Discord property changes. Keep GitHub Actions offline with respect to Discord. Never give CI a Discord token.

## Discord safety

- Treat recorded sources as read-only in the cloning CLI. Preserve destination ownership checks, the workspace lock, and the SQLite journal. Never retry an uncertain creation until reconciled.
- Preserve unmapped resources by default. Never use `--clean` as a recovery shortcut or restore into production. Review the dry run before applying.
- Preserve the complete overwrite set. Block or defer resources with unresolved principals. Verify raw permissions, effective access, role hierarchy, and a no-op repeat plan.
- Keep tokens, guild IDs, snapshots, reports, and databases out of commits and logs shared outside the lab. Never print credentials or source an untrusted dotenv file.
- Run live experiments only when requested, with the dedicated bot and private guilds in the local allowlist. Only the lab seeder may change the lab source. Follow [the experiment guide](docs/experiments.md) and record which scenarios actually ran, including failures and limitations.
