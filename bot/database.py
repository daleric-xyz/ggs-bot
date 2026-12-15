from pathlib import Path

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id                        INTEGER PRIMARY KEY,
    events_channel_id               INTEGER,
    events_board_channel_id         INTEGER,
    events_board_message_id         INTEGER,
    panel_channel_id                INTEGER,
    panel_header_message_id         INTEGER,
    panel_events_message_id         INTEGER,
    panel_comp_message_id           INTEGER,
    panel_polls_message_id          INTEGER,
    panel_announce_message_id       INTEGER,
    announcements_channel_id        INTEGER,
    polls_channel_id                INTEGER,
    reminders_channel_id            INTEGER,
    mod_role_id                     INTEGER,
    admin_role_id                   INTEGER,
    wom_group_id                    INTEGER,
    temple_group_id                 INTEGER,
    botw_enabled                    INTEGER DEFAULT 1,
    sotw_enabled                    INTEGER DEFAULT 1,
    botw_frequency                  TEXT    DEFAULT 'weekly',
    sotw_frequency                  TEXT    DEFAULT 'weekly',
    botw_day                        INTEGER DEFAULT 0,
    sotw_day                        INTEGER DEFAULT 0,
    applications_channel_id         INTEGER,
    applications_review_channel_id  INTEGER,
    non_member_role_id              INTEGER,
    member_role_id                  INTEGER,
    ticket_panel_channel_id         INTEGER,
    tickets_category_id             INTEGER,
    ticket_log_channel_id           INTEGER,
    leaderboard_channel_id          INTEGER,
    leaderboard_info_message_id     INTEGER,
    leaderboard_message_id          INTEGER,
    coffer_donate_channel_id        INTEGER,
    coffer_donate_message_id        INTEGER,
    coffer_log_channel_id           INTEGER,
    coffer_panel_channel_id         INTEGER,
    coffer_panel_message_id         INTEGER
);

CREATE TABLE IF NOT EXISTS coffer_state (
    guild_id      INTEGER PRIMARY KEY,
    balance       INTEGER NOT NULL DEFAULT 0,
    cap           INTEGER NOT NULL DEFAULT 50000000,
    full_notified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS coffer_holders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    user_id     INTEGER,
    name        TEXT    NOT NULL,
    balance     INTEGER NOT NULL DEFAULT 0,
    UNIQUE(guild_id, name)
);

CREATE TABLE IF NOT EXISTS coffer_transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id      INTEGER NOT NULL,
    type          TEXT    NOT NULL,
    user_id       INTEGER,
    rsn           TEXT,
    amount        INTEGER NOT NULL,
    proof_url     TEXT,
    proof_filename TEXT,
    status        TEXT    NOT NULL DEFAULT 'pending',
    reason        TEXT,
    log_message_id INTEGER,
    handled_by    INTEGER,
    created_at    INTEGER DEFAULT (unixepoch()),
    handled_at    INTEGER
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
    reminder_10m_sent       INTEGER DEFAULT 0,
    results_posted          INTEGER DEFAULT 0,
    start_notified          INTEGER DEFAULT 0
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
    UNIQUE(poll_id, user_id, option_index)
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

CREATE TABLE IF NOT EXISTS applications (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id          INTEGER NOT NULL,
    user_id           INTEGER NOT NULL,
    rs_username       TEXT,
    answers           TEXT    NOT NULL,
    status            TEXT    DEFAULT 'pending',
    review_message_id INTEGER,
    reviewer_id       INTEGER,
    submitted_at      INTEGER DEFAULT (unixepoch()),
    duration_seconds  INTEGER
);

CREATE TABLE IF NOT EXISTS point_awards (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    rsn         TEXT    NOT NULL,
    event_name  TEXT    NOT NULL,
    event_type  TEXT    NOT NULL,
    placement   INTEGER,
    points      INTEGER NOT NULL,
    awarded_at  INTEGER DEFAULT (unixepoch()),
    awarded_by  INTEGER
);

CREATE TABLE IF NOT EXISTS event_signups (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id         INTEGER NOT NULL,
    event_id         INTEGER NOT NULL,
    user_id          INTEGER NOT NULL,
    discord_username TEXT    NOT NULL,
    rsn              TEXT    NOT NULL,
    playtime         TEXT    NOT NULL,
    signed_up_at     INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(event_id, user_id)
);

CREATE TABLE IF NOT EXISTS tickets (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id            INTEGER NOT NULL,
    channel_id          INTEGER NOT NULL,
    user_id             INTEGER NOT NULL,
    ticket_type         TEXT    NOT NULL,
    ticket_number       INTEGER NOT NULL,
    description         TEXT,
    status              TEXT    DEFAULT 'open',
    created_at          INTEGER DEFAULT (unixepoch()),
    closed_by           INTEGER,
    closed_at           INTEGER,
    welcome_message_id  INTEGER,
    controls_message_id INTEGER
);

CREATE TABLE IF NOT EXISTS rsn_links (
    guild_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    rsn       TEXT    NOT NULL,
    rsn_key   TEXT    NOT NULL,
    source    TEXT    NOT NULL,
    linked_at INTEGER DEFAULT (unixepoch()),
    PRIMARY KEY (guild_id, user_id),
    UNIQUE (guild_id, rsn_key)
);

CREATE TABLE IF NOT EXISTS comp_ballots (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER,
    options    TEXT    NOT NULL,
    closes_at  INTEGER NOT NULL,
    is_closed  INTEGER DEFAULT 0,
    winner     TEXT,
    UNIQUE (guild_id, closes_at)
);

CREATE TABLE IF NOT EXISTS comp_ballot_votes (
    ballot_id    INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    option_index INTEGER NOT NULL,
    PRIMARY KEY (ballot_id, user_id)
);

CREATE TABLE IF NOT EXISTS lfg_groups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER,
    thread_id  INTEGER,
    host_id    INTEGER NOT NULL,
    activity   TEXT    NOT NULL,
    starts_at  INTEGER NOT NULL,
    deadline   INTEGER NOT NULL,
    size       INTEGER NOT NULL,
    min_size   INTEGER NOT NULL,
    notes      TEXT,
    roles      TEXT,
    status     TEXT    NOT NULL DEFAULT 'open',
    confirmed  INTEGER NOT NULL DEFAULT 0,
    warned     INTEGER NOT NULL DEFAULT 0,
    reminded   INTEGER NOT NULL DEFAULT 0,
    event_id   INTEGER,
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
);

CREATE TABLE IF NOT EXISTS lfg_members (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    UNIQUE (group_id, user_id)
);

CREATE TABLE IF NOT EXISTS lfg_pings (
    role_id INTEGER PRIMARY KEY,
    last_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS user_timezones (
    user_id INTEGER PRIMARY KEY,
    tz      TEXT NOT NULL
);
"""

# Applied once to existing databases — silently skipped if the column already exists.
_MIGRATIONS = [
    "ALTER TABLE events ADD COLUMN results_posted INTEGER DEFAULT 0",
    "UPDATE competition_pool SET excluded = 1 WHERE pool_type = 'boss' AND item_name IN ('Hespori', 'Mimic', 'Skotizo')",
    "ALTER TABLE events ADD COLUMN start_notified INTEGER DEFAULT 0",
    "ALTER TABLE guild_config ADD COLUMN applications_channel_id        INTEGER",
    "ALTER TABLE guild_config ADD COLUMN applications_review_channel_id INTEGER",
    "ALTER TABLE guild_config ADD COLUMN non_member_role_id             INTEGER",
    "ALTER TABLE guild_config ADD COLUMN member_role_id                 INTEGER",
    "ALTER TABLE guild_config ADD COLUMN ticket_panel_channel_id        INTEGER",
    "ALTER TABLE guild_config ADD COLUMN tickets_category_id            INTEGER",
    "ALTER TABLE guild_config ADD COLUMN ticket_log_channel_id          INTEGER",
    "ALTER TABLE guild_config ADD COLUMN polls_channel_id               INTEGER",
    "ALTER TABLE guild_config ADD COLUMN leaderboard_channel_id         INTEGER",
    "ALTER TABLE guild_config ADD COLUMN leaderboard_info_message_id    INTEGER",
    "ALTER TABLE guild_config ADD COLUMN leaderboard_message_id         INTEGER",
    "ALTER TABLE guild_config ADD COLUMN info_panel_channel_id          INTEGER",
    "ALTER TABLE guild_config ADD COLUMN info_stats_message_id          INTEGER",
    "ALTER TABLE guild_config ADD COLUMN info_ranks_message_id          INTEGER",
    "ALTER TABLE guild_config ADD COLUMN info_roles_message_id          INTEGER",
    "ALTER TABLE guild_config ADD COLUMN info_raider_message_id         INTEGER",
    "ALTER TABLE guild_config ADD COLUMN rules_panel_channel_id         INTEGER",
    "ALTER TABLE guild_config ADD COLUMN rules_message_id               INTEGER",
    "ALTER TABLE guild_config ADD COLUMN coffer_donate_channel_id       INTEGER",
    "ALTER TABLE guild_config ADD COLUMN coffer_donate_message_id       INTEGER",
    "ALTER TABLE guild_config ADD COLUMN coffer_log_channel_id          INTEGER",
    "ALTER TABLE guild_config ADD COLUMN coffer_panel_channel_id        INTEGER",
    "ALTER TABLE guild_config ADD COLUMN coffer_panel_message_id        INTEGER",
    "ALTER TABLE guild_config ADD COLUMN comp_review_channel_id         INTEGER",
    "ALTER TABLE guild_config ADD COLUMN comp_next_skip                 INTEGER DEFAULT 0",
    "ALTER TABLE guild_config ADD COLUMN comp_next_override             TEXT",
    "ALTER TABLE guild_config ADD COLUMN comp_pending_comp_type         TEXT",
    "ALTER TABLE guild_config ADD COLUMN comp_pending_item              TEXT",
    "ALTER TABLE guild_config ADD COLUMN comp_pending_message_id        INTEGER",
    "ALTER TABLE guild_config ADD COLUMN lfg_channel_id                 INTEGER",
    "ALTER TABLE guild_config ADD COLUMN lfg_panel_message_id           INTEGER",
    "ALTER TABLE guild_config ADD COLUMN lfg_note_channel_id            INTEGER",
    "ALTER TABLE guild_config ADD COLUMN lfg_lock_state                 TEXT",
    "ALTER TABLE guild_config ADD COLUMN name_change_cursor             TEXT",
]


async def init_db(db_path: str) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.executescript(SCHEMA)
        for migration in _MIGRATIONS:
            try:
                await db.execute(migration)
            except Exception:
                pass
        await db.commit()


def connect(db_path: str) -> aiosqlite.Connection:
    return aiosqlite.connect(db_path)
