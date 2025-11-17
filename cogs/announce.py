# cogs/announce.py
from __future__ import annotations

import logging
from typing import Iterable

import discord
from discord import app_commands
from discord.ext import commands

from core.config import GUILD_OBJ, ADMIN_ROLE_ID, THEME_COLOR

log = logging.getLogger("grandrp-bot")
MAX_MESSAGE_LEN = 2000  # Discord Hardlimit


def is_admin(member: discord.Member) -> bool:
    """Erlaubt Zugriff, wenn Mitglied Admin-Recht ODER Admin-Rolle hat."""
    try:
        if member.guild_permissions.administrator:
            return True
    except Exception:
        pass
    return any(getattr(r, "id", None) == ADMIN_ROLE_ID for r in getattr(member, "roles", ()))


def split_message(text: str, limit: int = MAX_MESSAGE_LEN) -> Iterable[str]:
    """Teilt Text in <= limit große Stücke auf, bevorzugt an Zeilenumbrüchen."""
    text = text.strip()
    if len(text) <= limit:
        yield text
        return
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n\n", 0, limit)
        if cut < 0:
            cut = rest.rfind("\n", 0, limit)
        if cut < 0:
            cut = limit
        chunk = rest[:cut].rstrip()
        if chunk:
            yield chunk
        rest = rest[cut:].lstrip()
    if rest:
        yield rest


class AnnounceCog(commands.Cog):
    """/announce: Sende eine Ankündigung in einen gewählten Channel/Thread."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="announce", description="Sende eine Ankündigung in einen Channel.")
    @app_commands.describe(
        channel="Ziel-Channel oder Thread",
        text="Nachricht, wird ggf. auf mehrere Nachrichten aufgeteilt",
        silent="@everyone/@here stummschalten (empfohlen)"
    )
    async def announce(
        self,
        itx: discord.Interaction,
        channel: discord.abc.GuildChannel = app_commands.Param(
            name="channel",
            channel_types=[
                discord.ChannelType.text,
                discord.ChannelType.public_thread,
                discord.ChannelType.private_thread,
                discord.ChannelType.news,
            ],
        ),
        text: str = "",
        silent: bool = True,
    ):
        # Berechtigung
        if not isinstance(itx.user, discord.Member) or not is_admin(itx.user):
            await itx.response.send_message("⛔ Dir fehlt die Berechtigung für /announce.", ephemeral=True)
            return

        # Ziel
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            target: discord.abc.Messageable = channel
        elif isinstance(channel, discord.ForumChannel):
            await itx.response.send_message("❌ In Foren kann nicht direkt gepostet werden. Bitte Thread auswählen.", ephemeral=True)
            return
        else:
            await itx.response.send_message("❌ Nicht unterstützter Kanaltyp.", ephemeral=True)
            return

        if not text.strip():
            await itx.response.send_message("❌ Bitte einen Text angeben.", ephemeral=True)
            return

        # @everyone/@here entschärfen
        content = text
        if silent:
            content = content.replace("@everyone", "@\u200beveryone").replace("@here", "@\u200bhere")

        await itx.response.defer(ephemeral=True)
        sent_count = 0
        try:
            for part in split_message(content):
                await target.send(
                    part,
                    allowed_mentions=discord.AllowedMentions.none() if silent else discord.AllowedMentions.all()
                )
                sent_count += 1
        except discord.Forbidden:
            await itx.followup.send("❌ Mir fehlen Rechte, um in diesem Channel zu schreiben.", ephemeral=True)
            return
        except Exception as e:
            log.exception("announce failed: %s", e)
            await itx.followup.send(f"❌ Fehler beim Senden: `{type(e).__name__}`", ephemeral=True)
            return

        try:
            ch_mention = channel.mention if hasattr(channel, "mention") else f"#{getattr(channel, 'name', 'channel')}"
            emb = discord.Embed(
                title="✅ Ankündigung gesendet",
                description=f"In {ch_mention}\nNachrichten: **{sent_count}**",
                color=THEME_COLOR or 0x2ecc71,
            )
            await itx.followup.send(embed=emb, ephemeral=True)
        except Exception:
            await itx.followup.send(f"✅ Gesendet ({sent_count} Nachrichten).", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AnnounceCog(bot))
