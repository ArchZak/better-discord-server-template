"""A deterministic plan shared by preview and execution."""

from dataclasses import asdict, dataclass, field

from .models import Problem, Row, Snapshot
from .state import State
from .translate import (
    ASSETS,
    COMPARE_ONLY,
    FORUM_DEFAULTS,
    MENTION,
    Unresolved,
    project,
)


@dataclass
class Operation:
    kind: str
    action: str
    key: str
    fields: list[str] = field(default_factory=list)


@dataclass
class Plan:
    operations: list[Operation] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    deferred: list[Row] = field(default_factory=list)
    destructive: bool = False
    recovery: list[tuple[str, str | None]] = field(default_factory=list)

    def preview(self, src: Snapshot, dst: Snapshot) -> Row:
        return dict(
            source=src.id,
            target=dst.id,
            snapshot=src.captured,
            operations=[asdict(op) for op in self.operations],
            issues=self.issues,
            blockers=self.blockers,
            recovery=self.recovery,
        )


def preflight(
    src: Snapshot,
    dst: Snapshot,
    ids: dict[str, str],
    state: State,
    *,
    allow_missing: bool = False,
    clean: bool = False,
    explicit: dict[str, str] | None = None,
    not_created: tuple[str, ...] = (),
) -> Plan:
    state.guard(src.id, dst.id)
    plan = build(src, dst, ids, allow_missing, clean)
    plan.issues.extend(src.issues + dst.issues)
    for op, source, kind, key in state.uncertain(dst.id):
        if source == src.id and explicit and key in explicit and op not in not_created:
            plan.recovery.append((op, explicit[key]))
        elif source == src.id and op in not_created and key not in ids:
            plan.recovery.append((op, None))
        else:
            plan.blockers.append(
                f"Uncertain {kind} create {op} for source {source} resource {key}. Map it explicitly or confirm --not-created {op} after inspection."
            )
    if plan.recovery:
        plan.destructive = True
    if set(not_created) - {o for o, v in plan.recovery if v is None}:
        plan.blockers.append("Unknown or contradictory --not-created token")
    return plan


def rows(s: Snapshot, kind: str) -> dict[str, Row]:
    if kind == "guild":
        return {kind: s.guild}
    if kind in s.settings:
        return {kind: s.settings[kind]}
    return s.index(kind) if kind in s.items else {}


def ordered(s: Snapshot, kind: str) -> list[Row]:
    return sorted(
        s.items[kind],
        key=lambda r: (
            r["position"],
            -int(r["id"]) if kind == "roles" else int(r["id"]),
        ),
    )


def role_ranks(snap: Snapshot) -> dict[str, int]:
    """Discord breaks position ties by placing older roles higher."""
    return {r["id"]: rank for rank, r in enumerate(ordered(snap, "roles"))}


def limits(dst: Snapshot) -> dict[str, int]:
    tier = dst.guild["premium_tier"]
    return {
        "channels": 500,
        "roles": 250,
        "stickers": max(
            60 if "MORE_STICKERS" in dst.guild["features"] else 0, [5, 15, 30, 60][tier]
        ),
        "sounds": [8, 24, 36, 48][tier],
        "emojis": max(
            200 if "MORE_EMOJI" in dst.guild["features"] else 0,
            [50, 100, 150, 250][tier],
        ),
    }


def build(
    src: Snapshot,
    dst: Snapshot,
    ids: dict[str, str],
    allow_missing: bool = False,
    clean: bool = False,
) -> Plan:
    if src.id == dst.id:
        raise Problem("Source equals destination")
    p = Plan()
    for kind, fields in COMPARE_ONLY.items():
        target = rows(dst, kind)
        for key, obj in rows(src, kind).items():
            current = target.get(ids.get(key, "") if kind in src.items else key, {})
            if not current and kind == "channels" and obj["type"] in (15, 16):
                current = {k: v for k, v in FORUM_DEFAULTS.items() if k in obj}
            for field_name in fields:
                if obj.get(field_name) != current.get(field_name):
                    p.issues.append(
                        f"{kind} {key} cannot restore differing property {field_name}"
                    )
    known = set(ids.values())
    source_rank, target_rank = role_ranks(src), role_ranks(dst)
    top = max(
        (
            target_rank[r["id"]]
            for r in dst.items["roles"]
            if r["position"] == dst.guild["_bot_position"]
            and r.get("tags", {}).get("bot_id") == dst.guild["_bot_id"]
        ),
        default=dst.guild["_bot_position"],
    )
    extras = {
        k: [r for r in dst.items[k] if r["id"] not in known and not r.get("managed")]
        for k in ("channels", "roles")
    }
    if clean:
        for kind, extra in extras.items():
            for r in sorted(extra, key=lambda r: r.get("type") == 4):
                if kind == "roles" and target_rank[r["id"]] >= top:
                    p.blockers.append(f"Cannot clean role {r['id']} above bot")
                if kind == "channels" and any(
                    c.get("parent_id") == r["id"] and c["id"] in known
                    for c in dst.items["channels"]
                ):
                    p.blockers.append(
                        f"Extra category {r['id']} contains a mapped channel"
                    )
                p.operations.append(Operation(kind, "delete", r["id"]))
                p.destructive = True
    future = dict(ids)
    for group in src.items.values():
        for r in group:
            if not r.get("managed"):
                future.setdefault(r["id"], r["id"])
    features = set(dst.guild["features"])
    community = "COMMUNITY" in src.guild["features"]
    capacities = limits(dst)
    skipped = set()
    omit: dict[str, set[str]] = {}

    def skip(row: Row, reason: str, access: bool = False) -> None:
        key = row["id"]
        skipped.add(key)
        future.pop(key, None)
        if access and (not allow_missing or key in ids):
            p.blockers.append(key + " " + reason)
        else:
            p.issues.append(key + " " + reason)

    def ignore(key: str, field: str, reason: str) -> None:
        omit.setdefault(key, set()).add(field)
        p.issues.append(f"{key} {field} {reason}")

    role_keys = set(src.index("roles"))
    managed_top = top - (len(extras["roles"]) if clean else 0)
    managed_top += sum(
        not r["managed"] and r["id"] not in ids for r in src.items["roles"]
    )
    for r in src.items["roles"]:
        key = r["id"]
        if r["managed"]:
            if key not in ids:
                skip(r, "managed role unavailable", True)
            elif dst.index("roles")[ids[key]]["permissions"] != r["permissions"]:
                p.blockers.append(f"Managed permissions differ {key}")
        elif key in ids and target_rank[ids[key]] >= top:
            p.blockers.append(f"Role {key} beyond bot hierarchy")
        if not r["managed"] and key != src.id and source_rank[key] >= managed_top:
            if allow_missing and any(
                m["managed"] and m["id"] not in ids for m in src.items["roles"]
            ):
                p.issues.append(
                    f"Role {key} needs compacted positions until managed roles exist"
                )
            else:
                p.blockers.append(
                    f"Requested role {key} must be below the destination bot"
                )
        if (r.get("icon") or r.get("unicode_emoji")) and "ROLE_ICONS" not in features:
            ignore(key, "icon", "requires ROLE_ICONS")
            omit[key].add("unicode_emoji")
        if (
            r.get("colors", {}).get("secondary_color")
            and "ENHANCED_ROLE_COLORS" not in features
        ):
            ignore(key, "colors", "enhanced colors unavailable")
    for name, feat in {
        "banner": "BANNER",
        "splash": "INVITE_SPLASH",
        "discovery_splash": "DISCOVERABLE",
    }.items():
        if src.guild.get(name) and feat not in features:
            ignore("guild", name, "requires " + feat)
    for name in ("icon", "banner"):
        if (src.guild.get(name) or "").startswith(
            "a_"
        ) and "ANIMATED_" + name.upper() not in features:
            ignore("guild", name, "animation unavailable")
    for kind, cap in capacities.items():
        for anim in [True, False] if kind == "emojis" else [False]:

            def matches(r: Row) -> bool:
                return kind != "emojis" or bool(r.get("animated")) == anim

            used = sum(matches(r) for r in dst.items[kind]) - (
                len(extras.get(kind, [])) if clean else 0
            )
            for row in src.items[kind]:
                if not matches(row) or row["id"] in ids or row["id"] in skipped:
                    continue
                if row.get("managed"):
                    skip(row, "managed expression unavailable")
                elif (
                    kind in ("emojis", "sounds", "stickers")
                    and src.assets[row["id"]].size
                    > (256 if kind == "emojis" else 512) * 1024
                ):
                    skip(row, "asset exceeds upload limit")
                elif (
                    kind == "stickers"
                    and row.get("format_type") == 3
                    and not features & {"VERIFIED", "PARTNERED"}
                ):
                    skip(row, "Lottie unavailable")
                elif used >= cap:
                    if kind in ("roles", "channels"):
                        p.blockers.append(f"{kind} capacity {cap} exceeded")
                    else:
                        skip(row, f"{kind} capacity {cap} exceeded")
                else:
                    used += 1
    for c in sorted(src.items["channels"], key=lambda c: c["type"] != 4):
        key = c["id"]
        if c["type"] not in (0, 2, 4, 5, 13, 15, 16):
            skip(c, "unsupported channel type", True)
        if any(
            o["type"] == 0 and o["id"] not in role_keys
            for o in c["permission_overwrites"]
        ):
            p.blockers.append(f"{key} overwrite references a non-role")
        missing = [
            o["id"]
            for o in c["permission_overwrites"]
            if o["id"] not in (future if o["type"] == 0 else dst.members)
        ]
        if missing or c.get("parent_id") in skipped:
            skip(c, "missing principals or parent " + ",".join(missing), True)
            p.deferred.append(c)
        if len(c["permission_overwrites"]) > 100:
            p.blockers.append(f"{key} exceeds per-channel overwrite capacity")
        if (
            c["type"] == 4
            and sum(x.get("parent_id") == key for x in src.items["channels"]) > 50
        ):
            p.blockers.append(f"{key} category capacity exceeded")
        bitrate = (
            64000
            if c["type"] == 13
            else max(
                [96000, 128000, 256000, 384000][dst.guild["premium_tier"]],
                384000 if "VIP_REGIONS" in features else 0,
            )
        )
        if c.get("bitrate", 0) > bitrate:
            ignore(key, "bitrate", "boost required")
    for category in (
        r for r in src.items["channels"] if r["type"] == 4 and r["id"] in ids
    ):
        existing = (
            sum(c.get("parent_id") == ids[category["id"]] for c in extras["channels"])
            if not clean
            else 0
        )
        if (
            existing
            + sum(c.get("parent_id") == category["id"] for c in src.items["channels"])
            > 50
        ):
            p.blockers.append(
                f"Destination category {category['id']} would exceed 50 children"
            )
    onboarding = src.settings.get("onboarding", {})
    if onboarding.get("enabled") and onboarding.get("mode", 0) == 0:
        from .permissions import effective

        defaults = onboarding.get("default_channel_ids", [])
        channels = src.index("channels")
        everyone = {src.id: int(src.index("roles")[src.id]["permissions"])}
        writable = sum(
            key in channels
            and effective(src.id, everyone, (), channels[key]) & 3072 == 3072
            for key in defaults
        )
        if len(defaults) < 7 or writable < 5:
            p.blockers.append(
                "Onboarding needs seven defaults and five writable by everyone"
            )
    counts = {}
    for rule in dst.items["rules"]:
        t = rule["trigger_type"]
        counts[t] = counts.get(t, 0) + 1
    for rule in src.items["rules"]:
        t = rule["trigger_type"]
        if rule["id"] not in ids:
            counts[t] = counts.get(t, 0) + 1
        if (
            counts[t] > (6 if t == 1 else 1)
            or len(rule.get("exempt_roles", [])) > 20
            or len(rule.get("exempt_channels", [])) > 50
        ):
            p.blockers.append(f"AutoMod limit for trigger {t}")

    def schedule(
        kind: str,
        key: str,
        only: set[str] | None = None,
        exclude: set[str] | None = None,
    ) -> None:
        row = rows(src, kind)[key]
        if key in skipped or row.get("managed"):
            return
        current = rows(dst, kind).get(ids.get(key, key))
        try:
            desired = project(kind, row, src, future)
        except Unresolved as exc:
            p.issues.append(f"{kind} {key} {exc}")
            if kind == "channels":
                p.blockers.append(f"Unresolved channel dependency {key}")
            if kind in src.items:
                future.pop(key, None)
            return
        actual = project(kind, current, dst) if current else {}
        changed = [
            f
            for f, v in desired.items()
            if (only is None or f in only)
            and f not in (exclude or set())
            and f not in omit.get(key, set())
            and (f not in actual or actual[f] != v)
        ]
        if kind == "onboarding" and changed:
            changed = list(desired)
        if (
            kind == "channels"
            and current
            and "parent_id" in changed
            and "permission_overwrites" not in changed
        ):
            changed.append("permission_overwrites")
        if kind == "rules" and current and "trigger_type" in changed:
            p.issues.append(f"{key} trigger immutable")
            return
        if (
            current
            and kind in ("stickers", "emojis", "sounds")
            and src.assets[key].sha256 != dst.assets[current["id"]].sha256
        ):
            p.issues.append(f"{key} immutable media differs")
        if kind == "channels" and current and "position" in changed:
            changed.remove("position")
        if (
            current
            and changed
            and (
                kind in ("roles", "channels", "guild", "onboarding", "rules")
                or any(f in ASSETS.get(kind, ()) for f in changed)
            )
        ):
            p.destructive = True
        if kind in src.items and not current:
            p.operations.append(Operation(kind, "create", key, changed))
        elif changed:
            p.operations.append(Operation(kind, "edit", key, changed))

    def order(kind: str) -> None:
        if any(
            r["id"] not in skipped
            and (
                r["id"] not in ids
                or (
                    target_rank[ids[r["id"]]] != source_rank[r["id"]]
                    if kind == "roles"
                    else dst.index(kind)[ids[r["id"]]]["position"] != r["position"]
                )
            )
            and not r.get("managed")
            for r in src.items[kind]
        ):
            p.operations.append(Operation(kind, "order", kind))

    for role in ordered(src, "roles"):
        schedule("roles", role["id"])
    # New roles can all arrive at position 1. Expand those ties before
    # sending ranks above the bot's original numeric position.
    order("roles")
    if (
        p.operations
        and p.operations[-1].action == "order"
        and (
            top > dst.guild["_bot_position"]
            or any(op.kind == "roles" and op.action == "create" for op in p.operations)
        )
    ):
        p.operations.insert(-1, Operation("roles", "order", "expand-ties"))
    for kind in ("emojis", "stickers", "sounds"):
        for r in src.items[kind]:
            schedule(kind, r["id"])
    late = []
    for types in ((4,), (0, 2), (5, 13, 15, 16)):
        if types[0] == 5 and community and "COMMUNITY" not in features:
            schedule(
                "guild",
                "guild",
                {
                    "features",
                    "rules_channel_id",
                    "public_updates_channel_id",
                    "verification_level",
                    "explicit_content_filter",
                    "default_message_notifications",
                },
            )
        for c in ordered(src, "channels"):
            if c["type"] not in types:
                continue
            topic = bool(MENTION.search(c.get("topic") or ""))
            schedule("channels", c["id"], exclude={"topic"} if topic else None)
            if topic and c["id"] not in skipped:
                late.append(c)
    order("channels")
    for c in late:
        if c["id"] not in ids or project("channels", c, src, future)[
            "topic"
        ] != dst.index("channels")[ids[c["id"]]].get("topic"):
            p.operations.append(Operation("channels", "edit", c["id"], ["topic"]))
    schedule(
        "guild",
        "guild",
        exclude={
            "features",
            "rules_channel_id",
            "public_updates_channel_id",
            "verification_level",
            "explicit_content_filter",
            "default_message_notifications",
        }
        if community and "COMMUNITY" not in features
        else None,
    )
    for rule in src.items["rules"]:
        schedule("rules", rule["id"])
    for kind in src.settings:
        if src.settings[kind]:
            schedule(kind, kind)
    if any(
        op.action in ("delete", "edit", "order")
        and (
            op.action != "order"
            or any(
                r["id"] in ids and r["id"] != src.id and not r.get("managed")
                for r in src.items[op.kind]
            )
        )
        for op in p.operations
    ):
        p.destructive = True
    return p
