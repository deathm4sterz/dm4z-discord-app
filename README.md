# dm4z-discord-app

[![codecov](https://codecov.io/gh/deathm4sterz/dm4z-discord-app/branch/main/graph/badge.svg)](https://codecov.io/gh/deathm4sterz/dm4z-discord-app)

A Discord bot for game communities, written in Python with `py-cord`. Members link their game accounts, and the server gets profile cards, a leaderboard and live match posts built from those links.

| Game | Linking and profiles | Leaderboard | Match posts |
|---|---|---|---|
| Age of Empires II | Yes | Yes | Yes |
| Counter-Strike 2 | Yes, with a Leetify API key | Yes | No |

Counter-Strike 2 is offered only when `LEETIFY_API_KEY` is set.

## Commands

Every command is a slash command and works only inside a server.

### Members

| Command | What it does |
|---|---|
| `/link [game] [player]` | Link a game account. Searches by name where the game allows it and asks for confirmation. |
| `/accounts` | Your links: status in this server, match posts, change account, unlink. |
| `/profile [member] [game] [player]` | Stats card for you, a member, or any player by name or ID. |
| `/leaderboard [game] [mode]` | The server's linked members ranked by rating, in pages of ten. |
| `/live [game]` | Matches the server's members are playing right now. |
| `/match_info <link or id>` | Join, spectate and analysis buttons for an AoE2 match. |
| `/age [user]` | Creation date of a Discord account. |
| `/help` | The commands you may use. |
| Right-click a member, Apps, **Game profile** | The member's stats card, shown only to you. |

The bot also answers a pasted `aoe2de://` lobby link with the same buttons as `/match_info`, because Discord does not make such links clickable.

### Moderators and admins

| Command | Default permission | What it does |
|---|---|---|
| `/requests` | Manage Roles | Link requests that are waiting, one card at a time, with Approve and Deny. |
| `/links [member] [game] [status]` | Manage Roles | Every link in the server. Pick one to switch its match posts off or remove it from the server. |
| `/setup` | Manage Server | Settings panel: games and channels, match posts, moderation, status. |

Each link request is also posted as a card in the mod channel. Its buttons keep working after a restart.

## How it works

- **Setup:** an admin runs `/setup`, picks a channel for each game and a mod channel. The bot posts a panel with a "Link account" button in each game channel.
- **Linking:** a link belongs to the member and is used per server. With approval switched on, it waits for a moderator. The member is told the decision by DM.
- **Profiles:** stored profiles are refreshed in the background. A run starts every 5 minutes and takes up to 50 players whose profile is older than 30 minutes.
- **Match posts:** the bot listens to the AoE2 match feed for members who switched match posts on. Each match gets one post per server, which is replaced by the result when the match ends. A restart or a feed outage does not produce duplicate posts.
- **Alerts:** the mod channel hears about a match feed that has been down for five minutes, about setup problems once a day, and about requests that have waited more than a day.

## Requirements

- Python 3.13
- Poetry
- A Discord application with the **Server Members** and **Message Content** intents enabled
- In each game channel and the mod channel: View Channel, Send Messages and Embed Links. The bot pins its panel where it is allowed to pin messages.

## Configuration

| Variable | CLI option | Default | Meaning |
|---|---|---|---|
| `DISCORD_TOKEN` | `--discord-token` | required | Bot token |
| `LOG_LEVEL` | `--log-level` | `INFO` | Log level |
| `DATABASE_PATH` | `--database-path` | `dm4z_bot.db` | SQLite database file |
| `LEETIFY_API_KEY` | `--leetify-api-key` | none | Enables Counter-Strike 2 |

A CLI option wins over the environment. A `.env` file in the project root is read on start.

## Running

```bash
poetry install --with dev
poetry run python -m dm4z_bot.app
```

With Docker:

```bash
docker compose up --build
```

The image runs as a non-root user (`botuser`, user ID 1000) and keeps the database in the `/app/data` volume.

If you mount a folder from the host for the database instead, that user must be able to create files in it. The bot stops with `Cannot open the database file` and the reason when it cannot. On the host:

```bash
sudo chown -R 1000:1000 path/to/the/folder
```

On start the bot upgrades its database, registers its commands with Discord and resumes the match feeds. Use a separate bot token and a separate database file for testing, because both are changed on start.

### Upgrading from 0.x

Version 1.0.0 is a rewrite with a new database schema and a new command list.

1. Take a copy of the database and run the dry run on it. It opens the file read-only and prints row counts and conflicts:

   ```bash
   poetry run python -m dm4z_bot.db.legacy_report path/to/copy.db
   ```

2. Stop the old bot and start the new one with the same database file. It writes `<database>.v3.bak` beside the database before it upgrades the file, and does not upgrade if it cannot write that copy.
3. Run `/setup` in each server and clear the problems it lists.

Rolling back means starting the old image with the `.v3.bak` file. Links and settings made after the upgrade are lost, so decide within the first day.

## Development

```bash
poetry run ruff check .
poetry run pytest
```

Without Poetry on the path, use the virtualenv directly, for example `.venv/Scripts/python.exe -m pytest` on Windows.

- `ruff check` must report `All checks passed!`.
- `pytest` fails below 100% line and branch coverage of `src/`.
- CI runs both and uploads coverage to Codecov.

## Project layout

```text
src/dm4z_bot/
  app.py        bot class and wiring; entry point
  config.py     settings from environment and CLI
  core/         models, clock and rules with no I/O
  db/           connection, migrations and repositories (the only SQL)
  games/        adapter interface, registry and shared HTTP client
    aoe2/       aoe2companion client, parser, cards, live match feed
    cs2/        Leetify client, parser, cards
  services/     use cases: linking, approvals, profiles, leaderboard,
                match tracking, match feeds, settings, health
  ui/           screens, cards and the Discord side of the Messenger
  cogs/         commands, Discord events and schedules
tests/          mirrors src/; shared fakes live in tests/support/
scripts/        systemd timer that uploads the database to a Discord webhook
```

A new game needs one package under `games/` that implements the adapter interface in `games/base.py`, and one line in `build_registry` in `app.py`.

## Planned

`/teams`, `/compare`, `/follow`, linking on a member's behalf, the weekly leaderboard post and rank roles are not built yet.
