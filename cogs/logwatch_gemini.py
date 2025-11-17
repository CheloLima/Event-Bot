# cogs/logwatch_gemini.py
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

# --- interne Module ---
from core.db import db
from core.utils import fmt_money, utcnow
import core.config as cfg

log = logging.getLogger("grandrp-bot")


# =========================
# Hilfen & Modelle
# =========================
def _split_ids(raw: object) -> List[int]:
    """Akzeptiert str '1,2,3' oder list[int|str]."""
    if isinstance(raw, list):
        out = []
        for x in raw:
            try:
                out.append(int(str(x).strip()))
            except Exception:
                pass
        return out
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        out = []
        for p in parts:
            try:
                out.append(int(p))
            except Exception:
                pass
        return out
    return []


def _norm_event(name: str) -> str:
    """Event-Key normalisieren."""
    s = (name or "").lower()
    s = s.replace("-", "").replace("_", "").replace(" ", "")
    # Aliase
    if "biz" in s or "war" in s:
        return "bizwar"
    if "rpfab" in s or "rpfabrik" in s or s == "rpfabrik" or s == "rpfab":
        return "rpfabrik"
    if "waffen" in s or "waf" in s:
        return "waffenfabrik"
    if "ekz" in s or "einkauf" in s or "shop" in s:
        return "ekz"
    if "wein" in s:
        return "weinberge"
    if s.startswith("50") or "50er" in s:
        return "50er"
    if s.startswith("40") or "40er" in s:
        return "40er"
    if "hotel" in s:
        return "hotel"
    if "guss" in s or "gieß" in s or "giess" in s:
        return "giesserei"
    if "state" in s or "control" in s:
        return "state"
    if "hafen" in s or "werft" in s:
        return "hafen"
    if "cayo" in s:
        return "cayo"
    return s or "unknown"


DEFAULT_RATES: Dict[str, int] = {
    # Fallbacks, falls in DB keine Rate hinterlegt:
    "bizwar": 250_000,
    "waffenfabrik": 60_000,
    "40er": 75_000,
    "50er": 50_000,
    "giesserei": 50_000,
    "hotel": 40_000,
    # Bonus/Anfahrt-Only-Events haben hier keinen Kill-Rate-Fallback
}

# Für Zusammenfassung schöner Titel
DISPLAY_NAME: Dict[str, str] = {
    "bizwar": "Bizwar",
    "rpfabrik": "RP-Fabrik",
    "waffenfabrik": "Waffenfabrik",
    "ekz": "EKZ",
    "weinberge": "Weinberge",
    "50er": "50er",
    "40er": "40er",
    "hotel": "Hotel",
    "giesserei": "Gießerei",
    "state": "State Control",
    "hafen": "Hafen/Werft",
    "cayo": "Cayo Perico",
}

FAMILY_RE = re.compile(r"\bBACARDI\b", re.IGNORECASE)


@dataclass
class PlayerKill:
    name: str
    family: str
    kills: int


@dataclass
class ParseResult:
    winner_family: str
    players: List[PlayerKill]


def _extract_json(text: str) -> Optional[dict]:
    """Gemini-Antwort enthält oft JSON in Text – dieses JSON extrahieren."""
    if not text:
        return None
    # codefence entfernen
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        return None
    raw = m.group(0)
    try:
        return json.loads(raw)
    except Exception:
        # einfache Reparaturen (Quotes)
        fixed = raw.replace("'", '"')
        try:
            return json.loads(fixed)
        except Exception:
            return None


def _normalize_player_name(name: str) -> str:
    """Entfernt Familienzusatz, trimmt, normalisiert einfache Doppelleerzeichen."""
    if not name:
        return ""
    n = re.sub(FAMILY_RE, "", name, flags=0)  # 'Bacardi' entfernen
    n = re.sub(r"\s+", " ", n).strip()
    return n


def _load_player_map() -> Dict[str, int]:
    """Lädt NAME→UserID aus player_map (vom Admin-Panel). Key in lower()."""
    out: Dict[str, int] = {}
    with db() as conn:
        for r in conn.execute("SELECT game_name, user_id FROM player_map"):
            out[str(r[0]).strip().lower()] = int(r[1])
    return out


def _get_kill_rate(event_key: str) -> int:
    """Rate aus DB (rates.kill_win_rate) oder DEFAULT_RATES."""
    ek = _norm_event(event_key)
    with db() as conn:
        row = conn.execute(
            "SELECT kill_win_rate FROM rates WHERE event_type=?",
            (ek,)
        ).fetchone()
    if row and row[0] is not None:
        try:
            return int(row[0])
        except Exception:
            pass
    return int(DEFAULT_RATES.get(ek, 0))


# =========================
# Gemini REST
# =========================
async def gemini_parse_image(api_key: str, model: str, timeout_s: int, image_bytes: bytes, mime: str,
                             event_hint: str, family_name: str) -> Optional[ParseResult]:
    """
    Ruft Gemini per REST; gibt strukturierte Kills zurück.
    """
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    prompt = (
        "Du bekommst einen Screenshot eines PvP/Event-Logs (z. B. Bizwar). "
        "Extrahiere:\n"
        "1) Gewinner-Familie (winner_family)\n"
        "2) Liste der Spieler mit Name, erkannter Familie (family) und Killanzahl (kills)\n\n"
        "Gib NUR JSON zurück im Format:\n"
        "{\n"
        '  "winner_family": "BACARDI",\n'
        '  "players": [ {"name":"Vor Nach", "family":"BACARDI", "kills":2}, ... ]\n'
        "}\n\n"
        f"Event-Hinweis: {DISPLAY_NAME.get(_norm_event(event_hint), event_hint)}.\n"
        f"Unsere Familie heißt exakt: {family_name}.\n"
        "Wenn Familiennamen im Screenshot an den Spielernamen hängen, trenne sie korrekt."
    )

    b64 = base64.b64encode(image_bytes).decode("ascii")
    body = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime or "image/png", "data": b64}},
            ]
        }],
        "generationConfig": {
            "temperature": 0.2,
            "topP": 0.9,
            "topK": 40,
            "maxOutputTokens": 1024,
        }
    }

    timeout = aiohttp.ClientTimeout(total=timeout_s)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, json=body) as resp:
            if resp.status != 200:
                t = await resp.text()
                raise RuntimeError(f"Gemini HTTP {resp.status}: {t[:500]}")
            data = await resp.json()

    # Antworttext herausziehen
    try:
        cand = data["candidates"][0]
        text = cand["content"]["parts"][0]["text"]
    except Exception:
        # u.U. anderes Layout
        text = json.dumps(data)

    js = _extract_json(text)
    if not js:
        return None

    winner = str(js.get("winner_family", "")).strip()
    players = []
    for p in js.get("players", []):
        try:
            nm = str(p.get("name", "")).strip()
            fam = str(p.get("family", "")).strip()
            kills = int(p.get("kills", 0))
        except Exception:
            continue
        if not nm or kills <= 0:
            continue
        players.append(PlayerKill(name=nm, family=fam, kills=kills))
    return ParseResult(winner_family=winner, players=players)


# =========================
# Cog
# =========================
class LogWatchGemini(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

        # Konfig
        self.guild_obj = cfg.GUILD_OBJ
        self.history_channel_id: int = int(getattr(cfg, "EVENT_HISTORY_CHANNEL_ID", 0) or 0)
        self.family_name: str = str(getattr(cfg, "TARGET_FAMILY_NAME", "BACARDI") or "BACARDI")
        self.api_key: str = str(getattr(cfg, "GEMINI_API_KEY", "") or "")
        self.model: str = str(getattr(cfg, "GEMINI_MODEL", "gemini-1.5-flash") or "gemini-1.5-flash")
        self.timeout_s: int = int(getattr(cfg, "GEMINI_TIMEOUT", 20) or 20)
        self.theme_color: int = int(getattr(cfg, "THEME_COLOR_PRIMARY", 0x2f3136) or 0x2f3136)
        self.logo_url: str = str(getattr(cfg, "FAM_LOGO_URL", "") or "")

        raw_watch = getattr(cfg, "LOGWATCH_CHANNEL_IDS", "")
        self.watch_ids: List[int] = _split_ids(raw_watch)
        self.watch_set = set(self.watch_ids)

        # ID -> Event-Key (aus Threadnamen abgeleitet)
        self.id_to_event: Dict[int, str] = {}

        # Debug an/aus (Command)
        self.debug: bool = False

    # -------------- Hilfen --------------
    def _event_for_channel(self, ch: discord.abc.GuildChannel) -> str:
        if ch is None:
            return "unknown"
        if ch.id in self.id_to_event:
            return self.id_to_event[ch.id]
        ev = _norm_event(getattr(ch, "name", "") or "")
        self.id_to_event[ch.id] = ev
        return ev

    def _player_map(self) -> Dict[str, int]:
        try:
            return _load_player_map()
        except Exception:
            return {}

    async def _add_payout(self, user_id: int, amount: int, reason: str) -> None:
        with db() as conn:
            conn.execute(
                "INSERT INTO payouts(user_id, amount, reason, created_at) VALUES(?,?,?,?)",
                (int(user_id), int(amount), reason, utcnow().isoformat())
            )
            conn.commit()

    async def _post_history(self, guild: Optional[discord.Guild], embed: discord.Embed) -> None:
        if not self.history_channel_id:
            return
        ch = guild.get_channel(self.history_channel_id) if guild else None
        if isinstance(ch, (discord.TextChannel, discord.Thread)):
            try:
                await ch.send(embed=embed)
            except Exception:
                pass

    # -------------- Events --------------
    @commands.Cog.listener()
    async def on_ready(self):
        # Map Event-Key pro Thread anhand Namen
        g = self.bot.get_guild(self.guild_obj.id) if self.guild_obj else None
        if g:
            for cid in self.watch_ids:
                ch = g.get_channel(cid)
                if isinstance(ch, (discord.TextChannel, discord.Thread)):
                    ev = self._event_for_channel(ch)
                    log.info(f"[LogWatch] Watch {cid} → {DISPLAY_NAME.get(ev, ev)}")
        log.info("LogWatch bereit.")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Nur echte User, keine Bots
        if not message or message.author.bot:
            return
        # Nur in gewählten Threads/Kanälen
        if message.channel.id not in self.watch_set:
            return
        # Brauchen 1 Bild
        att = None
        for a in message.attachments:
            ctype = (a.content_type or "").lower()
            if ctype.startswith("image/") or a.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                att = a
                break
        if not att:
            return

        # Bildbytes holen
        try:
            img_bytes = await att.read()
            if not img_bytes or len(img_bytes) < 50:
                return
            mime = att.content_type or ("image/png" if att.filename.lower().endswith(".png") else "image/jpeg")
        except Exception:
            return

        # Event aus Threadnamen
        ev_key = self._event_for_channel(message.channel)
        ev_title = DISPLAY_NAME.get(ev_key, ev_key.title())

        # Gemini aufrufen
        try:
            result = await gemini_parse_image(
                self.api_key, self.model, self.timeout_s, img_bytes, mime, ev_key, self.family_name
            )
        except Exception as e:
            log.exception("Gemini parse failed")
            try:
                await message.add_reaction("❌")
            except Exception:
                pass
            # kurzer Fehlerhinweis in History
            emb = discord.Embed(
                title=f"❌ Analyse fehlgeschlagen – {ev_title}",
                description=f"```\n{e}\n```",
                color=0xAA0000
            )
            await self._post_history(message.guild, emb)
            return

        if not result:
            if self.debug:
                try:
                    await message.reply("❌ Konnte kein verwertbares JSON erkennen.", mention_author=False)
                except Exception:
                    pass
            return

        # Gewinner muss BACARDI sein
        if not FAMILY_RE.search(result.winner_family or ""):
            if self.debug:
                try:
                    await message.reply(f"ℹ️ Winner ist nicht {self.family_name}. Keine Auszahlung.", mention_author=False)
                except Exception:
                    pass
            return

        # Nur BACARDI-Spieler & Kills
        fam_players = [p for p in result.players if FAMILY_RE.search(p.family or "")]
        if not fam_players:
            if self.debug:
                try:
                    await message.reply("ℹ️ Keine BACARDI-Kills erkannt.", mention_author=False)
                except Exception:
                    pass
            return

        # Kills aggregieren (falls doppelt gelistet)
        agg: Dict[str, int] = {}
        for p in fam_players:
            nm = _normalize_player_name(p.name)
            if not nm:
                continue
            agg[nm] = agg.get(nm, 0) + max(0, int(p.kills))

        # Map Ingame-Name → Discord-User
        name_map = self._player_map()  # lower() keys
        rate = _get_kill_rate(ev_key)
        added_lines: List[str] = []
        total_added = 0
        unmatched: List[Tuple[str, int]] = []

        for nm, kills in sorted(agg.items(), key=lambda x: x[0].lower()):
            uid = name_map.get(nm.lower())
            if not uid:
                unmatched.append((nm, kills))
                continue
            amount = kills * rate
            if amount <= 0:
                continue
            reason = f"{DISPLAY_NAME.get(ev_key, ev_key)} – {kills} Kill(s) (auto)"
            await self._add_payout(uid, amount, reason)
            total_added += amount
            added_lines.append(f"• <@{uid}> — {kills} Kills → **{fmt_money(amount)}**")

        # Ergebnis-Embed
        emb = discord.Embed(
            title=f"✅ {ev_title}: Auswertung",
            color=self.theme_color
        )
        if self.logo_url:
            emb.set_thumbnail(url=self.logo_url)
        emb.add_field(name="Gewinner", value=result.winner_family or "—", inline=False)

        if added_lines:
            emb.add_field(name="Auszahlungen", value="\n".join(added_lines), inline=False)
            emb.add_field(name="Summe", value=f"**{fmt_money(total_added)}**", inline=True)
        else:
            emb.add_field(name="Auszahlungen", value="Keine Zuordnung (Name → UserID) möglich.", inline=False)

        if unmatched:
            miss = "\n".join(f"• {n} — {k} Kills" for n, k in unmatched)
            emb.add_field(name="Unbekannte Namen (bitte im Admin-Panel registrieren)", value=miss[:950], inline=False)

        emb.set_footer(text=f"Quelle: #{getattr(message.channel, 'name', 'thread')} • {message.id}")

        await self._post_history(message.guild, emb)

        # Reaktion drunter
        try:
            await message.add_reaction("✅")
        except Exception:
            pass

    # -------------- Slash-Commands --------------
    @app_commands.guilds(cfg.GUILD_OBJ)
    @app_commands.command(name="logwatch_where", description="Zeigt die überwachten Threads/Kanäle & Status.")
    async def logwatch_where(self, itx: discord.Interaction):
        g = itx.guild
        lines = []
        for cid in self.watch_ids:
            ch = g.get_channel(cid) if g else None
            name = f"#{getattr(ch, 'name', 'unknown')}" if ch else "—"
            ev = self._event_for_channel(ch) if ch else "unknown"
            lines.append(f"• `{cid}` → {name} — **{DISPLAY_NAME.get(ev, ev)}**")
        dbg = "ON" if self.debug else "OFF"
        emb = discord.Embed(
            title="LogWatch – Status",
            description="\n".join(lines) if lines else "Keine Watch-IDs gesetzt.",
            color=self.theme_color
        )
        if self.logo_url:
            emb.set_thumbnail(url=self.logo_url)
        emb.add_field(name="Debug", value=dbg, inline=True)
        emb.add_field(name="Timeout", value=f"{self.timeout_s}s", inline=True)
        await itx.response.send_message(embed=emb, ephemeral=True)

    @app_commands.guilds(cfg.GUILD_OBJ)
    @app_commands.command(name="logwatch_debug", description="Debug-Ausgaben für LogWatch an/aus.")
    @app_commands.describe(mode="on oder off")
    async def logwatch_debug(self, itx: discord.Interaction, mode: str):
        mode = (mode or "").strip().lower()
        self.debug = mode in ("on", "true", "1", "an", "ja")
        await itx.response.send_message(f"Debug: **{'ON' if self.debug else 'OFF'}**", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(LogWatchGemini(bot))