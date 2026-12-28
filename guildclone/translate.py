"""Project read objects onto documented write fields and translate references."""

import re

from .models import Problem, Row, Snapshot

GUILD = "name description verification_level default_message_notifications explicit_content_filter afk_channel_id afk_timeout system_channel_id system_channel_flags rules_channel_id public_updates_channel_id preferred_locale premium_progress_bar_enabled safety_alerts_channel_id icon splash discovery_splash banner"
FIELDS = {
    "roles": "name permissions colors color hoist mentionable icon unicode_emoji",
    "channels": "name type topic nsfw bitrate user_limit rate_limit_per_user position permission_overwrites parent_id rtc_region video_quality_mode default_auto_archive_duration default_thread_rate_limit_per_user available_tags default_reaction_emoji default_sort_order default_forum_layout flags",
    "emojis": "name roles",
    "stickers": "name tags description",
    "sounds": "name volume emoji_id emoji_name",
    "rules": "name event_type trigger_type trigger_metadata actions enabled exempt_roles exempt_channels",
    "guild": GUILD,
    "widget": "enabled channel_id",
    "welcome-screen": "enabled description welcome_channels",
    "onboarding": "enabled mode default_channel_ids prompts",
}
FEATURES = {"COMMUNITY", "DISCOVERABLE", "INVITES_DISABLED", "RAID_ALERTS_DISABLED"}
ASSETS = {"guild": ("icon", "splash", "discovery_splash", "banner"), "roles": ("icon",)}
MENTION = re.compile(
    r"(<(?:@&|#|a?:[^:<>\s]+:)|discord(?:app)?\.com/channels/)([0-9]+)(?:/([0-9]+))?"
)
SINGLE = {
    "parent_id",
    "channel_id",
    "afk_channel_id",
    "system_channel_id",
    "rules_channel_id",
    "public_updates_channel_id",
    "safety_alerts_channel_id",
    "emoji_id",
    "role_id",
}
MULTI = {
    "roles",
    "role_ids",
    "channel_ids",
    "default_channel_ids",
    "exempt_roles",
    "exempt_channels",
}


class Unresolved(Problem):
    pass


def project(
    kind: str, obj: Row, snap: Snapshot, ids: dict[str, str] | None = None
) -> Row:
    def ref(key: str) -> str:
        if ids is None:
            return key
        if key not in ids:
            raise Unresolved(f"Unmapped reference {key}")
        return ids[key]

    def mention(match: re.Match) -> str:
        prefix, key, channel = match.groups()
        if ids is None or key not in ids:
            return match[0]
        return prefix + ref(key) + ("/" + ref(channel) if channel else "")

    def convert(value, field=""):
        if value is None:
            return None
        if field in SINGLE:
            return ref(str(value))
        if field in MULTI:
            return sorted(ref(str(x)) for x in value)
        if field == "permission_overwrites":
            return sorted(
                [
                    {**o, "id": ref(o["id"]) if o["type"] == 0 else o["id"]}
                    for o in value
                ],
                key=lambda o: (o["type"], o["id"]),
            )
        if isinstance(value, list):
            return [convert(v) for v in value]
        if isinstance(value, dict):
            return {
                k: convert(v, k)
                for k, v in value.items()
                if k not in ("id", "guild_id", "creator_id")
            }
        if field in ("topic", "description", "custom_message"):
            return MENTION.sub(mention, value)
        return value

    body = {k: obj[k] for k in FIELDS[kind].split() if k in obj}
    if kind == "guild":
        body["features"] = sorted(set(obj["features"]) & FEATURES)
    if kind == "roles":
        if obj["id"] == snap.id:
            return {"permissions": obj["permissions"]}
        if "colors" in body:
            body.pop("color", None)
    if kind == "onboarding":
        prompts = []
        for p in body.get("prompts", []):
            opts = []
            for option in p["options"]:
                op = option.copy()
                emoji = op.pop("emoji", None)
                if emoji:
                    op.update(
                        emoji_id=emoji.get("id"),
                        emoji_name=emoji.get("name"),
                        emoji_animated=emoji.get("animated", False),
                    )
                opts.append(op)
            prompts.append({**p, "options": opts})
        body["prompts"] = prompts
    if kind == "channels" and "flags" in body:
        body["flags"] &= (1 << 4) | (1 << 15)
    for field in ASSETS.get(kind, ()):
        if body.get(field):
            body[field] = snap.assets[obj["id"] + "/" + field].sha256
    return convert(body)


def attach_ids(kind: str, body: Row, old: Row, ids: dict[str, str]) -> None:
    # Keep existing nested identities on edits. New forum tags omit id.
    for field in ("available_tags", "prompts", "options"):
        for source, dest in zip(old.get(field, []), body.get(field, []), strict=True):
            if source.get("id") in ids:
                dest["id"] = ids[source["id"]]
            elif field == "prompts":
                dest["id"] = source["id"]
            attach_ids(kind, dest, source, ids)


def nested(old: Row, new: Row, saved: dict[str, str]) -> dict[str, str]:
    """Honor saved children within their parent, even across renames and moves."""
    result = {}
    for field, label in (
        ("available_tags", "name"),
        ("prompts", "title"),
        ("options", "title"),
    ):
        sources = old.get(field, [])
        targets = {r["id"]: r for r in new.get(field, []) if "id" in r}
        reserved = set(saved.values())
        for a in sources:
            if "id" not in a:
                continue
            key = a["id"]
            dest = saved.get(key)
            if dest is None and label in a:
                # Discord generates IDs. Only pair unique, unclaimed siblings.
                matches = [
                    k
                    for k, r in targets.items()
                    if k not in reserved and r.get(label) == a[label]
                ]
                if matches and (
                    len(matches) > 1
                    or sum(
                        r.get(label) == a[label] and r.get("id") not in saved
                        for r in sources
                    )
                    > 1
                ):
                    raise Problem(f"Ambiguous {field} mapping")
                if matches:
                    dest = matches[0]
            if dest in targets:
                result[key] = dest
                result.update(nested(a, targets[dest], saved))
    return result


def identities(
    src: Snapshot, dst: Snapshot, saved: dict[str, str], explicit: dict[str, str]
) -> dict[str, str]:
    bindings = saved | explicit
    out = {src.id: dst.id}
    for kind, rows in src.items.items():
        target = dst.index(kind)
        for row in rows:
            key = row["id"]
            if key == src.id:
                continue
            val = explicit.get(key, saved.get(key))
            if (
                kind == "rules"
                and val is None
                and key in target
                and row.get("creator_id")
                and row["creator_id"] == target[key].get("creator_id")
                and row["trigger_type"] == target[key]["trigger_type"]
            ):
                # Discord may provision the same built-in rule in both guilds.
                val = key
            if kind == "roles" and row["managed"]:
                # Saved IDs cannot establish integration identity.
                val = None
                tags = row.get("tags", {})
                for r in target.values():
                    if not r["managed"]:
                        continue
                    t = r.get("tags", {})
                    if (tags.get("bot_id") and tags["bot_id"] == t.get("bot_id")) or (
                        "premium_subscriber" in tags and "premium_subscriber" in t
                    ):
                        if val is not None:
                            raise Problem("Ambiguous managed role identity")
                        val = r["id"]
            if val not in target:
                if key in explicit:
                    raise Problem(f"Invalid explicit mapping for {key}")
                continue
            if kind == "roles" and target[val]["managed"] != row["managed"]:
                raise Problem("Managed role type mismatch")
            if kind == "channels" and target[val]["type"] != row["type"]:
                raise Problem("Channel type mismatch")
            out[key] = val
            if kind == "channels":
                out.update(nested(row, target[val], bindings))
    for k in src.settings:
        out.update(nested(src.settings[k], dst.settings.get(k, {}), bindings))
    if (
        explicit.keys() - out.keys()
        or any(out[k] != v for k, v in explicit.items())
        or len(set(out.values())) != len(out)
    ):
        raise Problem("Unknown, conflicting or duplicate resource mapping")
    return out


# Server-maintained data can be retained for diagnosis without treating e.g.
# creation timestamps, owners and boost counts as writable configuration.
OBSERVED = {
    "guild": "icon_hash owner owner_id permissions region application_id widget_enabled widget_channel_id mfa_level max_presences max_members vanity_url_code premium_tier premium_subscription_count max_video_channel_users max_stage_video_channel_users approximate_member_count approximate_presence_count welcome_screen nsfw_level nsfw incidents_data joined_at large unavailable member_count lazy _bot_position _bot_id",
    "roles": "position managed tags flags",
    "channels": "last_message_id last_pin_timestamp permissions total_message_sent message_count member_count",
    "emojis": "user animated available require_colons managed",
    "stickers": "type format_type available user sort_value pack_id asset",
    "sounds": "user user_id available",
    "rules": "creator_id",
}


# Live inventories include additional properties without a supported write
# mapping. Compare them explicitly, never send them in a mutation.
FORUM_DEFAULTS = {"default_tag_setting": "match_some", "template": ""}

COMPARE_ONLY = {
    "roles": ("description",),
    "channels": (
        *FORUM_DEFAULTS,
        "icon_emoji",
        "theme_color",
        "application_id",
        "voice_background_display",
        "voice_hangout",
    ),
    "guild": (
        "verification_role_id",
        "official_message_color",
        "latest_onboarding_question_id",
        "home_header",
        "hub_type",
        "inventory_settings",
        "linked_game_organization",
        "theme",
        "embed_enabled",
        "embed_channel_id",
        "owner_configured_content_level",
        "premium_progress_bar_enabled_user_updated_at",
    ),
    "onboarding": (
        "below_requirements",
        "onboarding_prompts_seen",
        "onboarding_responses_seen",
        "responses",
    ),
}


def unhandled(snap: Snapshot) -> list[str]:
    result = []
    groups = {
        **snap.items,
        "guild": [snap.guild],
        **{k: [v] for k, v in snap.settings.items()},
    }
    for kind, group in groups.items():
        known = set(FIELDS[kind].split() + OBSERVED.get(kind, "").split()) | {
            "id",
            "guild_id",
            "features",
        }
        known.update(COMPARE_ONLY.get(kind, ()))
        for obj in group:
            for key in sorted(obj.keys() - known):
                result.append(
                    f"{kind} {obj.get('id', kind)} unsupported property {key}"
                )
    return result
