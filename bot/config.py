import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    discord_token: str
    database_path: str = "data/ggs.db"
    test_guild_id: int | None = None
    wom_group_id: int = 0
    wom_verification_code: str = ""
    temple_group_id: int = 0


def load_config() -> Config:
    raw_guild = os.getenv("TEST_GUILD_ID", "")
    return Config(
        discord_token=os.environ["DISCORD_TOKEN"],
        database_path=os.getenv("DATABASE_PATH", "data/ggs.db"),
        test_guild_id=int(raw_guild) if raw_guild.strip() else None,
        wom_group_id=int(os.getenv("WOM_GROUP_ID", "0")),
        wom_verification_code=os.getenv("WOM_VERIFICATION_CODE", ""),
        temple_group_id=int(os.getenv("TEMPLE_GROUP_ID", "0")),
    )
