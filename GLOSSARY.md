# Discord server cloning

A structural clone reproduces a server's configuration and access rules in another Discord server.

## Language

**Source guild**:
The Discord server whose configuration is being captured or compared. It is always read-only.
_Avoid_: Original target

**Destination guild**:
The distinct Discord server designated to receive a restored configuration.
_Avoid_: Copy

**Snapshot**:
A point-in-time record of a source guild's configuration and associated assets.
_Avoid_: Discord template

**Permission overwrite**:
An exception to guild permissions for a specific role or member on a channel or category. Each permission can be allowed, denied, or left unset.
_Avoid_: Override

**Synchronized channel**:
A channel whose complete set of permission overwrites matches its parent category's. A channel without a parent cannot be synchronized.
_Avoid_: Identical effective access

**Effective permissions**:
The permissions a member has after Discord applies guild roles, channel overwrites, and implicit restrictions.
_Avoid_: Role permissions

**Structural parity**:
Agreement between source and destination resources, settings, relationships, and access rules after accounting for equivalent identities.
_Avoid_: Successful creation

**Resource mapping**:
A correspondence between one source resource and its counterpart in a particular destination guild.
_Avoid_: Name match

**Destination extra**:
A destination resource with no source counterpart. Extras count as differences when measuring structural parity.
_Avoid_: Orphan

**Permission gap**:
An access rule or dependency that cannot be reproduced or verified, such as a member-specific deny for someone absent from the destination.
_Avoid_: Minor mismatch

**Restore run**:
One attempt to apply a particular snapshot to a particular destination, including any resumptions after interruption.
_Avoid_: Export

**Uncertain outcome**:
A requested destination change for which success or failure has yet to be established.
_Avoid_: Failed change
