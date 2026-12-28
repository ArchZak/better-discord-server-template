import base64
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from .api import Failure, Reader, Writer
from .models import Problem, Row, Snapshot, asset_bytes
from .permissions import raw
from .plan import Operation, Plan, ordered, rows
from .state import State
from .translate import ASSETS, FEATURES, attach_ids, nested, project


def payload(
    src: Snapshot, dst: Snapshot, ids: dict[str, str], op: Operation, root: Path
) -> tuple[Row, tuple[str, bytes, str] | None]:
    kind, key = op.kind, op.key
    if op.action == "delete":
        return {}, None
    if op.action == "order":
        mapped = [r for r in ordered(src, kind) if r["id"] in ids]
        if key == "expand-ties":
            existing = dst.index("roles")
            return {
                "_order": [
                    {
                        "id": ids[r["id"]],
                        "position": existing.get(ids[r["id"]], {}).get("position", 1),
                    }
                    for r in reversed(mapped)
                    if not r.get("managed") and r["id"] != src.id
                ]
            }, None
        return {
            "_order": [
                {
                    "id": ids[r["id"]],
                    "position": rank if kind == "roles" else r["position"],
                }
                for rank, r in enumerate(mapped)
                if r["id"] != src.id and not r.get("managed")
            ]
        }, None
    old = rows(src, kind)[key]
    selected = {k: old[k] for k in op.fields if k in old}
    if kind == "roles":
        selected["id"] = key
    if kind == "guild":
        selected.update(id=src.id, features=old["features"])
    body = {
        k: v for k, v in project(kind, selected, src, ids).items() if k in op.fields
    }
    if "features" in body:
        body["features"] = sorted(
            set(dst.guild["features"]) - FEATURES | set(body["features"])
        )
    if kind == "roles" and "colors" not in body and "colors" in op.fields:
        raise Problem("Invalid color payload")
    if (
        kind == "roles"
        and old.get("colors", {}).get("secondary_color")
        and "ENHANCED_ROLE_COLORS" not in dst.guild["features"]
        and op.action == "create"
    ):
        body["colors"] = {
            "primary_color": old["colors"]["primary_color"],
            "secondary_color": None,
            "tertiary_color": None,
        }
    if kind == "roles" and op.action == "create":
        for k in ("icon", "unicode_emoji"):
            if not body.get(k):
                body.pop(k, None)
    if kind == "channels":
        if old["type"] in (4, 13):
            body.pop("flags", None)
        if old["type"] in (4, 16):
            body.pop("nsfw", None)
        if old["type"] in (4, 5):
            body.pop("rate_limit_per_user", None)
        if old["type"] in (2, 4, 13):
            body.pop("topic", None)
        if op.action == "edit":
            body.pop("type", None)
        if old["type"] == 4:
            body.pop("parent_id", None)
    if kind == "rules" and op.action == "edit":
        body.pop("trigger_type", None)
    if kind == "roles" and body.get("icon"):
        body.pop("unicode_emoji", None)
    if kind == "roles" and body.get("unicode_emoji"):
        body.pop("icon", None)
    if kind == "sounds" and body.get("emoji_id"):
        body["emoji_name"] = None
    if (
        kind == "onboarding"
        and "prompts" in body
        or kind == "channels"
        and "available_tags" in body
    ):
        attach_ids(kind, body, old, ids)

    def uri(ref: str) -> str:
        asset = src.assets[ref]
        return (
            "data:"
            + asset.mime
            + ";base64,"
            + base64.b64encode(asset_bytes(root, asset)).decode()
        )

    for field in ASSETS.get(kind, ()):
        if body.get(field):
            body[field] = uri(old["id"] + "/" + field)
    if op.action == "create":
        if kind in ("sounds", "emojis"):
            body["sound" if kind == "sounds" else "image"] = uri(key)
        if kind == "stickers":
            asset = src.assets[key]
            return body, (
                "sticker." + asset.mime.split("/")[1],
                asset_bytes(root, asset),
                asset.mime,
            )
    return body, None


async def execute(
    plan: Plan,
    src: Snapshot,
    dst: Snapshot,
    ids: dict[str, str],
    state: State,
    writer: Writer,
    reader: Reader,
    root: Path,
    progress: Callable[[Operation], None],
) -> None:
    if plan.blockers:
        raise Problem("Preflight failed")
    state.guard(src.id, dst.id)
    if state.uncertain(dst.id):
        raise Problem("Reconcile uncertain creates before restoring")
    if (writer.src, writer.dst) != (src.id, dst.id):
        raise Problem("Writer binding mismatch")
    state.bind(src.id, dst.id, ids)
    state.pending(src.id, dst.id, plan.deferred)
    run = uuid4().hex
    community_enabled = False
    for op in plan.operations:
        kind, key = op.kind, op.key
        body, file = payload(src, dst, ids, op, root)
        if community_enabled and kind == "rules" and op.action == "create":
            # Community can provision AutoMod rules between preflight and this step.
            rules = await reader.get(dst.id, "auto-moderation/rules")
            for rule in rules:
                if rule["guild_id"] != dst.id:
                    raise Problem("Unexpected AutoMod rule owner")
                if (
                    rule["trigger_type"] != body["trigger_type"]
                    or rule["trigger_type"] == 1
                ):
                    continue
                if project("rules", rule, dst) != body or rule["id"] in ids.values():
                    raise Problem(
                        "Community added a conflicting AutoMod rule. Inspect a fresh plan."
                    )
                ids[key] = rule["id"]
                state.bind(src.id, dst.id, {key: rule["id"]})
                progress(op)
                break
            if key in ids:
                continue
        dest = (
            key
            if op.action == "delete"
            else ids.get(key)
            if op.action == "edit"
            else None
        )
        token = state.begin(src.id, dst.id, run, kind, key, op.action)
        try:
            result = await writer.send(kind, op.action, dest, body, token, file)
        except Exception as exc:
            rejected = isinstance(exc, Failure) and exc.status < 500
            if rejected:
                state.finish(token, status="rejected")
            reason = str(exc) if isinstance(exc, Problem) else type(exc).__name__
            context = f"{op.action} {kind} {key}, operation {token}"
            if op.action == "create" and not rejected:
                context += " (outcome uncertain)"
            raise Problem(f"{context} failed with {reason}") from None
        if op.action == "create":
            dest = result["sound_id" if kind == "sounds" else "id"]
            ids[key] = dest
        state.finish(token, dest)
        if (
            kind == "guild"
            and "COMMUNITY" in body.get("features", [])
            and "COMMUNITY" not in dst.guild["features"]
        ):
            community_enabled = True
        if kind in ("onboarding", "channels") and op.action in ("create", "edit"):
            child = nested(rows(src, kind)[key], result, ids)
            if child:
                ids.update(child)
                state.bind(src.id, dst.id, child)
        if kind == "channels" and "permission_overwrites" in body:
            if (
                result.get("id") != dest
                or "permission_overwrites" not in result
                or raw(body) != raw(result)
            ):
                raise Problem(f"Overwrite readback failed for {key}")
        if (
            kind == "roles"
            and "permissions" in body
            and body["permissions"] != result.get("permissions")
        ):
            raise Problem(f"Permission readback failed for {key}")
        if kind == "channels" and op.action == "order":
            live = {r["id"]: r for r in await reader.get(dst.id, "channels")}
            for c in src.items["channels"]:
                if c["id"] in ids:
                    expected = project("channels", c, src, ids)
                    if raw(live[ids[c["id"]]]) != raw(expected):
                        raise Problem(f"Overwrite drift after ordering {c['id']}")
        progress(op)
