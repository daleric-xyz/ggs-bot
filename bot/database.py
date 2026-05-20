import aiosqlite
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id                 INTEGER PRIMARY KEY,
    events_channel_id        INTEGER,
    events_board_channel_id  INTEGER,
    events_board_message_id  INTEGER,
    panel_channel_id           INTEGER,
    panel_header_message_id    INTEGER,
    panel_events_message_id    INTEGER,
    panel_comp_message_id      INTEGER,
    panel_polls_message_id     INTEGER,
    panel_announce_message_id  INTEGER,
    announcements_channel_id   INTEGER,
    reminders_channel_id     INTEGER,
    announcements_channel_id INTEGER,
    mod_role_id              INTEGER,
    admin_role_id            INTEGER,
    wom_group_id             INTEGER,
    temple_group_id          INTEGER,
    botw_enabled             INTEGER DEFAULT 1,
    sotw_enabled             INTEGER DEFAULT 1,
    botw_frequency           TEXT    DEFAULT 'weekly',
    sotw_frequency           TEXT    DEFAULT 'weekly',
    botw_day                 INTEGER DEFAULT 0,
    sotw_day                 INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id                INTEGER NOT NULL,
    discord_event_id        INTEGER,
    wom_competition_id      INTEGER,
    title                   TEXT    NOT NULL,
    description             TEXT,
    event_type              TEXT    DEFAULT 'custom',
    boss_or_skill           TEXT,
    start_time              INTEGER NOT NULL,
    end_time                INTEGER NOT NULL,
    announcement_message_id INTEGER,
    created_at              INTEGER DEFAULT (unixepoch()),
    reminder_24h_sent       INTEGER DEFAULT 0,
    reminder_1h_sent        INTEGER DEFAULT 0,
    reminder_10m_sent       INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS polls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    channel_id  INTEGER NOT NULL,
    message_id  INTEGER,
    question    TEXT    NOT NULL,
    options     TEXT    NOT NULL,
    closes_at   INTEGER,
    is_closed   INTEGER DEFAULT 0,
    created_at  INTEGER DEFAULT (unixepoch())
);

CREATE TABLE IF NOT EXISTS poll_votes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    poll_id      INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    option_index INTEGER NOT NULL,
    voted_at     INTEGER DEFAULT (unixepoch()),
    UNIQUE(poll_id, user_id)
);

CREATE TABLE IF NOT EXISTS competition_pool (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     INTEGER NOT NULL,
    pool_type    TEXT    NOT NULL,
    item_name    TEXT    NOT NULL,
    last_used_at INTEGER,
    use_count    INTEGER DEFAULT 0,
    excluded     INTEGER DEFAULT 0,
    UNIQUE(guild_id, pool_type, item_name)
);
"""


async def init_db(db_path: str) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(SCHEMA)
        await db.commit()


def connect(db_path: str) -> aiosqlite.Connection:
    return aiosqlite.connect(db_path)
