from discord import Permissions

from .models import Row


def raw(channel: Row) -> set[tuple[int, str, int, int]]:
    return {
        (o["type"], o["id"], int(o["allow"]), int(o["deny"]))
        for o in channel["permission_overwrites"]
    }


def synced(channel: Row, channels: dict[str, Row]) -> bool:
    parent = channels.get(channel.get("parent_id", ""))
    return parent is not None and raw(channel) == raw(parent)


def effective(
    guild: str,
    roles: dict[str, int],
    profile: tuple[str, ...],
    channel: Row,
    member: str | None = None,
) -> int:
    value = roles[guild]
    for role in profile:
        value |= roles[role]
    if value & 8:
        return Permissions.all().value
    layers = [[0, 0] for _ in range(3)]
    for o in channel["permission_overwrites"]:
        key = o["id"]
        if o["type"] == 1:
            if key != member:
                continue
            layer = 2
        elif key == guild:
            layer = 0
        elif key in profile:
            layer = 1
        else:
            continue
        layers[layer][0] |= int(o["deny"])
        layers[layer][1] |= int(o["allow"])
    for deny, allow in layers:
        value = (value & ~deny) | allow
    p = Permissions(value)
    if not p.view_channel:
        return value & ~Permissions.all_channel().value
    if not p.send_messages:
        p.update(
            send_tts_messages=False,
            mention_everyone=False,
            embed_links=False,
            attach_files=False,
        )
    if channel["type"] in (2, 13):
        if not p.connect:
            p.value &= ~Permissions.voice().value
            p.update(manage_channels=False, manage_roles=False)
    elif channel["type"] != 4:
        p.value &= ~Permissions.voice().value
    return p.value
