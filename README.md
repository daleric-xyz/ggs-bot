# GGs Clan Bot

A Discord bot for the GGs OSRS clan. Manages events, Boss/Skill of the Week competitions, polls, announcements, clan applications, and tickets — all through a persistent button-based control panel.

---

## Features

### Control Panel
A single persistent message posted to a staff channel containing all management tools. Slash commands are entry points only; day-to-day use is entirely button and select-menu driven.

### Events
- Create clan events (bingo, tile race, XP gatherings, etc.) via a structured modal with title, overview, start/end times, and free-form details sections (tracked skills, rules, prizes, participation instructions)
- Scheduled events are created in Discord natively and announced to the events channel via a Components v2 container
- **30-day events board** — a pinned message in a dedicated channel that auto-updates every 30 minutes with all upcoming events
- **Reminders** — automatic pings at 24h, 1h, and 10 minutes before each event starts

### Boss of the Week / Skill of the Week
- **Fully automated** — every Monday at midnight UTC, the bot picks the least-recently-used boss/skill from the rotation pool, creates a WOM competition, and posts the announcement
- **Confirmation flow** for manual triggers — shows what was picked with options to Confirm, set Custom Dates, Re-roll, or Cancel; warns if the same item was used in the last 14 days
- **Automatic results** — a loop runs every 30 minutes and posts final standings when a competition ends, so the full Monday cycle (results → new competition) requires no human input
- **Pool rotation** — all 63 bosses and 25 skills tracked with least-recently-used ordering and per-guild exclusion support
- WOM and TempleOSRS links included in all competition posts

### Polls
- Button-based voting with live result updates
- 2–4 options, optional closing time, mod-only close button
- Views are restored on bot restart so existing polls remain interactive

### Announcements
- Post a formatted announcement to any channel (defaults to configured announcements channel, overridable per post)
- `/announce` for quick access without going through the panel

### Clan Applications
- Persistent panel in the applications channel with an **Apply Now** button
- Two-step modal flow (6 questions across two modals, working around Discord's 5-field limit)
- Duplicate-pending check prevents double submissions
- Submitted applications appear in the staff review channel as an embed with all answers and submission stats (RS username, timezone, total level, raiding experience, event interest, how they heard about us)
- Staff review buttons: **Approve** (removes Non-Member role, grants Sapphire role, DMs acceptance message), **Deny** (confirmation step, DMs denial message), **Open Ticket** (creates a linked support ticket for the applicant)

### Tickets
- Panel with **Event Ticket** and **Support Ticket** select menu
- On selection, a modal prompts the user to describe their request
- Creates a private channel (`support-0001`, `event-0002`, etc.) with the user and all mod/admin roles
- Multiple tickets per user are supported; channel names are sequential per guild
- **Close** button makes the channel read-only for the user and posts staff controls
- Staff controls: **Transcript** (full HTML export of the channel saved to the configured log channel), **Open** (reopen), **Delete** (with confirmation)
- All persistent views are restored on bot restart

### Admin Panel (`/admin`)
| Section | What you configure |
|---|---|
| Channels | Events announcements, events board, reminders, announcements |
| Roles | Mod, Admin, Non-Member (removed on approval), Member/Sapphire (granted on approval) |
| Applications & Tickets | Applications panel channel, staff review channel, ticket panel channel, ticket transcripts channel, ticket channels category |
| Integrations | WOM Group ID, TempleOSRS Group ID |
| Post Control Panel | Posts/reposts the management panel to a channel (remembers the channel) |
| Backup DB | Sends the current SQLite database as a timestamped file attachment |
| View Config | Shows all current settings with channel/role mentions resolved |

---

## Setup

### Requirements
- Python 3.12+
- A Discord bot application with the following intents enabled: **Server Members**, **Message Content**, **Guild Scheduled Events**

### Installation

```bash
git clone https://github.com/daleric/ggs-bot
cd ggs-bot
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Configuration

Copy `.env.example` to `.env` and fill in the values:

```env
DISCORD_TOKEN=your_bot_token_here

# Guild ID to sync slash commands to during development (remove for global sync)
TEST_GUILD_ID=123456789012345678

# Path where the SQLite database file will be created
DATABASE_PATH=data/ggs.db

# Wise Old Man — group ID is required for competition tracking
# Verification code is required to create/delete competitions (found in WOM group settings)
WOM_GROUP_ID=7217
WOM_VERIFICATION_CODE=

# TempleOSRS group ID (optional, used for group links in competition posts)
TEMPLE_GROUP_ID=2416
```

### Bot Permissions

When inviting the bot, ensure it has the following permissions:
- `Manage Channels` — creates ticket channels
- `Manage Roles` — grants/removes roles on application approval
- `Send Messages` + `Embed Links` + `Attach Files` — posts panels, announcements, transcripts
- `Read Message History` — generates ticket transcripts
- `Create Events` — creates Discord scheduled events

The OAuth2 scope must include both `bot` and `applications.commands`.

### Running

```bash
python -m bot.main
```

---

## First-time configuration

1. Run the bot and invite it to your server
2. Use `/admin` to open the admin panel
3. **Roles** → set Mod, Admin, Non-Member, and Member/Sapphire roles
4. **Channels** → set events announcements, events board, reminders, and announcements channels
5. **Applications & Tickets** → set all five channel/category fields
6. **Integrations** → set WOM and TempleOSRS group IDs if not already in `.env`
7. **Post Control Panel** → select the staff channel to post the management panel in
8. `/application_panel` → posts the Apply Now panel in the configured applications channel
9. `/ticket_panel` → posts the ticket select menu in the configured ticket channel

---

## Slash commands

| Command | Description |
|---|---|
| `/admin` | Open the admin configuration panel |
| `/events` | Open the events management panel |
| `/competition` | Open the competition management panel |
| `/results` | View current competition standings (with option to post publicly) |
| `/poll` | Open the poll management panel |
| `/announce` | Post a clan announcement |
| `/event_cancel <id>` | Cancel a scheduled event by its database ID |
| `/application_panel` | Post the clan application panel to the configured channel |
| `/ticket_panel` | Post the ticket panel to the configured channel |

---

## Project structure

```
ggs-bot/
├── bot/
│   ├── main.py                  # Bot entry point, cog loader
│   ├── config.py                # .env loading
│   ├── database.py              # SQLite schema, migrations, connection helper
│   ├── cogs/
│   │   ├── admin.py             # /admin — full server configuration
│   │   ├── panel.py             # Persistent control panel (all sections in one message)
│   │   ├── events.py            # /events — scheduled events, board, reminders
│   │   ├── competitions.py      # /competition — BotW/SotW, WOM integration, results loop
│   │   ├── polls.py             # /poll — button voting, auto-close
│   │   ├── applications.py      # Apply Now panel, 2-step modal, staff review
│   │   └── tickets.py           # Ticket panel, private channels, transcripts
│   ├── integrations/
│   │   ├── wom.py               # Wise Old Man API client
│   │   └── temple.py            # TempleOSRS API client
│   └── utils/
│       ├── checks.py            # is_mod() decorator + check_is_mod() helper
│       ├── embeds.py            # Shared embed builders and colour palette
│       ├── containers.py        # Components v2 LayoutView builders
│       └── wiki.py              # OSRS wiki sprite URLs
├── data/
│   ├── bosses.json              # 63 bosses with WOM metric, wiki image, accent colour
│   └── skills.json              # 25 skills including Sailing
├── assets/
│   └── clan_logo.png            # Clan logo used as panel header thumbnail
├── .env                         # Secrets (gitignored)
└── requirements.txt
```

---

## Data persistence

All data is stored in a local SQLite database (`data/ggs.db` by default). The bot handles restarts gracefully — all persistent Discord views (panels, poll buttons, ticket controls, application review buttons) are re-registered on startup via `cog_load`. No data is lost when the bot restarts.

Use **Backup DB** in `/admin` to download a timestamped copy of the database at any time. For automated backups, a daily cron job copying the `.db` file to a safe location is recommended.

The database can be inspected while the bot is running using [DB Browser for SQLite](https://sqlitebrowser.org/) or any SQLite-compatible client (SQLite uses WAL mode which allows concurrent reads).

---

## Hosting

The bot runs in a Docker container on a Linux VM, managed with Docker Compose. It starts automatically on boot (`restart: unless-stopped`) and logs to stdout via `docker compose logs`.

```bash
# Start
docker compose up -d --build

# Logs
docker compose logs -f

# Stop
docker compose down

# Restart
docker compose restart
```

The SQLite database is persisted via a bind mount at `./data/ggs.db` so it survives container rebuilds.

---

## WOM integration notes

- **Read operations** (fetching competition standings, group info) require only `WOM_GROUP_ID`
- **Write operations** (creating and deleting competitions) require `WOM_VERIFICATION_CODE` — this is the group verification code found in your WOM group settings under the admin/security section
- If `WOM_VERIFICATION_CODE` is not set, the bot will still create local event records and post announcements, but no WOM competition will be created
