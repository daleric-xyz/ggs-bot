"""TempleOSRS API client."""
import aiohttp

BASE = "https://templeosrs.com/api"


class TempleClient:
    def group_url(self) -> str:
        return f"https://templeosrs.com/groups/overview.php?id={self.group_id}"

    def __init__(self, group_id: int):
        self.group_id = group_id
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def get_group_stats(self) -> dict:
        session = await self._get_session()
        async with session.get(f"{BASE}/groups/group-info.php", params={"id": self.group_id}) as r:
            r.raise_for_status()
            return await r.json()

    async def get_player_stats(self, username: str) -> dict:
        session = await self._get_session()
        async with session.get(f"{BASE}/player_stats.php", params={"player": username}) as r:
            r.raise_for_status()
            return await r.json()

    async def get_group_skill_gained(self, skill: str, period: str = "week") -> list[dict]:
        """Return group XP gained for a skill over a period (week/month/day)."""
        session = await self._get_session()
        params = {"id": self.group_id, "skill": skill, "period": period}
        async with session.get(f"{BASE}/groups/gained.php", params=params) as r:
            r.raise_for_status()
            data = await r.json()
            members = data.get("data", {}).get("memberList", {})
            return [
                {"username": name, "gained": info.get("Gained", 0)}
                for name, info in members.items()
            ]

    async def get_group_boss_gained(self, boss: str, period: str = "week") -> list[dict]:
        """Return group KC gained for a boss over a period."""
        session = await self._get_session()
        params = {"id": self.group_id, "boss": boss, "period": period}
        async with session.get(f"{BASE}/groups/gained.php", params=params) as r:
            r.raise_for_status()
            data = await r.json()
            members = data.get("data", {}).get("memberList", {})
            return [
                {"username": name, "gained": info.get("Gained", 0)}
                for name, info in members.items()
            ]
