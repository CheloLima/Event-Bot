# cogs/event_register.py
from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime, timedelta, time as dt_time
from typing import Dict, List, Tuple, Optional

import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands, tasks

# === Project config ===
from core.config import (
    GUILD_OBJ,
    ANNOUNCE_CHANNEL_ID,
    ALLOWED_ROLE_ID,
    THEME_COLOR,
    FAM_LOGO_URL,
    TZ,                      # ZoneInfo aus config
    REG_LEAD_MINUTES,
    NEXT_EVENTS_COUNT,
    DB_PATH,
)

# =======================
# EVENT-DEFINITIONEN
# =======================
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
WEEKDAY_INDEX = {"Mo": 0, "Di": 1, "Mi": 2, "Do": 3, "Fr": 4, "Sa": 5, "So": 6}
INDEX_WEEKDAY = {v: k for k, v in WEEKDAY_INDEX.items()}

EVENT_DEFS: Dict[int, Dict] = {
    5: {  # Hafen / Werft – alle 3h ab 01:10 (jeweils :10)
        "name": "Hafen / Werft",
        "times": {d: [f"{h:02d}:10" for h in range(1, 24, 3)] for d in WEEKDAYS},
        "max": 0,
    },
    12: {  # 40er – jede Stunde :40
        "name": "40er",
        "times": {d: [f"{h:02d}:40" for h in range(24)] for d in WEEKDAYS},
        "max": 10,
    },
    8: {  # 50ger – 20:35
        "name": "Kampf um die Rangfolge (50ger)",
        "times": {d: ["20:35"] for d in WEEKDAYS},
        "max": 25,
    },
    1: {  # Bizwar – 19:05 & 01:05
        "name": "Bizwar",
        "times": {d: ["19:05", "01:05"] for d in WEEKDAYS},
        "max": 25,
    },
    9: {  # EKZ – 17:20
        "name": "EKZ - Anmeldung",
        "times": {d: ["17:20"] for d in WEEKDAYS},
        "max": 5,
    },
    2: {  # Weinberge – 20:15
        "name": "Weinberge",
        "times": {d: ["20:15"] for d in WEEKDAYS},
        "max": 25,
    },
    13: {  # Waffenfabrik – 03:20, 07:20, 10:20, 22:20
        "name": "Waffenfabrik",
        "times": {d: ["03:20", "07:20", "10:20", "22:20"] for d in WEEKDAYS},
        "max": 25,
    },
    3: {  # RP Fabrik – 10:30 / 16:30 / 22:30
        "name": "RP Fabrik",
        "times": {d: ["10:30", "16:30", "22:30"] for d in WEEKDAYS},
        "max": 25,
    },
    7: {  # Hotel – 02:20
        "name": "Übernahme des Hotels",
        "times": {d: ["02:20"] for d in WEEKDAYS},
        "max": 25,
    },
    6: {  # Gießerei – 14:20
        "name": "Gießerei",
        "times": {d: ["14:20"] for d in WEEKDAYS},
        "max": 25,
    },
    11: {  # Flugzeugträger – Di/Do/Sa 21:15
        "name": "Flugzeugträger",
        "times": {"Di": ["21:15"], "Do": ["21:15"], "Sa": ["21:15"]},
        "max": 40,
    },
    10: {  # G EVENT – Fr 20:05
        "name": "G EVENT",
        "times": {"Fr": ["20:05"]},
        "max": 25,
    },
    4: {  # Cayo Perico – täglich 17:35
        "name": "Cayo Perico",
        "times": {d: ["17:35"] for d in WEEKDAYS},
        "max": 25,
    },
}

# --- Event-Dauern (Minuten) ---
DURATION_DEFAULT_MIN = 30
EVENT_DURATION_MIN = {
    5: 30, 12: 15, 3: 30, 6: 30, 9: 10, 1: 30, 2: 30, 8: 30, 11: 30, 7: 30, 10: 30, 13: 30, 4: 30
}
def event_duration_min(event_id: int) -> int:
    return int(EVENT_DURATION_MIN.get(event_id, DURATION_DEFAULT_MIN))

# --- Anfahrt-Gelder (AUTO-AUSZAHLUNG bei Start) ---
ANFAHRT_BY_EVENT_ID = {
    1: 25000,    # Bizwar
    5: 20000,    # Hafen/Werft
    2: 40000,    # Weinberge
    7: 30000,    # Hotel
    12: 15000,   # 40er
    8: 25000,    # 50er
    6: 15000,    # Gießerei
    13: 30000,   # Waffenfabrik
    # Nicht gelistet => 0 (EKZ, RP Fabrik, Flugzeugträger, Cayo, G EVENT, etc.)
}

def anfahrt_amount_for_event(event_id: int) -> int:
    return int(ANFAHRT_BY_EVENT_ID.get(event_id, 0))

# =======================
# MODELLE
# =======================
@dataclass
class EventOccur:
    event_id: int
    name: str
    start: datetime
    max_slots: int
    duration_min: int

    @property
    def key(self) -> str:
        return f"{self.event_id}:{self.start.astimezone(TZ).isoformat(timespec='minutes')}"

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_min)

# =======================
# HILFSFUNKTIONEN
# =======================
def parse_hhmm(s: str) -> dt_time:
    hh, mm = s.split(":")
    return dt_time(int(hh), int(mm), tzinfo=TZ)

def next_occurrences(now: datetime, limit: int = 50) -> List[EventOccur]:
    out: List[EventOccur] = []
    horizon = now + timedelta(days=8)
    cur = now
    while cur <= horizon and len(out) < limit:
        wd_name = INDEX_WEEKDAY[cur.weekday()]
        for eid, edef in EVENT_DEFS.items():
            for hhmm in edef["times"].get(wd_name, []):
                t = parse_hhmm(hhmm)
                candidate = datetime(cur.year, cur.month, cur.day, t.hour, t.minute, tzinfo=TZ)
                if candidate < now - timedelta(minutes=1):
                    continue
                out.append(EventOccur(
                    event_id=eid,
                    name=edef["name"],
                    start=candidate,
                    max_slots=int(edef.get("max", 0)),
                    duration_min=event_duration_min(eid),
                ))
        cur += timedelta(days=1)
    out.sort(key=lambda e: e.start)
    return out[:limit]

def human_wd(dt: datetime) -> str:
    return INDEX_WEEKDAY[dt.weekday()]

def wd_full_de(short: str) -> str:
    mapping_de = {"Mo":"Montag","Di":"Dienstag","Mi":"Mittwoch","Do":"Donnerstag","Fr":"Freitag","Sa":"Samstag","So":"Sonntag"}
    return mapping_de.get(short, short)

def minutes_left(now: datetime, later: datetime) -> int:
    return int((later - now).total_seconds() // 60)

def parse_event_key(event_key: str) -> Tuple[Optional[int], Optional[datetime]]:
    try:
        eid_str, iso = event_key.split(":", 1)
        return int(eid_str), datetime.fromisoformat(iso)
    except Exception:
        return None, None

# =======================
# DB INIT (+ Marker gegen Doppelungen)
# =======================
async def db_init():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""CREATE TABLE IF NOT EXISTS posted_events (
            event_key TEXT PRIMARY KEY, message_id INTEGER, channel_id INTEGER, closed INTEGER DEFAULT 0
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS registrations (
            event_key TEXT, user_id INTEGER, UNIQUE(event_key,user_id)
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS next_board (
            id INTEGER PRIMARY KEY CHECK(id=1),
            channel_id INTEGER,
            message_id INTEGER
        )""")
        # Payouts (falls Payout-Cog die Tabelle noch nicht angelegt hat)
        await db.execute("""CREATE TABLE IF NOT EXISTS payouts (
            user_id INTEGER, amount INTEGER, reason TEXT, created_at TEXT
        )""")
        # Marker: wer hat für welches Event die Anfahrt schon gutgeschrieben bekommen?
        await db.execute("""CREATE TABLE IF NOT EXISTS anfahrt_awards (
            event_key TEXT, user_id INTEGER, PRIMARY KEY(event_key, user_id)
        )""")
        # früher gab's mal voice_rooms; hier nicht nötig -> falls vorhanden bleibt sie ungenutzt
        try:
            await db.execute("ALTER TABLE posted_events ADD COLUMN closed INTEGER DEFAULT 0")
        except Exception:
            pass
        await db.commit()

# =======================
# EMBEDS (Board & Ticket)
# =======================
def reg_embed(ev: EventOccur, registered: List[int], *, closed: bool = False) -> discord.Embed:
    now = datetime.now(TZ)
    mins_to_start = max(0, minutes_left(now, ev.start))
    start_str = ev.start.strftime("%H:%M")
    end_str = ev.end.strftime("%H:%M")
    wd = human_wd(ev.start)

    title = f"🎉 {ev.name}"
    if closed:
        title += " — Anmeldung geschlossen"

    emb = discord.Embed(title=title, color=THEME_COLOR)
    if FAM_LOGO_URL:
        emb.set_thumbnail(url=FAM_LOGO_URL)

    emb.add_field(name="🗓️ Start", value=f"{start_str} (⏳ {mins_to_start} min)" if not closed else start_str, inline=True)
    emb.add_field(name="⏱️ Ende (ca.)", value=end_str, inline=True)
    emb.add_field(name="📅 Wochentag", value=wd_full_de(wd), inline=True)

    max_str = "∞" if ev.max_slots == 0 else str(ev.max_slots)
    member_lines = "–" if not registered else "\n".join(f"• <@{uid}>" for uid in registered[:25])
    emb.add_field(name="👥 Teilnehmer", value=f"{len(registered)}/{max_str}\n{member_lines}", inline=False)

    emb.set_footer(text=now.strftime("heute um %H:%M Uhr"))
    return emb

async def _build_next_embed(now: datetime) -> discord.Embed:
    candidates = next_occurrences(now - timedelta(minutes=1), limit=100)
    events = [ev for ev in candidates if now < ev.end][:NEXT_EVENTS_COUNT]

    emb = discord.Embed(title="📅 Nächste Events", color=THEME_COLOR)
    if FAM_LOGO_URL:
        emb.set_thumbnail(url=FAM_LOGO_URL)

    if not events:
        emb.description = "Keine anstehenden Events."
        return emb

    for ev in events:
        start_str = ev.start.strftime("%H:%M")
        status = f"Anmeldung bis **{ev.start.strftime('%H:%M')}**" if now < ev.start else f"▶️ Läuft – endet ca. {ev.end.strftime('%H:%M')}"
        emb.add_field(name=f"{start_str} – {ev.name}", value=status, inline=False)
    return emb

async def refresh_next_board(bot: commands.Bot, channel: discord.abc.Messageable) -> None:
    now = datetime.now(TZ)
    emb = await _build_next_embed(now)

    msg: Optional[discord.Message] = None
    saved_id: Optional[int] = None
    async with aiosqlite.connect(DB_PATH) as db:
        row = await (await db.execute("SELECT message_id FROM next_board WHERE id=1")).fetchone()
        if row:
            saved_id = int(row[0])

    if saved_id:
        try:
            msg = await channel.fetch_message(saved_id)
        except Exception:
            msg = None

    if msg is None:
        try:
            pins = await channel.pins()
            candidates = [
                m for m in pins
                if m.author and bot.user and m.author.id == bot.user.id
                and m.embeds and m.embeds[0].title and "Nächste Events" in (m.embeds[0].title or "")
            ]
            if candidates:
                candidates.sort(key=lambda m: m.created_at, reverse=True)
                msg = candidates[0]
                for extra in candidates[1:]:
                    with contextlib.suppress(Exception):
                        await extra.unpin()
                        await extra.delete()
        except Exception:
            pass

    if msg is None:
        msg = await channel.send(embed=emb)
        with contextlib.suppress(Exception):
            await msg.pin()
    else:
        await msg.edit(embed=emb)

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO next_board(id, channel_id, message_id) VALUES(1, ?, ?)",
            (msg.channel.id, msg.id)
        )
        await db.commit()

# =======================
# UI VIEW (Buttons)
# =======================
class RegView(discord.ui.View):
    def __init__(self, event_key: str, ev: EventOccur, *, timeout: Optional[float] = None):
        super().__init__(timeout=timeout)
        self.event_key = event_key
        self.ev = ev

    def disabled_copy(self) -> "RegView":
        v = RegView(self.event_key, self.ev, timeout=None)
        for child in v.children:
            child.disabled = True
        return v

    async def _get_registered(self) -> List[int]:
        async with aiosqlite.connect(DB_PATH) as db:
            rows = await (await db.execute("SELECT user_id FROM registrations WHERE event_key=?", (self.event_key,))).fetchall()
        return [int(r[0]) for r in rows]

    async def _set_registered(self, user_id: int, on: bool) -> List[int]:
        async with aiosqlite.connect(DB_PATH) as db:
            if on:
                await db.execute("INSERT OR IGNORE INTO registrations(event_key,user_id) VALUES(?,?)", (self.event_key, user_id))
            else:
                await db.execute("DELETE FROM registrations WHERE event_key=? AND user_id=?", (self.event_key, user_id))
            await db.commit()
            rows = await (await db.execute("SELECT user_id FROM registrations WHERE event_key=?", (self.event_key,))).fetchall()
        return [int(r[0]) for r in rows]

    async def _refresh(self, message: discord.Message, *, closed: bool = False):
        registered = await self._get_registered()
        await message.edit(embed=reg_embed(self.ev, registered, closed=closed), view=(self.disabled_copy() if closed else self))

    @discord.ui.button(label="Anmelden", style=discord.ButtonStyle.success, emoji="✅")
    async def signup(self, itx: discord.Interaction, _: discord.ui.Button):
        if datetime.now(TZ) >= self.ev.start:
            await itx.response.send_message("⛔ Anmeldung geschlossen (Event gestartet).", ephemeral=True)
            with contextlib.suppress(Exception):
                await self._refresh(itx.message, closed=True)
            return

        registered = await self._get_registered()
        if self.ev.max_slots != 0 and len(registered) >= self.ev.max_slots and itx.user.id not in registered:
            await itx.response.send_message("❌ Es sind bereits alle Plätze belegt.", ephemeral=True)
            return

        await self._set_registered(itx.user.id, True)
        await itx.response.send_message(f"✅ Du bist **angemeldet** für **{self.ev.name}**.", ephemeral=True)
        await self._refresh(itx.message, closed=False)

    @discord.ui.button(label="Abmelden", style=discord.ButtonStyle.danger, emoji="🛑")
    async def signoff(self, itx: discord.Interaction, _: discord.ui.Button):
        if datetime.now(TZ) >= self.ev.start:
            await itx.response.send_message("ℹ️ Event läuft – Abmeldung hier geschlossen.", ephemeral=True)
            with contextlib.suppress(Exception):
                await self._refresh(itx.message, closed=True)
            return

        await self._set_registered(itx.user.id, False)
        await itx.response.send_message(f"ℹ️ Du bist **abgemeldet** von **{self.ev.name}**.", ephemeral=True)
        await self._refresh(itx.message, closed=False)

# =======================
# COG
# =======================
class EventRegisterCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---- Lifecycle ----
    async def cog_load(self) -> None:
        await db_init()
        if not self.scheduler.is_running():
            self.scheduler.start()
        # Board sicherstellen
        ch = self.bot.get_channel(ANNOUNCE_CHANNEL_ID)
        if isinstance(ch, (discord.TextChannel, discord.Thread)):
            await refresh_next_board(self.bot, ch)

    async def cog_unload(self) -> None:
        with contextlib.suppress(Exception):
            if self.scheduler.is_running():
                self.scheduler.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        ch = self.bot.get_channel(ANNOUNCE_CHANNEL_ID)
        if isinstance(ch, (discord.TextChannel, discord.Thread)):
            await refresh_next_board(self.bot, ch)

    # ---- Commands ----
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="next", description="Zeigt die nächsten Events")
    async def next_events(self, itx: discord.Interaction):
        emb = await _build_next_embed(datetime.now(TZ))
        await itx.response.send_message(embed=emb, ephemeral=True)

    # Autocomplete für manuellstart
    async def _ac_upcoming_events(self, _: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        now = datetime.now(TZ)
        occs = next_occurrences(now - timedelta(minutes=1), limit=200)
        occs = [ev for ev in occs if now < ev.end][:25]

        def label_for(ev: EventOccur) -> str:
            return f"{ev.name} – {ev.start.strftime('%a %d.%m. %H:%M')} (ID {ev.event_id})"

        if current:
            cur = current.lower()
            occs = [ev for ev in occs if cur in ev.name.lower() or cur in ev.start.strftime('%H:%M')]

        return [app_commands.Choice(name=label_for(ev), value=ev.key) for ev in occs[:20]]

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.autocomplete(event_key=_ac_upcoming_events)
    @app_commands.command(name="manuellstart", description="Anmelde-Embed manuell starten (nur für Leiter)")
    async def manuellstart(self, itx: discord.Interaction, event_key: str):
        if not isinstance(itx.user, discord.Member):
            return await itx.response.send_message("❌ Nur in der Guild nutzbar.", ephemeral=True)
        has_role = any(r.id == ALLOWED_ROLE_ID for r in itx.user.roles)
        if not has_role:
            return await itx.response.send_message("⛔ Dir fehlt die erforderliche Rolle.", ephemeral=True)

        await itx.response.defer(ephemeral=True, thinking=True)

        eid, start_dt = parse_event_key(event_key)
        if eid is None or start_dt is None:
            return await itx.followup.send("❌ Ungültige Auswahl.", ephemeral=True)

        edef = EVENT_DEFS.get(eid)
        if not edef:
            return await itx.followup.send("❌ Unbekannte Event-ID.", ephemeral=True)

        ev = EventOccur(
            event_id=eid,
            name=edef["name"],
            start=start_dt.astimezone(TZ),
            max_slots=int(edef.get("max", 0)),
            duration_min=event_duration_min(eid),
        )

        channel = self.bot.get_channel(ANNOUNCE_CHANNEL_ID)
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return await itx.followup.send("❌ Anmelde-Channel nicht gefunden/inkompatibel.", ephemeral=True)

        # schon vorhanden?
        async with aiosqlite.connect(DB_PATH) as db:
            row = await (await db.execute("SELECT message_id FROM posted_events WHERE event_key=?", (ev.key,))).fetchone()

        if row:
            with contextlib.suppress(Exception):
                msg = await channel.fetch_message(int(row[0]))
                return await itx.followup.send(f"ℹ️ Embed existiert bereits: {msg.jump_url}", ephemeral=True)

        now = datetime.now(TZ)
        view = RegView(ev.key, ev, timeout=None)
        closed_now = now >= ev.start
        if closed_now:
            view = view.disabled_copy()
        msg = await channel.send(embed=reg_embed(ev, [], closed=closed_now), view=view)

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT OR REPLACE INTO posted_events(event_key,message_id,channel_id,closed) VALUES(?,?,?,?)",
                (ev.key, msg.id, msg.channel.id, 1 if closed_now else 0),
            )
            await db.commit()

        await itx.followup.send(f"✅ Manuelles Embed gesendet: {msg.jump_url}", ephemeral=True)

    # Test: sofort ein Dummy-Embed posten
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="reg_test_post", description="Postet ein Test-Anmelde-Embed jetzt in den Anmeldekanal")
    async def reg_test_post(self, itx: discord.Interaction):
        channel = self.bot.get_channel(ANNOUNCE_CHANNEL_ID)
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return await itx.response.send_message("❌ Anmelde-Channel nicht gefunden/inkompatibel.", ephemeral=True)

        start = datetime.now(TZ) + timedelta(minutes=10)
        ev = EventOccur(event_id=999, name="Test-Event", start=start, max_slots=10, duration_min=30)
        view = RegView(ev.key, ev, timeout=None)
        msg = await channel.send(embed=reg_embed(ev, [], closed=False), view=view)

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT OR REPLACE INTO posted_events(event_key,message_id,channel_id,closed) VALUES(?,?,?,0)",
                (ev.key, msg.id, msg.channel.id)
            )
            await db.commit()

        await itx.response.send_message(f"✅ Test-Embed gepostet: {msg.jump_url}", ephemeral=True)

    # Manualer Scheduler-Tick
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="reg_force_scan", description="Startet eine einmalige Scan-Runde (jetzt)")
    async def reg_force_scan(self, itx: discord.Interaction):
        await self._scan_once()
        await itx.response.send_message("🔁 Scan durchgeführt.", ephemeral=True)

    # -----------------------
    # Scheduler / Loop
    # -----------------------
    @tasks.loop(seconds=30.0)
    async def scheduler(self):
        await self._scan_once()

    async def _scan_once(self):
        now = datetime.now(TZ)
        channel = self.bot.get_channel(ANNOUNCE_CHANNEL_ID)
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return

        occs = next_occurrences(now - timedelta(minutes=1), limit=120)
        async with aiosqlite.connect(DB_PATH) as db:
            posted_rows = await (await db.execute("SELECT event_key, message_id, channel_id, closed FROM posted_events")).fetchall()
            posted = {row[0]: (row[1], row[2], row[3]) for row in posted_rows}

        # 1) 15 Min vorher posten
        for ev in occs:
            open_at = ev.start - timedelta(minutes=REG_LEAD_MINUTES)
            if ev.key not in posted and open_at <= now < ev.start:
                try:
                    view = RegView(ev.key, ev, timeout=None)
                    msg = await channel.send(embed=reg_embed(ev, [], closed=False), view=view)
                    async with aiosqlite.connect(DB_PATH) as db:
                        await db.execute(
                            "INSERT OR REPLACE INTO posted_events(event_key,message_id,channel_id,closed) VALUES(?,?,?,0)",
                            (ev.key, msg.id, msg.channel.id)
                        )
                        await db.commit()
                except Exception:
                    pass

        # 2) Zum Start: schließen + ANFAHRT-GELD auszahlen (einmalig pro User/Event)
        async with aiosqlite.connect(DB_PATH) as db:
            posted_rows = await (await db.execute("SELECT event_key, message_id, channel_id, closed FROM posted_events")).fetchall()

        for ev_key, msg_id, ch_id, closed in posted_rows:
            eid, start_dt = parse_event_key(ev_key)
            if eid is None or start_dt is None:
                continue
            if not closed and now >= start_dt.astimezone(TZ):
                try:
                    ch = self.bot.get_channel(int(ch_id))
                    if isinstance(ch, (discord.TextChannel, discord.Thread)):
                        msg = await ch.fetch_message(int(msg_id))
                        # Teilnehmer holen
                        async with aiosqlite.connect(DB_PATH) as db:
                            regs = await (await db.execute("SELECT user_id FROM registrations WHERE event_key=?", (ev_key,))).fetchall()
                        regs_list = [int(r[0]) for r in regs]
                        name = EVENT_DEFS.get(eid, {}).get("name", f"Event {eid}")
                        ev_tmp = EventOccur(eid, name, start_dt.astimezone(TZ), EVENT_DEFS.get(eid, {}).get("max", 0), event_duration_min(eid))
                        view = RegView(ev_key, ev_tmp, timeout=None).disabled_copy()
                        await msg.edit(embed=reg_embed(ev_tmp, regs_list, closed=True), view=view)

                        # --- Auto-Auszahlung: Anfahrt ---
                        anfahrt_amt = anfahrt_amount_for_event(eid)
                        if anfahrt_amt > 0 and regs_list:
                            now_iso = datetime.now(TZ).isoformat(timespec="seconds")
                            reason = f"Anfahrt {name} {start_dt.astimezone(TZ).strftime('%Y-%m-%d %H:%M')}"
                            async with aiosqlite.connect(DB_PATH) as db:
                                # Verhindere Doppelungen via Marker-Tabelle
                                for uid in regs_list:
                                    cur = await db.execute(
                                        "INSERT OR IGNORE INTO anfahrt_awards(event_key, user_id) VALUES(?,?)",
                                        (ev_key, uid)
                                    )
                                    # Falls neu: Payout eintragen
                                    if cur.rowcount and cur.rowcount > 0:
                                        await db.execute(
                                            "INSERT INTO payouts(user_id, amount, reason, created_at) VALUES(?,?,?,?)",
                                            (uid, anfahrt_amt, reason, now_iso)
                                        )
                                await db.execute("UPDATE posted_events SET closed=1 WHERE event_key=?", (ev_key,))
                                await db.commit()
                        else:
                            # trotzdem schließen markieren
                            async with aiosqlite.connect(DB_PATH) as db:
                                await db.execute("UPDATE posted_events SET closed=1 WHERE event_key=?", (ev_key,))
                                await db.commit()
                except Exception:
                    pass

        # 3) Board aktualisieren
        await refresh_next_board(self.bot, channel)


async def setup(bot: commands.Bot):
    await bot.add_cog(EventRegisterCog(bot))
