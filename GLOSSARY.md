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
