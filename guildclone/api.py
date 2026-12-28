"""Only vetted reads on the inventory client. Mutations are bound to a live target."""

import asyncio
import json
import re
from typing import Any

import aiohttp
import discord
from discord.http import Route

from .models import SETTINGS, Problem, Row, Snapshot
from .state import State

PATHS = {
    "roles": "roles",
    "emojis": "emojis",
    "stickers": "stickers",
    "sounds": "soundboard-sounds",
    "channels": "channels",
    "rules": "auto-moderation/rules",
}
READS = {"", *PATHS.values(), *SETTINGS, "members", "members/@me"}


class Failure(Problem):
    def __init__(self, status: int, code: int = 0):
        self.status = status
        super().__init__(f"Discord HTTP {status}, code {code}")


class Reader:
    def __init__(self, client: discord.Client, session: aiohttp.ClientSession):
        self.client = client
        self.session = session

    async def get(self, guild: str, part: str = "", **params: Any) -> Any:
        if not re.fullmatch("[1-9][0-9]{0,19}", guild) or part not in READS:
            raise Problem("Read route rejected")
        if part == "members/@me":
            part = f"members/{self.client.user.id}"
        route = Route(
            "GET",
            "/guilds/{guild_id}" + ("/" + part if part else ""),
            guild_id=int(guild),
        )
        for attempt in range(5):
            try:
                return await self.client.http.request(route, params=params)
            except discord.HTTPException as exc:
                if exc.status < 500 or attempt == 4:
                    raise Failure(exc.status, exc.code) from None
            except (TimeoutError, aiohttp.ClientError, OSError):
                if attempt == 4:
                    raise Problem("Read failed after retries") from None
            await asyncio.sleep(2**attempt)

    async def download(self, path: str) -> bytes:
        if not re.fullmatch(
            r"[a-z-]+/[0-9]+(?:/[a-zA-Z0-9_]+)?(?:\.[a-z]+)?(?:\?size=4096)?", path
        ):
            raise Problem("Invalid CDN path")
        host = (
            "media.discordapp.net"
            if path.startswith("stickers/") and path.endswith(".gif")
            else "cdn.discordapp.com"
        )
        for attempt in range(5):
            try:
                async with self.session.get(
                    f"https://{host}/{path}", allow_redirects=False
                ) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 16 * 1024 * 1024:
                            raise Problem("Asset too large")
                        return data
                    if resp.status == 429:
                        await asyncio.sleep(float(resp.headers.get("Retry-After", "2")))
                        continue
                    if resp.status < 500:
                        raise Failure(resp.status)
            except (TimeoutError, aiohttp.ClientError):
                pass
            await asyncio.sleep(2**attempt)
        raise Problem("Asset download retries exhausted")


class Writer:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        token: str,
        state: State,
        source: str,
        target: Snapshot,
    ):
        state.guard(source, target.id)
        self.state = state
        self.src = source
        self.dst = target.id
        self.channels = set(target.index("channels"))
        self.session = session
        self.token = token
        self.delay = 0.0

    async def send(
        self,
        kind: str,
        action: str,
        key: str | None,
        body: Row,
        reason: str,
        file: tuple[str, bytes, str] | None = None,
    ) -> Any:
        self.state.guard(self.src, self.dst)
        if key is not None and not re.fullmatch("[1-9][0-9]{0,19}", key):
            raise Problem("Invalid resource ID")
        method = {
            "create": "POST",
            "edit": "PATCH",
            "delete": "DELETE",
            "order": "PATCH",
        }[action]
        path = f"/guilds/{self.dst}"
        if kind == "channels" and key:
            if key not in self.channels:
                raise Problem("Channel does not belong to destination")
            path = f"/channels/{key}"
        elif kind in PATHS:
            path += "/" + PATHS[kind] + ("/" + key if key else "")
        elif kind in SETTINGS:
            path += "/" + kind
            if kind == "onboarding":
                method = "PUT"
        elif kind != "guild":
            raise Problem("Unknown destination resource")
        if method == "DELETE" and (not key or kind not in ("channels", "roles")):
            raise Problem("Refusing deletion")
        headers = {
            "Authorization": "Bot " + self.token,
            "X-Audit-Log-Reason": "guildclone-" + reason,
            "User-Agent": "DiscordBot (https://github.com/ArchZak/better-discord-server-template, 0.1)",
        }
        # discord.py retries POST on 5xx internally. Creates must instead enter
        # reconciliation when Discord could have committed before disconnecting.
        for attempt in range(6):
            if self.delay:
                await asyncio.sleep(self.delay)
            self.delay = 0
            kwargs = {}
            if file:
                form = aiohttp.FormData()
                for name, val in body.items():
                    form.add_field(name, str(val or ""))
                form.add_field("file", file[1], filename=file[0], content_type=file[2])
                kwargs["data"] = form
            elif method != "DELETE":
                kwargs["json"] = body.get("_order", body)
            try:
                async with self.session.request(
                    method,
                    Route.BASE + path,
                    headers=headers,
                    allow_redirects=False,
                    **kwargs,
                ) as resp:
                    status = resp.status
                    data = json.loads(await resp.read() or b"{}")
                    if resp.headers.get("X-RateLimit-Remaining") == "0":
                        self.delay = float(
                            resp.headers.get("X-RateLimit-Reset-After", "1")
                        )
                    if 200 <= status < 300:
                        if kind == "channels" and action == "create":
                            if data.get("guild_id") != self.dst:
                                raise Problem("Unexpected channel owner")
                            self.channels.add(data["id"])
                        return data
                    if status == 429:
                        self.delay = max(
                            self.delay,
                            float(
                                data.get(
                                    "retry_after", resp.headers.get("Retry-After", "1")
                                )
                            ),
                        )
                        continue
                    if status < 500 or method == "POST":
                        raise Failure(status, data.get("code", 0))
            except (aiohttp.ClientError, TimeoutError, json.JSONDecodeError):
                if method == "POST":
                    raise Problem("Uncertain creation outcome") from None
            self.delay = max(self.delay, 2**attempt)
        raise Problem("Destination retries exhausted")
