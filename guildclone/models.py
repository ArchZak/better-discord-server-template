"""Portable records. Discord snowflakes and permission fields stay decimal strings."""

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

type Row = dict[str, Any]
type ID = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,19}$")]
type Bits = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]*)$")]
KINDS = ("roles", "emojis", "stickers", "sounds", "channels", "rules")
SETTINGS = ("widget", "welcome-screen", "onboarding")


class Problem(Exception):
    """Only sanitized diagnostics may reach the console."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Config(Strict):
    directory: str = "data"
    mappings: dict[ID, dict[ID, dict[ID, ID]]] = {}
    profiles: list[list[ID]] = []


class Overwrite(Strict):
    id: ID
    type: Literal[0, 1]
    allow: Bits
    deny: Bits

    @model_validator(mode="after")
    def disjoint(self):
        if int(self.allow) & int(self.deny):
            raise ValueError("Conflicting overwrite")
        return self


class Role(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)
    id: ID
    permissions: Bits
    position: int
    managed: bool
    name: str


class Channel(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)
    id: ID
    type: int
    name: str
    parent_id: ID | None = None
    position: int
    permission_overwrites: list[Overwrite]


class Asset(Strict):
    sha256: Annotated[str, StringConstraints(pattern="^[a-f0-9]{64}$")]
    mime: Literal[
        "image/png",
        "image/gif",
        "image/jpeg",
        "application/json",
        "audio/ogg",
        "audio/mpeg",
    ]
    size: int


class Snapshot(Strict):
    version: Literal[1] = 1
    captured: str = Field(
        default_factory=lambda: datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    )
    guild: Row
    items: dict[str, list[Row]]
    settings: dict[str, Row] = {}
    assets: dict[str, Asset] = {}
    profiles: list[list[ID]] = []
    members: dict[ID, list[ID]] = {}
    issues: list[str] = []
    complete: bool = True

    @property
    def id(self) -> str:
        return self.guild["id"]

    @model_validator(mode="after")
    def validate_records(self):
        import re

        if set(self.items) != set(KINDS) or self.settings.keys() - set(SETTINGS):
            raise ValueError("Invalid inventory")
        ids = set()
        for kind, rows in self.items.items():
            for row in rows:
                key = row["id"]
                if not re.fullmatch("[1-9][0-9]{0,19}", key) or key in ids:
                    raise ValueError("Invalid or duplicate ID")
                ids.add(key)
                if kind == "roles":
                    Role.model_validate(row)
                if kind == "channels":
                    c = Channel.model_validate(row)
                    if len({(o.type, o.id) for o in c.permission_overwrites}) != len(
                        c.permission_overwrites
                    ):
                        raise ValueError("Duplicate overwrite")
        if self.id not in self.index("roles"):
            raise ValueError("Missing everyone role")
        for c in self.items["channels"]:
            if c.get("parent_id") and (
                c["type"] == 4
                or self.index("channels").get(c["parent_id"], {}).get("type") != 4
            ):
                raise ValueError("Invalid category")
        return self

    def index(self, kind: str) -> dict[str, Row]:
        return {r["id"]: r for r in self.items[kind]}

    def count(self) -> int:
        return 1 + len(self.settings) + sum(map(len, self.items.values()))


def atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def save_json(path: Path, data: Row) -> None:
    atomic(path, json.dumps(data, indent=2, ensure_ascii=False).encode())


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def asset_bytes(root: Path, asset: Asset) -> bytes:
    file = root / "assets" / asset.sha256
    if (
        not file.resolve().is_relative_to(root.resolve())
        or file.stat().st_size != asset.size
    ):
        raise Problem("Invalid asset path or length")
    data = file.read_bytes()
    if digest(data) != asset.sha256:
        raise Problem("Asset checksum mismatch")
    return data


def load_snapshot(
    base: Path, path: Path | None, sources: set[str]
) -> tuple[Snapshot, Path]:
    if path is None:
        if len(sources) != 1:
            raise Problem("Specify --snapshot when there is no unique recorded source")
        for file in sorted(
            (base / "snapshots" / next(iter(sources))).glob("*/snapshot.json"),
            reverse=True,
        ):
            candidate = Snapshot.model_validate_json(file.read_bytes())
            if candidate.id not in sources:
                raise Problem("Snapshot source mismatch")
            if candidate.complete:
                path = file
                break
    if path is None:
        raise Problem("No complete snapshot available")
    if path.is_dir():
        path = path / "snapshot.json"
    snap = Snapshot.model_validate_json(path.read_bytes())
    if not snap.complete:
        raise Problem("Incomplete export cannot be restored")
    for asset in snap.assets.values():
        asset_bytes(path.parent, asset)
    return snap, path.parent
