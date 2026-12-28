"""Local write-ahead journal. No Discord credentials or request bodies."""

import json
import sqlite3
from pathlib import Path
from uuid import uuid4

from .models import Problem, Row


class State:
    def __init__(self, base: Path):
        base.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(base / "state.sqlite3")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS mappings(src TEXT,dst TEXT,old TEXT,new TEXT,
          PRIMARY KEY(src,dst,old), UNIQUE(src,dst,new));
        CREATE TABLE IF NOT EXISTS operations(token TEXT PRIMARY KEY,src TEXT,dst TEXT,
          run TEXT,kind TEXT,old TEXT,action TEXT,status TEXT,new TEXT,created DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS pending(src TEXT,dst TEXT,old TEXT,overwrites TEXT,
          PRIMARY KEY(src,dst,old));
        """)

        for directory in (base / "snapshots").glob("*"):
            if (
                directory.is_dir()
                and directory.name.isascii()
                and directory.name.isdecimal()
            ):
                self.protect(directory.name)

    def sources(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT id FROM sources")}

    def protect(self, source: str) -> None:
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO sources VALUES(?)", (source,))

    def guard(self, src: str, dst: str) -> None:
        if dst == src or dst in self.sources():
            raise Problem("Refusing to write to a protected source")

    def mappings(self, src: str, dst: str) -> dict[str, str]:
        return dict(
            self.db.execute(
                "SELECT old,new FROM mappings WHERE src=? AND dst=?", (src, dst)
            )
        )

    def bind(self, src: str, dst: str, ids: dict[str, str]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT INTO mappings VALUES(?,?,?,?) ON CONFLICT(src,dst,old) DO UPDATE SET new=excluded.new",
                [(src, dst, a, b) for a, b in ids.items()],
            )

    def begin(
        self, src: str, dst: str, run: str, kind: str, old: str, action: str
    ) -> str:
        self.guard(src, dst)
        token = uuid4().hex
        with self.db:
            self.db.execute(
                "INSERT INTO operations(token,src,dst,run,kind,old,action,status) VALUES(?,?,?,?,?,?,?,'started')",
                (token, src, dst, run, kind, old, action),
            )
        return token

    def finish(self, token: str, new: str | None = None, status: str = "done") -> None:
        with self.db:
            src, dst, old, action = self.db.execute(
                "SELECT src,dst,old,action FROM operations WHERE token=?", (token,)
            ).fetchone()
            if action == "create" and new:
                self.db.execute(
                    "INSERT INTO mappings VALUES(?,?,?,?) ON CONFLICT(src,dst,old) DO UPDATE SET new=excluded.new",
                    (src, dst, old, new),
                )
            self.db.execute(
                "UPDATE operations SET status=?,new=? WHERE token=?",
                (status, new, token),
            )

    def uncertain(self, dst: str) -> list[tuple[str, str, str, str]]:
        return self.db.execute(
            "SELECT token,src,kind,old FROM operations WHERE dst=? AND action='create' AND status='started'",
            (dst,),
        ).fetchall()

    def pending(self, src: str, dst: str, channels: list[Row]) -> None:
        with self.db:
            self.db.execute("DELETE FROM pending WHERE src=? AND dst=?", (src, dst))
            self.db.executemany(
                "INSERT INTO pending VALUES(?,?,?,?)",
                [
                    (src, dst, c["id"], json.dumps(c["permission_overwrites"]))
                    for c in channels
                ],
            )
