from pathlib import Path

from .api import PATHS, Failure, Reader
from .models import SETTINGS, Asset, Problem, Row, Snapshot, atomic, digest
from .translate import unhandled


def asset_paths(guild: Row, items: dict[str, list[Row]]) -> dict[str, str]:
    paths = {}
    for obj in [guild, *items["roles"]]:
        for field, folder in (
            {
                "icon": "icons",
                "banner": "banners",
                "splash": "splashes",
                "discovery_splash": "discovery-splashes",
            }
            if obj is guild
            else {"icon": "role-icons"}
        ).items():
            if h := obj.get(field):
                ext = "gif" if h.startswith("a_") else "png"
                paths[obj["id"] + "/" + field] = (
                    f"{folder}/{obj['id']}/{h}.{ext}?size=4096"
                )
    for e in items["emojis"]:
        paths[e["id"]] = f"emojis/{e['id']}." + ("gif" if e.get("animated") else "png")
    for s in items["stickers"]:
        paths[s["id"]] = (
            f"stickers/{s['id']}."
            + {1: "png", 2: "png", 3: "json", 4: "gif"}[s["format_type"]]
        )
    for s in items["sounds"]:
        paths[s["id"]] = "soundboard-sounds/" + s["id"]
    return paths


def mime(path: str, data: bytes) -> str:
    if path.startswith("soundboard"):
        return "audio/ogg" if data.startswith(b"OggS") else "audio/mpeg"
    return {"gif": "image/gif", "json": "application/json", "png": "image/png"}[
        path.split("?")[0].split(".")[-1]
    ]


async def scan(
    api: Reader,
    gid: str,
    base: Path | None = None,
    profiles: list[list[str]] | None = None,
) -> Snapshot:
    guild = await api.get(gid)
    if guild["id"] != gid:
        raise Problem("Guild identity mismatch")
    roles = guild.pop("roles")
    me = await api.get(gid, "members/@me")
    mine = [r for r in roles if r["id"] in [gid, *me["roles"]]]
    if (
        not any(int(r["permissions"]) & 8 for r in mine)
        and guild["owner_id"] != me["user"]["id"]
    ):
        raise Problem("Administrator required for complete channel visibility")
    guild["_bot_position"] = max(r["position"] for r in mine)
    guild["_bot_id"] = me["user"]["id"]
    for field in ("emojis", "stickers", "incidents_data", "vanity_url_code"):
        guild.pop(field, None)
    items = {"roles": roles}
    for kind, path in PATHS.items():
        if kind == "roles":
            continue
        rows = await api.get(gid, path)
        if kind == "sounds":
            rows = rows["items"]
            for sound in rows:
                sound["id"] = sound.pop("sound_id")
        for row in rows:
            if row.get("guild_id", gid) != gid:
                raise Problem("Inventory ownership mismatch")
            row.pop("user", None)
        items[kind] = rows
    settings = {}
    for path in SETTINGS:
        try:
            settings[path] = await api.get(gid, path)
        except Failure as exc:
            if exc.status != 404 or path == "widget":
                raise
    if "welcome-screen" in settings:
        settings["welcome-screen"]["enabled"] = (
            "WELCOME_SCREEN_ENABLED" in guild["features"]
        )
    users = {
        o["id"]
        for c in items["channels"]
        for o in c["permission_overwrites"]
        if o["type"] == 1
    }
    members = {}
    combinations = {tuple(sorted(p)) for p in (profiles or [])}
    after = "0"
    while True:
        try:
            page = await api.get(gid, "members", limit=1000, after=after)
        except Failure as exc:
            if exc.status == 403:
                raise Problem(
                    "Enable Server Members Intent for role combinations"
                ) from None
            raise
        for member in page:
            uid = member["user"]["id"]
            combinations.add(tuple(sorted(member["roles"])))
            if uid in users or base is None:
                members[uid] = member["roles"]
        if len(page) < 1000:
            break
        if after == page[-1]["user"]["id"]:
            raise Problem("Member pagination stalled")
        after = page[-1]["user"]["id"]
    snap = Snapshot(
        guild=guild,
        items=items,
        settings=settings,
        profiles=[list(c) for c in sorted(combinations)],
        members=members,
    )
    root = base / "snapshots" / gid / snap.captured if base else None
    for key, path in asset_paths(guild, items).items():
        data = await api.download(path)
        asset = Asset(sha256=digest(data), mime=mime(path, data), size=len(data))
        snap.assets[key] = asset
        if root:
            atomic(root / "assets" / asset.sha256, data)
    snap.issues.extend(unhandled(snap))
    if root:
        atomic(root / "snapshot.json", snap.model_dump_json(indent=2).encode())
    return snap
