# cogs/event_start.py
from __future__ import annotations

import logging
from datetime import datetime, timedelta, time as dt_time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from zoneinfo import ZoneInfo

# ⚙️ Core-Konfig
from core.config import GUILD_ID, ANNOUNCE_CHANNEL_ID, ADMIN_ROLE_ID

# Wir greifen auf bestehende Bausteine aus deinem Event-Register-Cog zu,
# damit View/DB/Scheduler weiter funktionieren.
# (Falls Modulname anders ist, bitte entsprechend anpassen.)
try:
    # Diese Symbole sind in deinem cogs/event_register.py definiert
    from cogs.event_register import (
        EventOccur, RegView, reg_embed, event_duration_min,
        ensure_voice_category, get_or_create_voice_channel, update_voice_acl_for_event,
        TZ as EVT_TZ, DB_PATH  # TZ, DB werden übernommen
    )
except Exception:
    # Fallback: minimale TZ, damit es nicht crasht (nur wenn Import fehlschlägt)
    EVT_TZ = ZoneInfo("Europe/Berlin")

import aiosqlite

log = logging.getLogger("grandrp-bot")
GUILD_OBJ = discord.Object(id=GUILD_ID)

# Mapping: kurze Auswahl → Event-ID + Name wie im Register-Cog
EVENT_KIND_MAP = {
    "famwar":        (1,  "Bizwar"),
    "state":         (14, "State Control"),
    "40er":          (12, "40er"),
    "50er":          (8,  "Kampf um die Rangfolge (50ger)"),
    "weinberge":     (2,  "Weinberge"),
    "waffenfabrik":  (13, "Waffenfabrik"),
    "gießerei":      (6,  "Gießerei"),
    "ekz":           (9,  "EKZ - Anmeldung"),
    "hotel":         (7,  "Übernahme des Hotels"),
    "rp-fabrik":     (3,  "RP Fabrik"),
    "cayo":          (4,  "Cayo Perico"),
    "flugzeugträger":(11, "Flugzeugträger"),
    # "hafen":       (5,  "Hafen / Werft"),   # optional
}

def _has_admin(member: discord.Member) -> bool:
    try:
        return any(r.id == int(ADMIN_ROLE_ID) for r in member.roles)
    except Exception:
        return False

def _parse_hhmm_to_dt(hhmm: str, now: datetime) -> Optional[datetime]:
    try:
        hh, mm = hhmm.strip().split(":")
        dt = datetime(now.year, now.month, now.day, int(hh), int(mm), tzinfo=EVT_TZ)
        if dt <= now:
            dt += timedelta(days=1)
        return dt
    except Exception:
        return None


class QuickStart(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="start", description="Schnellstart für ein Anmelde-Embed (Kind + Uhrzeit).")
    @app_commands.describe(
        kind="Eventtyp (z.B. famwar oder state)",
        time="Startzeit HH:MM (heute; wenn vorbei → morgen)"
    )
    @app_commands.choices(
        kind=[
            app_commands.Choice(name="FamWar (Bizwar)", value="famwar"),
            app_commands.Choice(name="State Control", value="state"),
            app_commands.Choice(name="40er", value="40er"),
            app_commands.Choice(name="50er", value="50er"),
            app_commands.Choice(name="Weinberge", value="weinberge"),
            app_commands.Choice(name="Waffenfabrik", value="waffenfabrik"),
            app_commands.Choice(name="Gießerei", value="gießerei"),
            app_commands.Choice(name="EKZ", value="ekz"),
            app_commands.Choice(name="Hotel", value="hotel"),
            app_commands.Choice(name="RP-Fabrik", value="rp-fabrik"),
            app_commands.Choice(name="Cayo Perico", value="cayo"),
            app_commands.Choice(name="Flugzeugträger", value="flugzeugträger"),
        ]
    )
    async def start(self, itx: discord.Interaction, kind: app_commands.Choice[str], time: str):
        # Rollencheck (nur Admin-Rolle darf /start)
        if not isinstance(itx.user, discord.Member) or not _has_admin(itx.user):
            return await itx.response.send_message("⛔ Dir fehlt die Admin-Rolle.", ephemeral=True)

        await itx.response.defer(ephemeral=True, thinking=True)

        # Zielkanal
        ch = itx.client.get_channel(int(ANNOUNCE_CHANNEL_ID))
        if not isinstance(ch, (discord.TextChannel, discord.Thread)):
            return await itx.followup.send("❌ ANNOUNCE_CHANNEL_ID ist ungültig.", ephemeral=True)

        # Eventtyp auflösen
        tup = EVENT_KIND_MAP.get(kind.value)
        if not tup:
            return await itx.followup.send("❌ Unbekannter Eventtyp.", ephemeral=True)
        event_id, event_name = tup

        # Zeit parsen
        now = datetime.now(EVT_TZ)
        start_dt = _parse_hhmm_to_dt(time, now)
        if start_dt is None:
            return await itx.followup.send("❌ Zeitformat bitte HH:MM (z.B. 19:05).", ephemeral=True)

        # EventOccur bauen (Dauer aus Event-Register übernehmen)
        try:
            dur = event_duration_min(event_id)  # aus event_register importiert
        except Exception:
            dur = 30

        ev = EventOccur(
            event_id=event_id,
            name=event_name,
            start=start_dt,
            max_slots=25,               # sinnvoller Default
            duration_min=int(dur),
        )

        # Voice vorbereiten + Gate initial (nutzt die Funktionen aus event_register)
        try:
            await ensure_voice_category(ch.guild)
            await get_or_create_voice_channel(ch.guild, ev)
            await update_voice_acl_for_event(ch.guild, ev.key)
        except Exception:
            pass  # Voice ist optional

        # Embed + View (RegView/DB-Flow kommt aus event_register)
        try:
            view = RegView(ev.key, ev, timeout=None)
            msg = await ch.send(embed=reg_embed(ev, [], closed=False), view=view)
        except Exception as e:
            log.exception("start: posting embed failed")
            return await itx.followup.send(f"❌ Fehler beim Senden des Embeds: {e}", ephemeral=True)

        # In posted_events hinterlegen → dein Scheduler schließt später automatisch
        try:
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "CREATE TABLE IF NOT EXISTS posted_events (event_key TEXT PRIMARY KEY, message_id INTEGER, channel_id INTEGER, closed INTEGER DEFAULT 0)"
                )
                await db.execute(
                    "INSERT OR REPLACE INTO posted_events(event_key,message_id,channel_id,closed) VALUES(?,?,?,0)",
                    (ev.key, msg.id, msg.channel.id)
                )
                await db.commit()
        except Exception as e:
            log.exception("start: persist posted_event failed")
            # trotzdem Erfolg zurückgeben, da Embed schon steht

        await itx.followup.send(f"✅ **{event_name}** gestartet für **{start_dt.strftime('%H:%M')}** → {msg.jump_url}", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(QuickStart(bot))
    log.info("🪝 geladen: cogs.event_start")
