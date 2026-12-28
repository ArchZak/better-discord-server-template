# Journal destination changes in SQLite

Keep portable snapshots independent of workspace recovery state. SQLite tracks protected source IDs, restore runs, operation history and resource mappings scoped to each source and destination pair. A later snapshot can reuse mappings without inheriting an earlier plan.

## Consequences

Commit intent before dispatch. After a successful response, persist the destination ID and completed operation together, then verify by reading Discord. A local transaction cannot include a remote Discord operation. An interrupted create without a recorded response has an unknown outcome.
