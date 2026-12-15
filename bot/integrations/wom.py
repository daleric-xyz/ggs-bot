"""WiseOldMan API v2 client. Read endpoints need no auth; write endpoints use the group verification code."""

import logging
import time
from datetime import datetime

import aiohttp

log = logging.getLogger("ggs-bot")

BASE = "https://api.wiseoldman.net/v2"
HEADERS = {"User-Agent": "ggs-bot/1.0 (discord bot; aiohttp)"}


class WOMClient:
    def __init__(self, group_id: int, verification_code: str = ""):
        self.group_id = group_id
        self.verification_code = verification_code
        self._session: aiohttp.ClientSession | None = None
        self._cache: dict[str, tuple[float, object]] = {}

    async def _session_(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers=HEADERS)
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def cached(self, key: str, fetch, ttl: int = 300):
        """Reuse a recent response — member-facing buttons would otherwise hit WOM's rate limit."""
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        value = await fetch()
        self._cache[key] = (time.monotonic(), value)
        return value

    async def get_group(self) -> dict:
        s = await self._session_()
        async with s.get(f"{BASE}/groups/{self.group_id}") as r:
            r.raise_for_status()
            return await r.json()

    async def get_group_statistics(self) -> dict:
        s = await self._session_()
        async with s.get(f"{BASE}/groups/{self.group_id}/statistics") as r:
            r.raise_for_status()
            return await r.json()

    async def get_group_competitions(self) -> list[dict]:
        """All competitions for the group (upcoming, ongoing, and recent)."""
        s = await self._session_()
        async with s.get(f"{BASE}/groups/{self.group_id}/competitions") as r:
            r.raise_for_status()
            return await r.json()

    async def get_competition(self, competition_id: int) -> dict:
        s = await self._session_()
        async with s.get(f"{BASE}/competitions/{competition_id}") as r:
            r.raise_for_status()
            return await r.json()

    async def get_competition_standings(self, competition_id: int) -> list[dict]:
        """All participants sorted by gains descending. Display code should slice to top 10."""
        data = await self.get_competition(competition_id)
        participants = data.get("participations", [])
        log.info("WOM competition %s: %d participations in API response", competition_id, len(participants))
        participants.sort(key=lambda p: p.get("progress", {}).get("gained", 0), reverse=True)
        return [
            {
                "username": p["player"]["displayName"],
                "gained": p.get("progress", {}).get("gained", 0),
                "rank": i + 1,
            }
            for i, p in enumerate(participants)
        ]

    async def get_name_changes(self, since: str | None = None) -> list[dict]:
        """The group's name changes, newest first, stopping at the first one resolved at or before `since`."""
        s, out, offset = await self._session_(), [], 0
        while True:
            async with s.get(
                f"{BASE}/groups/{self.group_id}/name-changes", params={"limit": 50, "offset": offset}
            ) as r:
                r.raise_for_status()
                page = await r.json()
            for change in page:
                if since and (change["resolvedAt"] or change["createdAt"]) <= since:
                    return out
                out.append(change)
            if len(page) < 50:
                return out
            offset += 50

    async def get_group_members(self) -> list[dict]:
        s = await self._session_()
        async with s.get(f"{BASE}/groups/{self.group_id}/members") as r:
            r.raise_for_status()
            return await r.json()

    async def get_group_gained(self, metric: str, start: datetime, end: datetime) -> list[dict]:
        """Gains for all group members for a metric between two dates (fallback for competitions with no WOM ID)."""
        s = await self._session_()
        params = {
            "metric": metric,
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
        }
        async with s.get(f"{BASE}/groups/{self.group_id}/gained", params=params) as r:
            if not r.ok:
                body = await r.text()
                raise ValueError(f"WOM {r.status}: {body}")
            data = await r.json()
        results = []
        for entry in data:
            gained = entry.get("data", {}).get("gained", 0)
            if gained > 0:
                results.append(
                    {
                        "username": entry["player"]["displayName"],
                        "gained": int(gained),
                    }
                )
        results.sort(key=lambda x: x["gained"], reverse=True)
        for i, p in enumerate(results):
            p["rank"] = i + 1
        return results

    async def create_competition(
        self,
        title: str,
        metric: str,
        starts_at: datetime,
        ends_at: datetime,
    ) -> dict:
        if not self.verification_code:
            raise ValueError("WOM group verification code required to create competitions.")
        s = await self._session_()
        payload = {
            "title": title,
            "metric": metric,
            "startsAt": starts_at.isoformat(),
            "endsAt": ends_at.isoformat(),
            "groupId": self.group_id,
            "groupVerificationCode": self.verification_code,
        }
        async with s.post(f"{BASE}/competitions", json=payload) as r:
            if not r.ok:
                body = await r.text()
                raise ValueError(f"WOM {r.status}: {body}")
            data = await r.json()
            # WOM v2 wraps the created competition under a "competition" key
            return data.get("competition", data)

    async def add_member(self, username: str, role: str = "member") -> bool:
        """Add a player to the WOM group. Returns False if they were already in it."""
        if not self.verification_code:
            raise ValueError("WOM group verification code required to add members.")
        s = await self._session_()
        payload = {
            "verificationCode": self.verification_code,
            "members": [{"username": username, "role": role}],
        }
        async with s.post(f"{BASE}/groups/{self.group_id}/members", json=payload) as r:
            if r.ok:
                self._cache.pop("group", None)
                return True
            body = await r.text()
            if r.status == 400 and "already" in body.lower():
                return False
            raise ValueError(f"WOM {r.status}: {body[:200]}")

    async def delete_competition(self, competition_id: int, competition_code: str | None = None) -> None:
        if not self.verification_code and not competition_code:
            raise ValueError("WOM verification code required to delete competitions.")
        s = await self._session_()
        # WOM accepts either the competition's own verificationCode or the group's
        payload = {"verificationCode": competition_code or self.verification_code}
        async with s.delete(f"{BASE}/competitions/{competition_id}", json=payload) as r:
            r.raise_for_status()

    def competition_url(self, competition_id: int) -> str:
        return f"https://wiseoldman.net/competitions/{competition_id}"

    def group_url(self) -> str:
        return f"https://wiseoldman.net/groups/{self.group_id}"
