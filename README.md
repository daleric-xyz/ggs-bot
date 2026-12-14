# GGs Clan Bot

A Discord bot for running an Old School RuneScape clan. Almost everything happens through buttons and menus rather than slash commands.

It was built for one clan, Gielinor Guardians (GGs), but the clan-specific parts live in a config file, so another clan can run its own copy. See [Using it for another clan](#using-it-for-another-clan).

## What it does

- **Competitions** – weekly Boss/Skill of the Week on Wise Old Man (WOM). Members vote, staff approve, and the bot starts it, posts the results, and awards points.
- **Events** – announcements with sign-ups, Discord calendar entries, and a 30-day events board.
- **Group finder** – members create groups for raids and bosses, each with its own thread, a waitlist, and automatic cancelling if too few join.
- **Points leaderboard** – awarded automatically from competitions, or by hand.
- **Members** – links Discord accounts to in-game names, and shows staff who is due a rank or has gone inactive.
- **Applications and tickets** – private channels, staff review, and transcripts.
- **Clan coffer** – donation requests with proof, staff approval, and a log.
- **Polls, announcements, and info panels** – ranks, rules, and self-assigned roles.

## Setup

You need Docker and a [Discord bot](https://discord.com/developers/applications) with the **Server Members** and **Message Content** intents turned on.

1. Get the code and create your config files:
   ```bash
   git clone https://github.com/daleric-xyz/ggs-bot
   cd ggs-bot
   cp .env.example .env
   cp clan.example.json data/clan.json
   ```
2. Fill in `.env`:

   | Setting | What it is |
   |---|---|
   | `DISCORD_TOKEN` | Your bot's token |
   | `TEST_GUILD_ID` | Your server's ID, so commands appear straight away |
   | `WOM_GROUP_ID` | Your WOM group number |
   | `WOM_VERIFICATION_CODE` | WOM group code, needed to create competitions and add members |
   | `TEMPLE_GROUP_ID` | TempleOSRS group number (optional, for links) |

3. Edit `data/clan.json` (see below).
4. Invite the bot with the `bot` and `applications.commands` scopes, and these permissions: View Channels, Manage Channels, Manage Roles, Manage Events, Manage Messages, Manage Threads, Create Public Threads, Send Messages, Send Messages in Threads, Embed Links, Attach Files, Read Message History, Mention Everyone. Its role must sit above any role it hands out.
5. Start it: `docker compose up --build -d`
6. In Discord, run `/admin` to choose channels and roles, then **Post Control Panel**. Staff can do most things from that panel.

Run the same command after changing the code or config. View logs with `docker compose logs -f`.

## Using it for another clan

| What | Where |
|---|---|
| Clan name, ranks, self-assigned roles, group finder pings, rules | `data/clan.json` |
| Logo | Replace `assets/clan_logo.png` |
| Channels, staff roles, and member role | `/admin` in Discord |
| Bosses, skills, and other competition choices | `data/*.json` |

Every part of `clan.json` is optional, so you can delete what you don't want. To get a role ID, turn on Developer Mode in Discord and right-click the role.

These are still fixed in the code:

- The competition schedule: vote opens Thursday 18:00 UTC, preview Sunday 20:00, start Monday 00:00
- Points (10 / 6 / 3) and the minimum gains needed to earn them
- The application questions
- Panel wording, the 50M coffer limit, and the group finder's activity list

The bot is meant to serve one Discord server per copy.

## Data

Everything is stored in `data/ggs.db` (SQLite) and backed up nightly to `data/backups/`, keeping the last 14. Those backups are on the same disk, so keep a copy elsewhere too; **Backup DB** in `/admin` downloads one.

## Development

Code is in `bot/`: `cogs/` has one file per feature, `integrations/` has the WOM and TempleOSRS clients, and `utils/` has shared helpers. Check changes with `ruff check .` and `ruff format .`.
