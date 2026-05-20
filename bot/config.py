import os
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    discord_token: str
    database_path: str = "data/ggs.db"
    test_guild_id: int | None = None
    wom_group_id: int = 0
    wom_api_key: str = ""
    temple_group_id: int = 0
    gcal_credentials_file: str = "credentials.json"
    gcal_calendar_id: str = ""


def load_config() -> Config:
    raw_guild = os.getenv("TEST_GUILD_ID", "")
    return Config(
        discord_token=os.environ["DISCORD_TOKEN"],
        database_path=os.getenv("DATABASE_PATH", "data/ggs.db"),
        test_guild_id=int(raw_guild) if raw_guild.strip() else None,
        wom_group_id=int(os.getenv("WOM_GROUP_ID", "0")),
        wom_api_key=os.getenv("WOM_API_KEY", ""),
        temple_group_id=int(os.getenv("TEMPLE_GROUP_ID", "0")),
        gcal_credentials_file=os.getenv("GCAL_CREDENTIALS_FILE", "credentials.json"),
        gcal_calendar_id=os.getenv("GCAL_CALENDAR_ID", ""),
    )
