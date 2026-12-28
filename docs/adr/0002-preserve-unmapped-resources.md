# Preserve unmapped destination resources

Names can repeat and a mistaken role match can grant access to the wrong people. Preserve destination extras, report them as drift and require an explicit mapping before reusing an existing resource. Discord's intrinsic everyone role always corresponds to the destination everyone role.

## Consequences

Block all writes for known permission gaps and stop on any gap discovered during restore. For example, omitting a missing member's deny or substituting an ordinary role for an unavailable managed role would change the access rules.
