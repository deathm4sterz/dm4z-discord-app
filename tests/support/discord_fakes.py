"""Stand-ins for the parts of Discord that the bot's screens and commands touch."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import discord

JOINED_AT = datetime(2024, 5, 1, 9, 0, tzinfo=UTC)


def http_error(status: int = 403) -> discord.HTTPException:
    """The error Discord's API raises when it refuses a request."""
    return discord.HTTPException(SimpleNamespace(status=status, reason="refused"), "refused")


@dataclass
class Shown:
    """One thing an interaction put in front of the member."""

    how: str  # "send", "edit", "edit_original" or "modal"
    content: str | None = None
    embed: discord.Embed | None = None
    embeds: list[discord.Embed] = field(default_factory=list)
    view: discord.ui.View | None = None
    ephemeral: bool | None = None  # only known for a new message
    modal: discord.ui.Modal | None = None
    allowed_mentions: discord.AllowedMentions | None = None

    @property
    def text(self) -> str:
        """Everything readable on the screen, for loose assertions."""
        parts = [self.content or ""]
        for embed in [self.embed, *self.embeds]:
            if embed is not None:
                parts += [embed.title or "", embed.description or ""]
                parts += [f"{item.name}\n{item.value}" for item in embed.fields]
                parts.append(embed.footer.text if embed.footer else "")
        return "\n".join(part for part in parts if part)


class FakeResponse:
    def __init__(self, interaction: FakeInteraction) -> None:
        self._interaction = interaction
        self.deferred: dict[str, bool] | None = None
        self._done = False

    def is_done(self) -> bool:
        return self._done

    def _finish(self) -> None:
        if self._done:
            raise AssertionError("the interaction was answered twice")
        self._done = True

    async def defer(self, *, ephemeral: bool = False, invisible: bool = True) -> None:
        self._finish()
        self.deferred = {"ephemeral": ephemeral, "invisible": invisible}

    async def send_message(self, content: str | None = None, *, ephemeral: bool = False, **kwargs: Any) -> None:
        self._finish()
        self._interaction.record("send", content=content, ephemeral=ephemeral, **kwargs)

    async def edit_message(self, **kwargs: Any) -> None:
        self._finish()
        self._interaction.record("edit", **kwargs)

    async def send_modal(self, modal: discord.ui.Modal) -> None:
        self._finish()
        self._interaction.record("modal", modal=modal)


class FakeMember:
    def __init__(
        self,
        user_id: int = 100,
        *,
        permissions: discord.Permissions | None = None,
        role_ids: tuple[int, ...] = (),
        guild: FakeGuild | None = None,
    ) -> None:
        self.id = user_id
        self.guild_permissions = permissions or discord.Permissions.none()
        self.roles = [SimpleNamespace(id=role_id) for role_id in role_ids]
        self.joined_at = JOINED_AT
        self.guild = guild
        self.mention = f"<@{user_id}>"
        self.sent: list[str] = []
        self.dms_closed = False

    async def send(self, text: str) -> None:
        if self.dms_closed:
            raise http_error()
        self.sent.append(text)


class FakeInteraction:
    """One interaction: a command, a click on a control, or a submitted form."""

    def __init__(
        self,
        user: FakeMember | None = None,
        *,
        guild_id: int = 1,
        channel_id: int = 70,
        message: Any = None,
        data: dict[str, Any] | None = None,
        kind: discord.InteractionType = discord.InteractionType.application_command,
        guild: FakeGuild | None = None,
        view: discord.ui.View | None = None,
        fail_edits: bool = False,
    ) -> None:
        self.user = user or FakeMember()
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.message = message
        self.data = data
        self.type = kind
        self.guild = guild
        self.view = view
        self.response = FakeResponse(self)
        self.screens: list[Shown] = []
        self._fail_edits = fail_edits

    def record(self, how: str, **kwargs: Any) -> None:
        if kwargs.get("embeds") is None:
            kwargs.pop("embeds", None)
        self.screens.append(Shown(how, **kwargs))

    async def edit_original_response(self, **kwargs: Any) -> None:
        if not self.response.is_done():
            raise AssertionError("there is no response to edit yet")
        if self._fail_edits:
            raise http_error(404)
        self.record("edit_original", **kwargs)

    @property
    def last(self) -> Shown:
        return self.screens[-1]

    @property
    def modal(self) -> discord.ui.Modal:
        assert self.last.modal is not None, "the last step did not open a form"
        return self.last.modal


def message(*, private: bool = True, message_id: int = 555) -> SimpleNamespace:
    """The message a clicked control sits on."""
    return SimpleNamespace(id=message_id, flags=SimpleNamespace(ephemeral=private))


def control(view: discord.ui.View, label: str) -> discord.ui.Item:
    """The button with this label, or the pick list with this placeholder."""
    for child in view.children:
        if getattr(child, "label", None) == label or getattr(child, "placeholder", None) == label:
            return child
    names = [getattr(child, "label", None) or getattr(child, "placeholder", None) for child in view.children]
    raise AssertionError(f"no control named {label!r}; the view has {names}")


def labels(view: discord.ui.View | None) -> list[str]:
    """What the controls of a view say, in order."""
    if view is None:
        return []
    return [getattr(child, "label", None) or getattr(child, "placeholder", None) for child in view.children]


class Session:
    """One member using the bot in one channel of one server."""

    def __init__(
        self,
        user_id: int = 100,
        *,
        guild_id: int = 1,
        channel_id: int = 70,
        permissions: discord.Permissions | None = None,
        role_ids: tuple[int, ...] = (),
        guild: FakeGuild | None = None,
    ) -> None:
        self.user = FakeMember(user_id, permissions=permissions, role_ids=role_ids, guild=guild)
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.guild = guild

    def _interaction(self, **kwargs: Any) -> FakeInteraction:
        return FakeInteraction(
            self.user, guild_id=self.guild_id, channel_id=self.channel_id, guild=self.guild, **kwargs
        )

    def command(self) -> FakeInteraction:
        """A slash command that was just sent."""
        return self._interaction()

    async def click(
        self,
        view: discord.ui.View | None,
        label: str,
        value: str | int | None = None,
        *,
        private: bool = True,
        message_id: int = 555,
    ) -> FakeInteraction:
        """Press a button, or choose `value` in a pick list, and return the interaction that produced."""
        assert view is not None, "there is nothing to click"
        item = control(view, label)
        assert not getattr(item, "disabled", False), f"{label!r} is disabled"
        interaction = self._interaction(
            message=message(private=private, message_id=message_id),
            data={"custom_id": item.custom_id, "values": [str(value)] if value is not None else []},
            kind=discord.InteractionType.component,
            view=view,
        )
        if await view.interaction_check(interaction):
            await item.callback(interaction)
        return interaction

    async def submit(self, modal: discord.ui.Modal, text: str | None, *, on: Any = None) -> FakeInteraction:
        """Submit a form with one text field. `on` is the message whose control opened the form."""
        modal.children[0].value = text
        interaction = self._interaction(message=on, kind=discord.InteractionType.modal_submit)
        await modal.callback(interaction)
        return interaction


# -- the bot's view of Discord, for the messenger -------------------------------------


class FakePartialMessage:
    def __init__(self, channel: FakeChannel, message_id: int) -> None:
        self._channel = channel
        self.id = message_id

    async def edit(self, **kwargs: Any) -> None:
        if self._channel.fail:
            raise http_error(404)
        self._channel.edits.append((self.id, kwargs))

    async def delete(self) -> None:
        if self._channel.fail:
            raise http_error(404)
        self._channel.deleted.append(self.id)


class FakeSentMessage:
    def __init__(self, channel: FakeChannel, message_id: int) -> None:
        self._channel = channel
        self.id = message_id

    async def pin(self) -> None:
        if self._channel.cannot_pin:
            raise http_error()
        self._channel.pinned.append(self.id)


class FakeChannel:
    def __init__(self, channel_id: int, *, permissions: discord.Permissions | None = None) -> None:
        self.id = channel_id
        self.permissions = permissions or discord.Permissions(
            view_channel=True, send_messages=True, embed_links=True
        )
        self.fail = False  # every request to this channel is refused
        self.cannot_pin = False
        self.sent: list[dict[str, Any]] = []
        self.edits: list[tuple[int, dict[str, Any]]] = []
        self.deleted: list[int] = []
        self.pinned: list[int] = []

    def permissions_for(self, member: Any) -> discord.Permissions:
        return self.permissions

    async def send(self, **kwargs: Any) -> FakeSentMessage:
        if self.fail:
            raise http_error()
        self.sent.append(kwargs)
        return FakeSentMessage(self, 7000 + len(self.sent))

    def get_partial_message(self, message_id: int) -> FakePartialMessage:
        return FakePartialMessage(self, message_id)


class FakeGuild:
    def __init__(
        self, guild_id: int = 1, name: str = "Rook & Co", *, system_channel: FakeChannel | None = None
    ) -> None:
        self.id = guild_id
        self.name = name
        self.me = SimpleNamespace(id=999)
        self.system_channel = system_channel
        self.channels: dict[int, FakeChannel] = {}
        self.members: dict[int, FakeMember] = {}

    def add_channel(self, channel: FakeChannel) -> FakeChannel:
        self.channels[channel.id] = channel
        return channel

    def add_member(self, member: FakeMember) -> FakeMember:
        member.guild = self
        self.members[member.id] = member
        return member

    def get_channel(self, channel_id: int) -> FakeChannel | None:
        return self.channels.get(channel_id)

    def get_member(self, user_id: int) -> FakeMember | None:
        return self.members.get(user_id)


class FakeBot:
    def __init__(self, *guilds: FakeGuild) -> None:
        self.guilds = list(guilds)
        self.users: dict[int, FakeMember] = {}  # users in the cache
        self.fetchable: dict[int, FakeMember] = {}  # users only Discord's API knows
        self.cogs: dict[str, Any] = {}
        self.services: Any = None
        self.app_emojis: list[Any] = []  # the application's own emojis
        self.emoji_fetches = 0
        self.emojis_fail = False

    def add_cog(self, cog: Any) -> None:
        self.cogs[type(cog).__name__] = cog

    def get_guild(self, guild_id: int) -> FakeGuild | None:
        return next((guild for guild in self.guilds if guild.id == guild_id), None)

    def get_channel(self, channel_id: int) -> FakeChannel | None:
        for guild in self.guilds:
            if channel_id in guild.channels:
                return guild.channels[channel_id]
        return None

    def get_user(self, user_id: int) -> FakeMember | None:
        return self.users.get(user_id)

    async def fetch_user(self, user_id: int) -> FakeMember:
        if user_id not in self.fetchable:
            raise http_error(404)
        return self.fetchable[user_id]

    async def fetch_emojis(self) -> list[Any]:
        self.emoji_fetches += 1
        if self.emojis_fail:
            raise http_error(500)
        return list(self.app_emojis)


class FakeContext:
    """What a slash command callback receives."""

    def __init__(self, interaction: FakeInteraction, *, command: str = "link") -> None:
        self.interaction = interaction
        self.author = interaction.user
        self.guild_id = interaction.guild_id
        self.command = SimpleNamespace(qualified_name=command)
        self.responses: list[dict[str, Any]] = []
        self.respond_fails = False

    async def respond(self, content: str | None = None, **kwargs: Any) -> None:
        if self.respond_fails:
            raise http_error()
        self.responses.append({"content": content, **kwargs})
