# Agent Guidelines for dm4z-discord-app

AI agent guidelines for this multi-game Discord bot (Age of Empires II and Counter-Strike 2).

## Pre-Commit Testing Protocol

**CRITICAL**: Always run the complete linter and test suite before committing.

```bash
# Required commands (both must pass)
poetry run ruff check .      # Must show "All checks passed!"
poetry run pytest            # Must show 100% coverage
```

**Alternative (virtualenv, Windows):**
```bash
.venv/Scripts/python.exe -m ruff check .
.venv/Scripts/python.exe -m pytest -q
```

**Error Handling:** Fix linting/test failures or prompt user with exact errors for domain-specific issues.

## Project Architecture

```text
src/dm4z_bot/
  app.py        bot class and wiring; entry point (python -m dm4z_bot.app)
  config.py     settings from environment and CLI
  core/         models, clock and rules with no I/O
  db/           connection, migrations, repositories
  games/        adapter interface (base.py), registry, shared HTTP client
    aoe2/ cs2/  one package per game: client, parse, render, adapter
  services/     use cases; container.py builds and wires them
  ui/           screens, cards, and the Discord implementation of Messenger
  cogs/         members.py, staff.py, extras.py (commands),
                lifecycle.py (Discord events), jobs.py (schedules)
```

**Layer rules (keep these, they are what makes the code testable):**
- **Cogs and views** hold no SQL and no HTTP calls. They call services.
- **Services** take IDs and typed values. They reach Discord only through the `Messenger` protocol (`services/messenger.py`), whose methods say what should happen, not how. Services never build embeds or buttons.
- **Repositories** (`db/repos/`) are the only code that writes SQL. Each returns frozen dataclasses.
- **Adapters** (`games/<game>/`) are the only code that knows a game API's field names. Nothing outside `games/` names a specific game, except `build_registry` in `app.py`.
- **Time** comes from the injected `Clock`. Never call `datetime.now()` in services or repositories.

## Python Standards

```python
from __future__ import annotations  # Always first import
# Type hints: int | None (not Optional[int])
# Dataclasses: @dataclass(frozen=True) for immutable data
# Async: All Discord interactions must be async
```

## Discord Bot Patterns

```python
# Command setup pattern
class MemberCommands(discord.Cog):
    def __init__(self, bot: discord.Bot, services: Services) -> None:
        self.bot = bot
        self.services = services

    @discord.slash_command(description="Your linked game accounts and their settings", contexts=GUILD_ONLY)
    async def accounts(self, ctx: discord.ApplicationContext) -> None:
        await show_accounts(self.services, ctx.interaction)

def setup(bot: discord.Bot) -> None:
    bot.add_cog(MemberCommands(bot, services_of(bot)))
```

**Key Patterns:**
- Slash commands only, limited to servers with `contexts=GUILD_ONLY`.
- A command body is one call into `ui/`. The screen function answers the interaction.
- Private screens use `screen()` and `Menu` from `ui/base.py`. A `Menu` belongs to one member and expires after 14 minutes.
- Buttons that must survive a restart (request cards, channel panels) subclass `PermanentView`, use fixed custom IDs and are registered in `App.prepare`.
- Call `defer_screen()` before a slow step such as a game API call.
- The bot never pings: `allowed_mentions` is empty by default. Keep it that way.
- Names that come from a game API go through `safe_text` (`games/text.py`) before they reach a message.
- Scheduled work lives in `cogs/jobs.py`. A job body catches its own exceptions, because a `tasks.loop` stops for good when its coroutine raises.
- Module-level loggers: `logger = logging.getLogger(__name__)`

## Testing Requirements

- **100% Coverage**: Mandatory, line and branch, no exceptions
- **Async Tests**: `asyncio_mode = "auto"`; an `async def test_...` needs no marker
- **Test Structure**: Mirror source in `tests/` (`tests/test_services/`, `tests/test_ui/`, ...)
- **Fakes**: in `tests/support/`. `FakeMessenger` and `FakeGame` (`fakes.py`), `FakeClock` (`clock.py`), `FakeUpstream` for HTTP (`http.py`), `Session`, `FakeInteraction`, `FakeBot` (`discord_fakes.py`)
- **Fixtures**: `tests/support/fixtures.py` provides the repositories and services on an in-memory database (`db`)
- **Screens**: drive them with `Session(...).command()` and `.click(view, label)`, the way one member would
- **Commands**: call the callback directly, for example `MemberCommands.accounts.callback(cog, ctx)`
- **Jobs**: call one tick directly. No real sleeping; advance the `FakeClock`
- **Game data**: made-up players in the shapes of the real APIs (`aoe2_data.py`, `cs2_data.py`). Never commit real player data.

## Database

- SQLite through `db/database.py`. The bot upgrades its own database on start.
- A schema change is a new migration in `db/migrations/`, added to `MIGRATIONS`. Each runs in one transaction. Never edit a migration that has shipped.
- Timestamps are stored through `db/timefmt.py` (`to_db`, `from_db`).

## Environment & Configuration

```python
# Required: DISCORD_TOKEN
# Optional: LOG_LEVEL (INFO), DATABASE_PATH (dm4z_bot.db), LEETIFY_API_KEY (enables CS2)
# Pattern: load_settings() → frozen dataclass; CLI options win over the environment
# Errors: raise RuntimeError for missing required vars
```

The Discord application needs the Server Members and Message Content intents.

## API Integration

```python
# HTTP: ApiClient in games/http.py (pooled httpx.AsyncClient, pacing, retries, 10s timeout)
# Errors: UpstreamNotFound, UpstreamRejected, UpstreamUnavailable; SchemaError for unexpected shapes
# Headers: DEFAULT_USER_AGENT is set by ApiClient
# Storage: trim a response to what the cards show before storing it
```

## Error Handling

```python
# User messages: "❌ ..." (friendly, no internals)
# Internal: logger.error()/logger.exception() with the actual exception
# Expected outcomes (already linked, request gone, feed down) are return values, not exceptions
# Chaining: raise Exception(...) from e
```

## Docker Standards

- Multi-stage build (Poetry export → Alpine runtime)
- Non-root user (`botuser`)
- Environment: `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`
- Entry: `python -m dm4z_bot.app` from `/app/src`

## Development Workflow

- **CI Pipeline**: Lint → Test → Coverage → Docker
- **Coverage**: Automatic Codecov upload
- **Registry**: `ghcr.io` for Docker images
- **Versioning**: Semantic in `pyproject.toml`
- **Dependencies**: Poetry + Dependabot

## Security

- **Tokens**: Environment only, never commit
- **Validation**: All user inputs (match IDs, names, account IDs)
- **Docker**: Non-root containers
- **APIs**: Timeout all external calls
- **Test bots**: starting the bot replaces the application's command list and upgrades the database file, so never test with the production token or database

## Quick Reference

**Tech Stack:** Python 3.13 + py-cord + httpx + websockets + aiosqlite + Poetry  
**Commands:** `/link`, `/accounts`, `/profile`, `/leaderboard`, `/live`, `/match_info`, `/age`, `/help`, `/requests`, `/links`, `/setup`, and the "Game profile" right-click entry  
**APIs:** aoe2companion (HTTP and WebSocket), aoe2insights, Leetify, Steam community  
**Coverage:** 100% line and branch, required via pytest-cov  
**Linting:** ruff (line-length=120, target=py312)
