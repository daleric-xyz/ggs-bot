"""WiseOldMan API v2 client."""
import aiohttp
from datetime import datetime

BASE = "https://api.wiseoldman.net/v2"


class WOMClient:
    def __init__(self, group_id: int, api_key: str):
        self.group_id = group_id
        self.api_key  = api_key
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(headers={"x-api-key": self.api_key})
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def create_competition(
        self,
        title: str,
        metric: str,
        starts_at: datetime,
        ends_at: datetime,
    ) -> dict:
        session = await self._get_session()
        payload = {
            "title":                  title,
            "metric":                 metric,
            "startsAt":               starts_at.isoformat(),
            "endsAt":                 ends_at.isoformat(),
            "groupId":                self.group_id,
            "groupVerificationCode":  self.api_key,
        }
        async with session.post(f"{BASE}/competitions", json=payload) as r:
            r.raise_for_status()
            return await r.json()

    async def get_competition(self, competition_id: int) -> dict:
        session = await self._get_session()
        async with session.get(f"{BASE}/competitions/{competition_id}") as r:
            r.raise_for_status()
            return await r.json()

    async def get_competition_top5(self, competition_id: int) -> list[dict]:
        data = await self.get_competition(competition_id)
        participants = data.get("participations", [])
        participants.sort(key=lambda p: p.get("progress", {}).get("gained", 0), reverse=True)
        return [
            {
                "username": p["player"]["displayName"],
                "gained":   p.get("progress", {}).get("gained", 0),
                "rank":     i + 1,
            }
            for i, p in enumerate(participants[:10])
        ]

    def competition_url(self, competition_id: int) -> str:
        return f"https://wiseoldman.net/competitions/{competition_id}"

    async def get_group_members(self) -> list[dict]:
        session = await self._get_session()
        async with session.get(f"{BASE}/groups/{self.group_id}/members") as r:
            r.raise_for_status()
            return await r.json()
