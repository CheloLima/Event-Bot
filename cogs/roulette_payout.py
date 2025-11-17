# -*- coding: utf-8 -*-
"""
Roulette, das den Auszahlungs-Saldo aus cogs/payout.py nutzt.
- Bankroll eines Users = Summe aller offenen payouts (paid=0).
- Verlust -> negativer payouts-Eintrag ("Roulette Loss")
- Gewinn  -> positiver payouts-Eintrag ("Roulette Win")
- Läuft in jedem Channel (Slash-Command /roulette).
"""

from __future__ import annotations
import asyncio
import datetime as dt
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Optional

import discord
from discord import app_commands
from discord.ext import commands

# === Konfiguration ===
# Falls du DB_PATH bereits in core/config.py hast, importiere es stattdessen:
try:
    from core.config import DB_PATH as _DB_PATH  # type: ignore
    DB_PATH = Path(_DB_PATH)
except Exception:
    DB_PATH = Path("regbot.db")  # Fallback

ROUND_SECONDS = 20                   # Auto-Spin nach X Sekunden
MULT = {"red": 2, "black": 2, "green": 14}  # Auszahlungsfaktoren
RED = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}

# === DB Helpers ===
@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()

def ensure_payouts_schema():
    """Sicherstellen, dass die Tabelle 'payouts' existiert (wie in cogs/payout.py)."""
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS payouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                reason TEXT,
                created_at TEXT,
                paid INTEGER DEFAULT 0,
                paid_at TEXT
            )
        """)

def open_payout_balance(user_id: int) -> int:
    """Summe aller offenen payouts (paid=0)."""
    with db() as conn:
        r = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS s FROM payouts WHERE user_id=? AND paid=0",
            (user_id,)
        ).fetchone()
        return int(r["s"] or 0)

def add_payout(user_id: int, amount: int, reason: str):
    """Neuen payouts-Eintrag schreiben (positiv = Gewinn, negativ = Verlust)."""
    with db() as conn:
        conn.execute(
            "INSERT INTO payouts (user_id, amount, reason, created_at, paid, paid_at) VALUES (?,?,?,?,0,NULL)",
            (user_id, int(amount), reason, dt.datetime.utcnow().isoformat())
        )

# === Roulette Logik ===
def color_of(n: int) -> str:
    if n == 0:
        return "green"
    return "red" if n in RED else "black"

def roll_number() -> int:
    import secrets
    return secrets.randbelow(37)  # 0..36

class RoundState:
    def __init__(self):
        self.id: int = 1
        self.open: bool = True
        # user_id -> {"name": str, "color": str, "amount": int}
        self.bets: Dict[int, Dict] = {}
        self.ends_at: Optional[dt.datetime] = None

    def reset(self):
        self.id += 1
        self.open = True
        self.bets.clear()
        self.ends_at = None

# === UI ===
class RouletteView(discord.ui.View):
    def __init__(self, cog: "RoulettePayoutCog"):
        super().__init__(timeout=None)
        self.cog = cog
        self._amount_cache: Dict[int, int] = {}

    def _get_amount(self, uid: int) -> int:
        return self._amount_cache.get(uid, 0)

    def _set_amount(self, uid: int, v: int):
        self._amount_cache[uid] = max(0, v)

    async def _ephemeral(self, itx: discord.Interaction, text: str):
        if itx.response.is_done():
            await itx.followup.send(text, ephemeral=True)
        else:
            await itx.response.send_message(text, ephemeral=True)

    # --- Betrag Presets ---
    @discord.ui.button(label="+10K", style=discord.ButtonStyle.secondary, row=0)
    async def plus10(self, itx: discord.Interaction, _: discord.ui.Button):
        a = self._get_amount(itx.user.id) + 10_000
        self._set_amount(itx.user.id, a)
        await self._ephemeral(itx, f"Einsatz: ${a:,}")

    @discord.ui.button(label="+25K", style=discord.ButtonStyle.secondary, row=0)
    async def plus25(self, itx: discord.Interaction, _: discord.ui.Button):
        a = self._get_amount(itx.user.id) + 25_000
        self._set_amount(itx.user.id, a)
        await self._ephemeral(itx, f"Einsatz: ${a:,}")

    @discord.ui.button(label="+50K", style=discord.ButtonStyle.secondary, row=0)
    async def plus50(self, itx: discord.Interaction, _: discord.ui.Button):
        a = self._get_amount(itx.user.id) + 50_000
        self._set_amount(itx.user.id, a)
        await self._ephemeral(itx, f"Einsatz: ${a:,}")

    @discord.ui.button(label="+100K", style=discord.ButtonStyle.secondary, row=0)
    async def plus100(self, itx: discord.Interaction, _: discord.ui.Button):
        a = self._get_amount(itx.user.id) + 100_000
        self._set_amount(itx.user.id, a)
        await self._ephemeral(itx, f"Einsatz: ${a:,}")

    @discord.ui.button(label="½", style=discord.ButtonStyle.secondary, row=0)
    async def half(self, itx: discord.Interaction, _: discord.ui.Button):
        bal = open_payout_balance(itx.user.id)
        self._set_amount(itx.user.id, max(1, bal // 2))
        await self._ephemeral(itx, f"Einsatz: ${self._get_amount(itx.user.id):,} (Saldo: ${bal:,})")

    @discord.ui.button(label="×2", style=discord.ButtonStyle.secondary, row=0)
    async def x2(self, itx: discord.Interaction, _: discord.ui.Button):
        a = self._get_amount(itx.user.id) * 2 or 2_000
        self._set_amount(itx.user.id, a)
        await self._ephemeral(itx, f"Einsatz: ${a:,}")

    @discord.ui.button(label="Max", style=discord.ButtonStyle.secondary, row=0)
    async def maxbtn(self, itx: discord.Interaction, _: discord.ui.Button):
        self._set_amount(itx.user.id, open_payout_balance(itx.user.id))
        await self._ephemeral(itx, f"Einsatz: ${self._get_amount(itx.user.id):,}")

    @discord.ui.button(label="Reset", style=discord.ButtonStyle.secondary, row=0)
    async def reset_amount(self, itx: discord.Interaction, _: discord.ui.Button):
        self._set_amount(itx.user.id, 0)
        await self._ephemeral(itx, "Einsatz zurückgesetzt.")

    # --- Farben setzen ---
    async def _place(self, itx: discord.Interaction, color: str):
        cog = self.cog
        uid = itx.user.id
        if not cog.state.open:
            return await self._ephemeral(itx, "Diese Runde ist bereits geschlossen.")
        amt = self._get_amount(uid)
        if amt <= 0:
            return await self._ephemeral(itx, "Bitte zuerst Einsatz mit den Buttons wählen.")
        bal = open_payout_balance(uid)
        if amt > bal:
            return await self._ephemeral(itx, f"Nicht genug Saldo. Offene Auszahlung: ${bal:,}")
        # Einsatz wird JETZT NICHT gebucht – wir buchen erst beim Spin (Loss/WIN),
        # damit man bis dahin resetten könnte (optional). Für Einfachheit buchen wir beim Spin.

        prev = cog.state.bets.get(uid, {"name": itx.user.display_name, "color": color, "amount": 0})
        prev["color"] = color
        prev["amount"] += amt
        prev["name"] = itx.user.display_name
        cog.state.bets[uid] = prev

        await cog.ensure_round_timer(itx.channel)
        await self._ephemeral(itx, f"Gesetzt: ${amt:,} auf **{color.upper()}**. "
                                    f"Gesamteinsatz: ${prev['amount']:,}.")
        await cog.refresh_message()

    @discord.ui.button(label="ROT (×2)", style=discord.ButtonStyle.danger, row=1)
    async def bet_red(self, itx: discord.Interaction, _: discord.ui.Button):
        await self._place(itx, "red")

    @discord.ui.button(label="GRÜN (×14)", style=discord.ButtonStyle.success, row=1)
    async def bet_green(self, itx: discord.Interaction, _: discord.ui.Button):
        await self._place(itx, "green")

    @discord.ui.button(label="SCHWARZ (×2)", style=discord.ButtonStyle.secondary, row=1)
    async def bet_black(self, itx: discord.Interaction, _: discord.ui.Button):
        await self._place(itx, "black")

    # --- manueller Spin ---
    @discord.ui.button(label="🎰 Spin", style=discord.ButtonStyle.primary, row=2)
    async def spin(self, itx: discord.Interaction, _: discord.ui.Button):
        await itx.response.defer(ephemeral=True)
        await self.cog.do_spin(itx.channel)
        await itx.followup.send("Spin ausgeführt.", ephemeral=True)

# === Cog ===
class RoulettePayoutCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        ensure_payouts_schema()
        self.state = RoundState()
        self.message: Optional[discord.Message] = None
        self.timer_task: Optional[asyncio.Task] = None

    # ----- Timer / Auto-Spin -----
    async def ensure_round_timer(self, channel: discord.abc.Messageable):
        self.state.ends_at = dt.datetime.utcnow() + dt.timedelta(seconds=ROUND_SECONDS)
        if self.timer_task and not self.timer_task.done():
            return
        async def _timer():
            while self.state.ends_at:
                if dt.datetime.utcnow() >= self.state.ends_at:
                    await self.do_spin(channel)
                    break
                await asyncio.sleep(1)
        self.timer_task = asyncio.create_task(_timer())

    async def build_embed(self) -> discord.Embed:
        e = discord.Embed(
            title=f"Roulette – Runde #{self.state.id}",
            colour=discord.Colour.blurple(),
            description="Einsatz kommt aus deiner **offenen Auszahlung**."
        )
        # Einsatzliste
        if self.state.bets:
            totals = {"red": 0, "black": 0, "green": 0}
            lines = []
            for uid, b in sorted(self.state.bets.items(), key=lambda x: -x[1]["amount"]):
                lines.append(f"• **{discord.utils.escape_markdown(b['name'])}** → "
                             f"{b['color'].upper()} ${b['amount']:,}")
                totals[b["color"]] += b["amount"]
            e.add_field(name="Einsätze", value="\n".join(lines)[:1000], inline=False)
            e.add_field(
                name="Summen",
                value=f"Rot ${totals['red']:,}  |  Grün ${totals['green']:,}  |  Schwarz ${totals['black']:,}",
                inline=False
            )
        else:
            e.add_field(name="Einsätze", value="Noch keine Einsätze.", inline=False)

        # Countdown
        if self.state.ends_at:
            secs = max(0, int((self.state.ends_at - dt.datetime.utcnow()).total_seconds()))
            e.set_footer(text=f"Auto-Spin in {secs}s • Payouts: Rot/Schwarz ×2, Grün ×14")
        else:
            e.set_footer(text="Payouts: Rot/Schwarz ×2, Grün ×14")

        # History (letzte 10)
        with db() as conn:
            rows = conn.execute(
                "SELECT number, color FROM rb_history ORDER BY id DESC LIMIT 10"
            ).fetchall()
        if rows:
            pills = "  ".join(f"[{r['number']}] {'🟢' if r['color']=='green' else '🔴' if r['color']=='red' else '⚫'}" for r in rows)
            e.add_field(name="History", value=pills, inline=False)

        return e

    async def refresh_message(self):
        if self.message:
            try:
                await self.message.edit(embed=await self.build_embed(), view=RouletteView(self))
            except discord.HTTPException:
                pass

    async def do_spin(self, channel: discord.abc.Messageable):
        if not self.state.open:
            return
        self.state.open = False

        # Ergebnis
        number = roll_number()
        color = color_of(number)

        # Einsätze abrechnen: erst Verlust buchen (als negative payouts),
        # dann Gewinn auszahlen (positive payouts).
        winners = []
        total_loss = 0
        for uid, bet in self.state.bets.items():
            bet_amt = int(bet["amount"])
            # Verlust buchen: -Einsatz
            add_payout(uid, -bet_amt, f"Roulette Loss (Runde #{self.state.id})")
            total_loss += bet_amt

        for uid, bet in self.state.bets.items():
            won = 0
            if bet["color"] == color:
                won = bet["amount"] * MULT[color]
                if won > 0:
                    add_payout(uid, won, f"Roulette Win (Runde #{self.state.id}, {color})")
                    winners.append((bet["name"], won))

        # History mitschreiben (lokale Tabelle für Anzeige)
        with db() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rb_history(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rolled_at TEXT NOT NULL,
                    number INTEGER NOT NULL,
                    color TEXT NOT NULL
                )
            """)
            conn.execute(
                "INSERT INTO rb_history(rolled_at, number, color) VALUES (?,?,?)",
                (dt.datetime.utcnow().isoformat(), number, color)
            )

        # Ergebnis-Embed
        col_emoji = "🟢" if color == "green" else ("🔴" if color == "red" else "⚫")
        desc = f"Ergebnis: **{number}** {col_emoji}\n"
        if winners:
            desc += "Gewinner:\n" + "\n".join(f"• **{name}** +${won:,}" for name, won in winners)
        else:
            desc += "Keine Gewinner in dieser Runde."
        await channel.send(embed=discord.Embed(description=desc, colour=discord.Colour.gold()))

        # Neue Runde
        self.state.reset()
        self.timer_task = None
        await self.refresh_message()

    # ===== Slash-Commands =====
    @app_commands.command(name="roulette", description="Roulette-Panel posten (setzt auf Auszahlungs-Saldo)")
    async def cmd_roulette(self, itx: discord.Interaction):
        await itx.response.defer()
        # Panel im aktuellen Channel posten/aktualisieren
        view = RouletteView(self)
        emb = await self.build_embed()
        if self.message and self.message.channel.id == itx.channel.id:
            try:
                await self.message.edit(embed=emb, view=view)
            except discord.HTTPException:
                self.message = await itx.channel.send(embed=emb, view=view)
        else:
            self.message = await itx.channel.send(embed=emb, view=view)
        await itx.followup.send("Roulette bereit ✅ (setzt/verbucht direkt auf deine Auszahlungs-Summe)", ephemeral=True)

    @app_commands.command(name="auszahlung", description="Deine offene Auszahlung anzeigen (Saldo)")
    async def cmd_auszahlung(self, itx: discord.Interaction):
        bal = open_payout_balance(itx.user.id)
        await itx.response.send_message(f"💰 Offene Auszahlung von **{itx.user.display_name}**: ${bal:,}", ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(RoulettePayoutCog(bot))
