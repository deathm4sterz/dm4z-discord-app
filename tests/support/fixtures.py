"""Fixtures shared by the tests. Loaded as a plugin from tests/conftest.py."""
from __future__ import annotations

import pytest

from dm4z_bot.db.database import Database
from dm4z_bot.db.repos.audit import AuditRepo
from dm4z_bot.db.repos.guilds import GuildRepo
from dm4z_bot.db.repos.history import RatingHistoryRepo
from dm4z_bot.db.repos.links import LinkRepo
from dm4z_bot.db.repos.matches import MatchRepo
from dm4z_bot.db.repos.players import PlayerRepo
from dm4z_bot.db.repos.usage import UsageRepo
from dm4z_bot.games.registry import GameRegistry
from dm4z_bot.services.approvals import ApprovalService
from dm4z_bot.services.container import Services, build_services
from dm4z_bot.services.health import Health
from dm4z_bot.services.linking import LinkService
from dm4z_bot.services.profiles import ProfileService
from dm4z_bot.services.request_cards import RequestCards
from dm4z_bot.services.resolve import GameResolver
from dm4z_bot.services.settings import SettingsService
from dm4z_bot.services.tracker import MatchTracker
from tests.support.clock import FakeClock
from tests.support.fakes import FakeGame, FakeMessenger

# -- repositories -------------------------------------------------------------------


@pytest.fixture
def guilds(db: Database, clock: FakeClock) -> GuildRepo:
    return GuildRepo(db, clock)


@pytest.fixture
def players(db: Database, clock: FakeClock) -> PlayerRepo:
    return PlayerRepo(db, clock)


@pytest.fixture
def links(db: Database, clock: FakeClock) -> LinkRepo:
    return LinkRepo(db, clock)


@pytest.fixture
def matches(db: Database, clock: FakeClock) -> MatchRepo:
    return MatchRepo(db, clock)


@pytest.fixture
def history(db: Database, clock: FakeClock) -> RatingHistoryRepo:
    return RatingHistoryRepo(db, clock)


@pytest.fixture
def audit(db: Database, clock: FakeClock) -> AuditRepo:
    return AuditRepo(db, clock)


@pytest.fixture
def usage(db: Database, clock: FakeClock) -> UsageRepo:
    return UsageRepo(db, clock)


# -- games and Discord --------------------------------------------------------------


@pytest.fixture
def aoe2() -> FakeGame:
    """A game with name search and match data."""
    game = FakeGame("aoe2", "Age of Empires II")
    game.add_player("1001", "rookfall", rating=1432, wins=310, losses=290, last_played="2025-12-30T20:15:00")
    game.add_player("2002", "tallpine", rating=1210)
    game.add_player("3003", "rookery", rating=990)
    return game


@pytest.fixture
def cs2() -> FakeGame:
    """A game that is looked up by ID only and has no match data."""
    game = FakeGame("cs2", "Counter-Strike 2", has_matches=False, name_search=False)
    game.add_player("76561190000000001", "tallpine", rating=15250)
    return game


@pytest.fixture
def registry(aoe2: FakeGame, cs2: FakeGame) -> GameRegistry:
    return GameRegistry([aoe2, cs2])


@pytest.fixture
def messenger() -> FakeMessenger:
    return FakeMessenger()


# -- services -----------------------------------------------------------------------


@pytest.fixture
def health(clock: FakeClock) -> Health:
    return Health(clock)


@pytest.fixture
def profiles(
    players: PlayerRepo, history: RatingHistoryRepo, registry: GameRegistry, health: Health, clock: FakeClock
) -> ProfileService:
    return ProfileService(players, history, registry, health, clock)


@pytest.fixture
def cards(
    links: LinkRepo, players: PlayerRepo, audit: AuditRepo, registry: GameRegistry, clock: FakeClock
) -> RequestCards:
    return RequestCards(links, players, audit, registry, clock)


@pytest.fixture
def linking(
    db: Database,
    guilds: GuildRepo,
    players: PlayerRepo,
    links: LinkRepo,
    audit: AuditRepo,
    profiles: ProfileService,
    cards: RequestCards,
    messenger: FakeMessenger,
    registry: GameRegistry,
    clock: FakeClock,
) -> LinkService:
    return LinkService(db, guilds, players, links, audit, profiles, cards, messenger, registry, clock)


@pytest.fixture
def approvals(
    guilds: GuildRepo,
    links: LinkRepo,
    audit: AuditRepo,
    cards: RequestCards,
    messenger: FakeMessenger,
    clock: FakeClock,
) -> ApprovalService:
    return ApprovalService(guilds, links, audit, cards, messenger, clock)


@pytest.fixture
def tracker(
    matches: MatchRepo,
    links: LinkRepo,
    players: PlayerRepo,
    registry: GameRegistry,
    messenger: FakeMessenger,
    health: Health,
    clock: FakeClock,
) -> MatchTracker:
    return MatchTracker(matches, links, players, registry, messenger, health, clock)


@pytest.fixture
def resolver(guilds: GuildRepo, registry: GameRegistry) -> GameResolver:
    return GameResolver(guilds, registry)


@pytest.fixture
def settings_service(
    guilds: GuildRepo,
    links: LinkRepo,
    audit: AuditRepo,
    messenger: FakeMessenger,
    registry: GameRegistry,
    health: Health,
    tracker: MatchTracker,
) -> SettingsService:
    return SettingsService(guilds, links, audit, messenger, registry, health, tracker)


@pytest.fixture
def services(db: Database, registry: GameRegistry, messenger: FakeMessenger, clock: FakeClock) -> Services:
    """Everything wired together the way the running bot has it, over the fakes."""
    return build_services(db, registry, messenger, clock)
