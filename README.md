# GGs Clan Bot

A Discord bot for the GGs OSRS clan. Manages events, Boss/Skill of the Week competitions, polls, announcements, clan applications, tickets, and a clan points leaderboard — all through a persistent button-based control panel.

---

## Features

### Control Panel
A single persistent message posted to a staff channel containing all management tools. Slash commands are entry points only; day-to-day use is entirely button and select-menu driven.

### Events
- Create clan events (bingo, tile race, XP gatherings, etc.) via a structured modal — title, overview, start/end times, and a free-form details section for tracked skills, rules, prizes, and participation info
- Discord Scheduled Events created natively alongside the announcement
- **Sign Up button** on every event announcement — members enter their RSN and expected playtime; clicking again shows their entry with Update / Withdraw options
- **30-day events board** — reposts to the bottom of the channel on every event change, so it always appears as the latest message

### Boss of the Week / Skill of the Week
- **Member vote** — opens in the polls channel every Thursday at 18:00 UTC with 3 bosses and 3 skills; one changeable vote each, closes Sunday 20:00 UTC
- **Staff preview** — the winner is posted to the review channel on Sunday with Approve / Amend / Cancel; whatever it shows is what runs if nobody responds
- **Fully automated** — every Monday at midnight UTC the bot creates the WOM competition and posts the announcement. With no votes it picks the least-recently-used boss or skill, alternating each week
- **Discord Scheduled Events** — competitions appear in the server Events tab and on the 30-day board automatically
- **Announcement lifecycle** — post reads "is coming up!" when created in advance, then automatically updates to "has started!" when the start time arrives
- **Manual override** — Pick BotW / Pick SotW shows a confirmation step with options to set custom dates, re-roll, or cancel; warns if the same item was used in the last 14 days
- **Automatic results** — standings fetched from WOM and posted when each competition ends; if WOM is down it retries every 30 minutes for two days, then alerts staff
- **Standings button** on announcements and the leaderboard — live top 10 plus your own position
- **Clues & Minigames** — staff can also run a Collection Log, Clue Scrolls, or Guardians of the Rift week from **Pick BotW** (never picked by the vote or rotation)
- **Participation thresholds** — minimum 30 kc (bosses), 10 kc (raids), or 100k XP (skills), 3 slots (collection log), 5 (clues), or 15 (Guardians of the Rift) required to qualify for leaderboard points
- **Pool management** — 67 bosses and 25 skills with least-recently-used rotation; individual items can be excluded per guild via `/pool exclude`
- WOM and TempleOSRS links included in all competition posts

### Polls
- Button-based voting with live result updates
- 2–4 options, optional closing time, mod-only close button
- Views are restored on bot restart so existing polls remain interactive

### Clan Points Leaderboard
- Points awarded automatically for BotW/SotW top 3 placements: 🥇 10 pts · 🥈 6 pts · 🥉 3 pts
- Manually award points for special events via the panel or `/points add`
- Leaderboard channel shows a static **How Points Are Earned** info card (posted once, never deleted) and a live leaderboard (top 25, reposts to bottom on every update)
- `/points add <rsn> <amount> [reason] [win]` — optionally counts as a win on the leaderboard
- `/points remove <id>` — remove an entry (autocomplete shows recent awards by RSN)
- `/points history [rsn]` — view recent awards for a player or the whole clan
- `/points refresh` — manually repost the leaderboard

### Members
- **RSN linking** — members are matched to the WOM group by approved application or server nickname, and can link themselves with **Link RSN** on the leaderboard; staff can link anyone from the control panel
- **My Points** — members see their own points, rank, and recent awards
- **Ranks Due** — staff list of members whose time in the clan (WOM join date) has earned a higher rank, with a Promote button for the Discord role
- **Inactive** — staff list of members with no WOM gains for 30/60/90/180+ days, with CSV download

### Group Finder
- **Create Group** panel in its own channel — pick an activity, time (`now`, `in 30m`, `20:00`, `tomorrow 8pm`), group size, and minimum
- Each group gets a card with **Join / Leave / Edit / Close**, its own thread, and a waitlist when full
- **Minimum members** — cancelled automatically 15 minutes before the start if too few have joined (groups starting sooner get 30 minutes to fill)
- **Calendar** — confirmed groups starting 2+ hours ahead are added to Discord events and the events board
- Raid groups can notify the matching learner and support roles, at most once every 3 hours per role
- Set up in `/admin` → **Group Finder**, including locking the channel to buttons and threads only

### Event Signups
- **Sign Up** button on event announcements collects RSN and expected playtime from members
- Mod access via `/signups list [event]` (shows count + first 20 entries) and `/signups export [event]` (CSV download)
- **Export Signups** button in the control panel downloads a CSV for the most recent event
- Both slash commands default to the most recent event if no event is specified; autocomplete available

### Announcements
- Post a formatted announcement to any channel (defaults to configured announcements channel, overridable per post)
- `/announce` for quick access without going through the panel

### Clan Coffer
- Public **Donate** button collects RSN, amount (supports shorthand like `5m`/`500k`), and a proof screenshot via DM-style modal flow
- Donation requests post to a private staff log channel (pinging the configured Mod/Admin roles) with **Approve**/**Deny** buttons; donors are DM'd the outcome (denials include a staff-written reason)
- Central in-game coffer balance is tracked and capped at 50M — staff and donors are notified when it's full, and donations are blocked until it's emptied
- **Empty Coffer** moves GP from the central coffer into the acting staff member's personal holdings ledger
- **Adjust My Holdings** lets staff reconcile their personal holdings with a signed delta (`+5m`/`-2.5m`) and a reason
- **Adjust Coffer Balance** lets staff correct the tracked central balance when GP enters/leaves the in-game coffer outside the bot's flows
- Staff coffer panel shows the live balance/cap progress bar and a per-staff holdings breakdown; both panels auto-refresh after relevant actions
- Every donation, approval/denial, empty, and adjustment is logged to the staff log channel with who/what/when

### Clan Applications
- Persistent panel in the applications channel with an **Apply Now** button
- Single modal with 5 questions: RS username, time zone, total level, PvM experience, events interest & how they heard about us
- Duplicate-pending check prevents double submissions
- Submitted applications appear in the staff review channel with all answers, submission stats, and role pings for the review team
- Staff review buttons: **Approve** (removes Non-Member role, grants Sapphire role, links their RSN, adds them to the WOM group, DMs acceptance message), **Deny** (confirmation step, DMs denial message), **Open Ticket** (creates a linked support ticket for the applicant)

### Tickets
- Panel with **Event Ticket** and **Support Ticket** select menu; resets after each submission so the next ticket can be opened immediately
- On selection, a modal prompts the user to describe their request
- Creates a private channel (`support-0001`, `event-0002`, etc.) with the user and all mod/admin roles
- Multiple tickets per user are supported; channel names are sequential per guild
- **Close** button makes the channel read-only for the user and posts staff controls (Transcript / Open / Delete)
- Transcript — full HTML export saved to the configured log channel
- Slash commands available inside ticket channels: `/ticket_close`, `/ticket_open`, `/ticket_rename`, `/ticket_add`, `/ticket_remove`, `/ticket_delete`
- All persistent views restored on bot restart

### Admin Panel (`/admin`)
| Section | What you configure |
|---|---|
| Channels | Events announcements, events board, announcements, polls, leaderboard |
| Roles | Mod, Admin, Non-Member (auto-assigned on join, removed on approval), Member/Sapphire (granted on approval) |
| Applications & Tickets | Applications panel channel, staff review channel, ticket panel channel, ticket transcripts channel, ticket channels category |
| Coffer | Donate channel (public), log channel (private staff review/transaction log), panel channel (staff coffer management panel) |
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
git clone https://github.com/daleric-xyz/ggs-bot
cd ggs-bot
python -m venv .venv
source .venv/bin/activate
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
- `Manage Events` — creates Discord Scheduled Events for competitions and events
- `Send Messages` + `Embed Links` + `Attach Files` — posts panels, announcements, transcripts
- `Read Message History` — generates ticket transcripts

The OAuth2 scope must include both `bot` and `applications.commands`.

### Running (Docker — recommended)

```bash
docker compose up -d --build
```

### Running (local)

```bash
python -m bot.main
```

---

## First-time configuration

1. Run the bot and invite it to your server
2. Use `/admin` to open the admin panel
3. **Roles** → set Mod, Admin, Non-Member, and Member/Sapphire roles
4. **Channels** → set events announcements, events board, announcements, and polls channels
5. **Applications & Tickets** → set all five channel/category fields
6. **Integrations** → set WOM and TempleOSRS group IDs if not already in `.env`
7. **Post Control Panel** → select the staff channel to post the management panel in
8. **Channels** → set the leaderboard channel, then click **Post Leaderboard** in the panel to initialise it
9. `/application_panel` → posts the Apply Now panel in the configured applications channel
10. `/ticket_panel` → posts the ticket select menu in the configured ticket channel
11. **Coffer** → set the donate, log, and panel channels, then run `/post_coffer_donate_panel` and `/post_coffer_panel` to post the public donate button and staff management panel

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
| `/event_cancel <event>` | Cancel an event (autocomplete) and remove its announcement, Discord event, and WOM competition |
| `/signups list [event]` | View signups for an event (defaults to most recent) |
| `/signups export [event]` | Download signups as a CSV file (defaults to most recent) |
| `/application_panel` | Post the clan application panel to the configured channel |
| `/ticket_panel` | Post the ticket panel to the configured channel |
| `/pool exclude <name>` | Exclude a boss or skill from the weekly rotation (autocomplete) |
| `/pool include <name>` | Re-add a boss or skill to the rotation |
| `/pool list` | Show all currently excluded bosses and skills |
| `/points add <rsn> <amount> [reason] [win]` | Award points to a player |
| `/points remove <id>` | Remove a point award entry (autocomplete) |
| `/points history [rsn]` | Show recent point awards |
| `/points refresh` | Manually repost the leaderboard |
| `/ticket_close` | Close the ticket in the current channel |
| `/ticket_open` | Reopen a closed ticket |
| `/ticket_rename <name>` | Rename the ticket channel |
| `/ticket_add <user>` | Add a user to the ticket |
| `/ticket_remove <user>` | Remove a user from the ticket |
| `/ticket_delete` | Delete the ticket channel (with confirmation) |
| `/post_coffer_donate_panel` | Post the public Donate to the Coffer panel to the configured donate channel |
| `/post_coffer_panel` | Post the staff coffer management panel to the configured panel channel |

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
│   │   ├── events.py            # /events — scheduled events, board, signups
│   │   ├── competitions.py      # /competition — BotW/SotW, WOM integration, results loop
│   │   ├── polls.py             # /poll — button voting, auto-close
│   │   ├── applications.py      # Apply Now panel, single modal, staff review, auto non-member role
│   │   ├── leaderboard.py       # Clan points leaderboard, auto-awards from competitions
│   │   ├── tickets.py           # Ticket panel, private channels, transcripts
│   │   ├── coffer.py            # Clan coffer — donations, staff holdings, transaction log
│   │   ├── comp_vote.py         # Weekly member vote for the next competition
│   │   ├── lfg.py               # Group finder — cards, threads, waitlists, calendar
│   │   ├── members.py           # RSN linking, standings, points, ranks due, inactivity
│   │   └── maintenance.py       # Nightly database backup
│   ├── integrations/
│   │   ├── wom.py               # Wise Old Man API client
│   │   └── temple.py            # TempleOSRS API client
│   └── utils/
│       ├── checks.py            # is_mod() decorator + check_is_mod() helper
│       ├── embeds.py            # Shared embed builders and colour palette
│       ├── containers.py        # Components v2 LayoutView builders
│       ├── backup.py            # SQLite snapshots
│       ├── when.py              # Parses casual start times ("tomorrow 8pm")
│       ├── rsn.py               # RSN ↔ Discord link helpers
│       ├── coffer.py            # GP amount parsing/formatting helpers (e.g. "5m" → 5,000,000)
│       └── wiki.py              # OSRS wiki sprite URLs
├── data/
│   ├── bosses.json              # 67 bosses with WOM metric, wiki image, accent colour
│   └── skills.json              # 25 skills including Sailing
├── assets/
│   └── clan_logo.png            # Clan logo used as panel header thumbnail
├── .env                         # Secrets (gitignored)
└── requirements.txt
```

---

## Data persistence

All data is stored in a local SQLite database (`data/ggs.db` by default). The bot handles restarts gracefully — all persistent Discord views (panels, poll buttons, ticket controls, application review buttons) are re-registered on startup via `cog_load`. No data is lost when the bot restarts.

A verified snapshot is saved to `data/backups/` every night at 04:00 UTC, keeping the last 14. These sit on the same disk as the bot, so keep an off-machine copy too.

Use **Backup DB** in `/admin` to download a timestamped copy of the database at any time.

The database can be inspected while the bot is running using [DB Browser for SQLite](https://sqlitebrowser.org/) or any SQLite-compatible client (open it read-only to avoid locking the bot out).

---

## Hosting

The bot runs in a Docker container on a Linux VM, managed with Docker Compose. It starts automatically on boot (`restart: unless-stopped`) and logs to stdout via `docker compose logs`.

```bash
# Start / rebuild after code changes
docker compose up -d --build

# Live logs
docker compose logs -f

# Restart
docker compose restart

# Stop
docker compose down
```

Logs are capped at 3 × 10 MB files and rotate automatically.

The SQLite database is persisted via a bind mount at `./data/ggs.db` so it survives container rebuilds.

---

## WOM integration notes

- **Read operations** (fetching competition standings, group info) require only `WOM_GROUP_ID`
- **Write operations** (creating and deleting competitions) require `WOM_VERIFICATION_CODE` — this is the group verification code found in your WOM group settings under the admin/security section
- If `WOM_VERIFICATION_CODE` is not set, the bot will still create local event records and post announcements, but no WOM competition will be created
