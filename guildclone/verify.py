"""Independent comparison of two inventories using a source-to-target mapping."""

from itertools import combinations
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .models import Row, Snapshot, atomic, save_json
from .permissions import effective, raw, synced
from .plan import ordered, role_ranks, rows
from .translate import COMPARE_ONLY, Unresolved, project

EXCLUDED = [
    "messages and thread conversations",
    "member assignments",
    "invites",
    "events",
    "integration installation",
    "server-assigned identifiers, ownership, boost state and MFA",
]


def channel_order(
    snap: Snapshot, mapping: dict[str, str]
) -> dict[tuple[str | None, int], list[str]]:
    """Discord orders siblings separately by category and text/voice group."""
    groups = {}
    for channel in ordered(snap, "channels"):
        key = channel["id"]
        if key not in mapping:
            continue
        parent = mapping.get(channel.get("parent_id"))
        kind = channel["type"]
        bucket = 4 if kind == 4 else 2 if kind in (2, 13) else 0
        groups.setdefault((parent, bucket), []).append(mapping[key])
    return groups


def compare(
    src: Snapshot,
    dst: Snapshot,
    ids: dict[str, str],
    issues: list[str] | None = None,
    failures: list[str] | None = None,
) -> Row:
    differences = []
    total = 0
    matched = 0
    restored = 0

    def check(
        kind: str,
        key: str,
        field: str,
        ok: bool,
        reason: str = "different value",
        permission: bool = False,
    ) -> None:
        nonlocal total, matched
        total += 1
        if ok:
            matched += 1
        else:
            differences.append(
                dict(
                    kind=kind,
                    source=key,
                    target=ids.get(key),
                    field=field,
                    cause=reason,
                    permission=permission,
                )
            )

    source_rank, target_rank = role_ranks(src), role_ranks(dst)
    left = src.index("channels")
    right = dst.index("channels")
    sr = {r["id"]: int(r["permissions"]) for r in src.items["roles"]}
    dr = {r["id"]: int(r["permissions"]) for r in dst.items["roles"]}
    profiles = {
        (),
        *((k,) for k in sr if k != src.id),
        *(tuple(p) for p in src.profiles),
    }
    known = set(ids.values())
    for kind in [
        *src.items,
        "guild",
        *sorted(src.settings.keys() | dst.settings.keys()),
    ]:
        target = rows(dst, kind)
        for key, obj in rows(src, kind).items():
            before = len(differences)
            current = target.get(ids.get(key, key))
            check(
                kind,
                key,
                "presence",
                current is not None,
                "missing resource or mapping",
                kind in ("channels", "roles"),
            )
            if kind == "channels":
                actual = raw(current) if current else set()
                projected = set()
                for t, who, allow, deny in sorted(raw(obj)):
                    principal = who if t else ids.get(who)
                    entry = (t, principal, allow, deny)
                    projected.add(entry)
                    valid = entry in actual and (not t or who in dst.members)
                    other = next((r for r in actual if r[:2] == entry[:2]), None)
                    reason = f"expected allow={allow} deny={deny}, got {other[2:] if other else 'no overwrite'}"
                    if t and who not in dst.members:
                        reason = "member absent"
                    if not principal:
                        reason = "role unmapped"
                    check(kind, key, f"overwrite:{t}:{who}", valid, reason, True)
                for t, who, a, d in sorted(actual - projected):
                    if not any(v[:2] == (t, who) for v in projected):
                        check(
                            kind,
                            key,
                            f"extra overwrite:{t}:{who}",
                            False,
                            f"allow={a} deny={d}",
                            True,
                        )
            if current is None:
                continue
            try:
                expected = project(kind, obj, src, ids)
            except Unresolved as exc:
                check(kind, key, "dependency", False, str(exc), True)
                expected = {}
            for field in COMPARE_ONLY.get(kind, ()):
                if field in obj or field in current:
                    check(
                        kind,
                        key,
                        field,
                        obj.get(field) == current.get(field),
                        "compare-only property differs",
                    )
            observed = project(kind, current, dst)
            for field, value in expected.items():
                if field == "permission_overwrites":
                    continue
                check(
                    kind,
                    key,
                    field,
                    field in observed and observed[field] == value,
                    reason=(
                        f"expected {value}, observed {observed.get(field)}"
                        if field
                        in (
                            "permissions",
                            "parent_id",
                            "position",
                            "type",
                            "bitrate",
                            "flags",
                            "features",
                        )
                        else "different or missing setting"
                    ),
                    permission=field
                    in (
                        "permissions",
                        "parent_id",
                        "roles",
                        "exempt_roles",
                        "exempt_channels",
                    ),
                )
            if kind == "guild":
                for prop in ("mfa_level", "nsfw_level"):
                    if prop in obj:
                        check(
                            kind,
                            key,
                            prop,
                            obj[prop] == current.get(prop),
                            "Discord or owner controlled",
                        )
            for prop in {
                "emojis": ("managed", "animated", "available"),
                "sounds": ("available",),
                "stickers": ("format_type", "available"),
                "roles": ("flags",),
            }.get(kind, ()):
                check(
                    kind,
                    key,
                    prop,
                    obj.get(prop) == current.get(prop),
                    "server-controlled property differs",
                )
            if kind == "roles":
                check(
                    kind,
                    key,
                    "position",
                    source_rank[key] == target_rank[current["id"]],
                    "hierarchy position differs",
                    True,
                )
                check(
                    kind,
                    key,
                    "managed",
                    obj["managed"] == current["managed"],
                    permission=True,
                )
            if kind in ("emojis", "stickers", "sounds"):
                check(
                    kind,
                    key,
                    "file",
                    src.assets[key].sha256 == dst.assets[current["id"]].sha256,
                    "CDN bytes differ",
                )
            if kind == "channels":
                check(
                    kind,
                    key,
                    "synchronization",
                    synced(obj, left) == synced(current, right),
                    "category synchronization differs",
                    True,
                )
                rules = [o for o in raw(obj) if not o[0] and o[1] != src.id]
                conflicts = {
                    (a[1], b[1])
                    for a, b in combinations(sorted(rules), 2)
                    if a[2] & b[3] or a[3] & b[2]
                }
                scenarios = [
                    (profile, None) for profile in sorted(profiles | conflicts)
                ]
                scenarios.extend(
                    (tuple(src.members.get(uid, [])), uid)
                    for t, uid, _, _ in sorted(raw(obj))
                    if t
                )
                for profile, member in scenarios:
                    complete = all(k in sr and ids.get(k) in dr for k in profile) and (
                        not member or member in dst.members
                    )
                    same = complete and effective(
                        src.id, sr, profile, obj, member
                    ) == effective(
                        dst.id, dr, tuple(ids[k] for k in profile), current, member
                    )
                    check(
                        kind,
                        key,
                        "effective:" + ",".join(profile) + "/" + (member or "-"),
                        same,
                        "access differs" if complete else "unavailable principal",
                        True,
                    )
            if len(differences) == before:
                restored += 1
        if kind in src.items:
            for extra in sorted(target.keys() - known):
                check(kind, extra, "extra", False, "unmapped destination resource")
        elif kind not in src.settings and kind != "guild":
            check(kind, kind, "extra", False, "additional destination setting")
    for kind in ("channels", "roles"):
        if kind == "channels":
            expected = channel_order(src, ids)
            observed = channel_order(dst, {k: k for k in known})
        else:
            expected = [ids[r["id"]] for r in ordered(src, kind) if r["id"] in ids]
            observed = [r["id"] for r in ordered(dst, kind) if r["id"] in known]
        check(
            kind,
            kind,
            "relative order",
            expected == observed,
            "position tie or hierarchy differs",
            kind == "roles",
        )
    unsupported = sorted(set(src.issues + dst.issues + (issues or [])))
    return dict(
        source=src.id,
        target=dst.id,
        exported=src.count(),
        restored=restored,
        checks=total,
        matched=matched,
        parity=round(100 * matched / total, 6),
        differences=differences,
        permission_discrepancies=sum(d["permission"] for d in differences),
        unsupported=unsupported,
        excluded=EXCLUDED,
        source_features=sorted(src.guild["features"]),
        target_features=sorted(dst.guild["features"]),
        failed=failures or [],
        success=not (differences or unsupported or failures),
    )


def report(base: Path, result: Row) -> None:
    path = base / "reports" / result["target"]
    save_json(path / "verification.json", result)
    import io

    console = Console(record=True, file=io.StringIO(), width=140)
    console.print("Discord structural verification", style="bold")
    for k, v in result.items():
        if k != "differences":
            console.print(f"{k}  {v}", markup=False)
    table = Table("Resource", "ID", "Field", "Cause", "Permission")
    for d in result["differences"]:
        table.add_row(
            d["kind"],
            d["source"],
            d["field"],
            d["cause"],
            "yes" if d["permission"] else "",
        )
    console.print(table)
    atomic(path / "verification.html", console.export_html().encode())
