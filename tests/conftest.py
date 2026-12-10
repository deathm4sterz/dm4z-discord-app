from __future__ import annotations

import pytest

from dm4z_bot.db.database import Database
from tests.support.clock import FakeClock

pytest_plugins = ["tests.support.fixtures"]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
async def db() -> Database:
    """The bot's database, in memory, at the latest schema version."""
    database = Database(":memory:")
    await database.connect()
    yield database
    await database.close()
