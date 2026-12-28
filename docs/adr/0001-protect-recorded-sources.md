# Protect every recorded source across restores

A workspace may hold backups of several production guilds. Every recorded source remains ineligible as a destination, even when restoring a different snapshot. The short restore command selects the latest complete snapshot only for a single source, while an explicit path resolves ambiguity without lifting protection.

## Consequences

Check the selected snapshot's source independently of workspace history. Restrict source access to reviewed read operations because even a public widget request can generate an invite. Validate destination ownership of channel IDs before writes because channel routes omit the guild ID.
