from __future__ import annotations

from dataclasses import dataclass

from dm4z_bot.core.clock import Clock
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
from dm4z_bot.services.feeds import LiveFeeds
from dm4z_bot.services.health import Health
from dm4z_bot.services.leaderboard import LeaderboardService
from dm4z_bot.services.linking import LinkService
from dm4z_bot.services.messenger import Messenger
from dm4z_bot.services.profiles import ProfileService
from dm4z_bot.services.request_cards import RequestCards
from dm4z_bot.services.resolve import GameResolver
from dm4z_bot.services.settings import SettingsService
from dm4z_bot.services.tracker import MatchTracker


@dataclass(frozen=True)
class Services:
    """Everything the commands and screens work with, built once at startup."""

    clock: Clock
    registry: GameRegistry
    messenger: Messenger
    guilds: GuildRepo
    players: PlayerRepo
    links: LinkRepo
    audit: AuditRepo
    usage: UsageRepo
    health: Health
    resolver: GameResolver
    profiles: ProfileService
    linking: LinkService
    approvals: ApprovalService
    settings: SettingsService
    tracker: MatchTracker
    feeds: LiveFeeds
    leaderboard: LeaderboardService


def build_services(db: Database, registry: GameRegistry, messenger: Messenger, clock: Clock) -> Services:
    """Wire the repositories and services together. The only place that knows who needs what."""
    guilds = GuildRepo(db, clock)
    players = PlayerRepo(db, clock)
    links = LinkRepo(db, clock)
    audit = AuditRepo(db, clock)
    history = RatingHistoryRepo(db, clock)
    health = Health(clock)
    profiles = ProfileService(players, history, registry, health, clock)
    cards = RequestCards(links, players, audit, registry, clock)
    tracker = MatchTracker(MatchRepo(db, clock), links, players, registry, messenger, health, clock)
    return Services(
        clock=clock,
        registry=registry,
        messenger=messenger,
        guilds=guilds,
        players=players,
        links=links,
        audit=audit,
        usage=UsageRepo(db, clock),
        health=health,
        resolver=GameResolver(guilds, registry),
        profiles=profiles,
        linking=LinkService(db, guilds, players, links, audit, profiles, cards, messenger, registry, clock),
        approvals=ApprovalService(guilds, links, audit, cards, messenger, clock),
        settings=SettingsService(guilds, links, audit, messenger, registry, health, tracker),
        tracker=tracker,
        feeds=LiveFeeds(tracker, guilds, registry, messenger, health, clock),
        leaderboard=LeaderboardService(guilds, links, players),
    )
