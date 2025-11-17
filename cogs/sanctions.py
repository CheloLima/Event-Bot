# cogs/sanctions.py
from __future__ import annotations

from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from core.config import (
    GUILD_OBJ,
    ADMIN_ROLE_ID,
    THEME_COLOR_PRIMARY,
)
from core.db import db
from core.utils import fmt_money, utcnow, is_owner

# ========= DB =========
CREATE_TABLE_SANCTIONS = """
CREATE TABLE IF NOT EXISTS sanctions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    code       TEXT    NOT NULL,
    section    TEXT    NOT NULL,
    title      TEXT    NOT NULL,
    amount     INTEGER NOT NULL,
    warn       INTEGER NOT NULL DEFAULT 0,
    reason     TEXT,
    issued_at  TEXT    NOT NULL,
    due_at     TEXT    NOT NULL,
    issued_by  INTEGER NOT NULL,
    paid       INTEGER NOT NULL DEFAULT 0,
    paid_at    TEXT
);
"""

# Diese Tabelle stellen wir hier auch sicher, damit der Abzug funktioniert,
# auch wenn das Payout-Cog (noch) nicht geladen wurde.
CREATE_TABLE_PAYOUTS = """
CREATE TABLE IF NOT EXISTS payouts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    amount     INTEGER NOT NULL,
    reason     TEXT,
    created_at TEXT NOT NULL
);
"""

# ========= Definitionen =========
# Codes nur ASCII (für Slash-Choices); Anzeige-Label bleibt original.
SANCTION_DEFS: dict[str, dict] = {
    # Eventsanktion
    "1.1": {"section": "Eventsanktion", "title": "ohne Abmeldung nicht zu einem Pflichtevent erscheinen", "amount": 50_000, "warn": False},
    "1.2": {"section": "Eventsanktion", "title": "ohne Abmeldung wiederholt nicht zu einem Pflichtevent erscheinen", "amount": 100_000, "warn": True},
    "1.3": {"section": "Eventsanktion", "title": "ohne Familienkleidung oder ohne Familienauto zu einem Event erscheinen", "amount": 30_000, "warn": False},
    "1.4": {"section": "Eventsanktion", "title": "ohne gültige Abmeldung bei einem Pflichtevent nicht erscheinen (ab 10 min vor Event)", "amount": 25_000, "warn": False},
    "1.5": {"section": "Eventsanktion", "title": "respektlos gegenüber anderen Familien bei Events", "amount": 25_000, "warn": False},

    # Funksanktion
    "2.1": {"section": "Funksanktion", "title": "schreien im Funk", "amount": 15_000, "warn": False},
    "2.2": {"section": "Funksanktion", "title": "unnötiges Funken", "amount": 20_000, "warn": False},
    "2.3": {"section": "Funksanktion", "title": "Privatgespräche im Funk", "amount": 30_000, "warn": False},
    "2.4": {"section": "Funksanktion", "title": "nicht Hören auf Funkanweisungen", "amount": 45_000, "warn": True},

    # Allgemeinsanktion
    "3.1a": {"section": "Allgemeinsanktion", "title": "Respektlosigkeit gegenüber anderen Familienmitgliedern", "amount": 45_000, "warn": False},
    "3.1b": {"section": "Allgemeinsanktion", "title": "Respektlosigkeit gegenüber Leadern", "amount": 70_000, "warn": True},
    "3.2":  {"section": "Allgemeinsanktion", "title": "Erschießen oder Umfahren am Anwesen (ohne Med-Kit)", "amount": 30_000, "warn": False},
    "3.3":  {"section": "Allgemeinsanktion", "title": "nicht Tanken der Fam-Autos nach Nutzung", "amount": 15_000, "warn": False},
    "3.4":  {"section": "Allgemeinsanktion", "title": "tägliches Abmelden von Pflicht-Events mit IC-Grund", "amount": 100_000, "warn": True},
    "3.5":  {"section": "Allgemeinsanktion", "title": "Abmeldung OOC, aber dennoch im Spiel anzutreffen", "amount": 80_000, "warn": False},
}

CHOICES: list[app_commands.Choice[str]] = []
for code, d in SANCTION_DEFS.items():
    nr_for_label = code.replace("a", ".a").replace("b", ".b")  # 3.1a -> 3.1.a
    label = f"{d['section']} {nr_for_label} – {d['title']} – {fmt_money(d['amount'])}"[:100]
    CHOICES.append(app_commands.Choice(name=label, value=code))


def is_admin_or_owner(member: discord.abc.User) -> bool:
    if not isinstance(member, discord.Member):
        return False
    return is_owner(member) or any(r.id == ADMIN_ROLE_ID for r in member.roles)


def _format_dt_iso(iso: str, style: str = "R") -> str:
    """Format ISO string as Discord timestamp."""
    try:
        dt = discord.utils.parse_time(iso)  # returns aware datetime
        return discord.utils.format_dt(dt, style)
    except Exception:
        return iso


# ============== Cog ==============
class SanctionsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        # Tabellen sicherstellen
        with db() as conn:
            conn.execute(CREATE_TABLE_SANCTIONS)
            conn.execute(CREATE_TABLE_PAYOUTS)
            conn.commit()

    # --------- /sanktion ---------
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="sanktion", description="Sanktion gegen einen User ausstellen (Admin/Owner).")
    @app_commands.describe(user="Wen sanktionieren?", code="Sanktionsart", reason="Optionaler Zusatz / Notiz")
    @app_commands.choices(code=CHOICES)
    async def sanktion(self, itx: discord.Interaction, user: discord.Member, code: app_commands.Choice[str], reason: Optional[str] = None):
        if not is_admin_or_owner(itx.user):  # type: ignore
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True)
            return

        d = SANCTION_DEFS.get(code.value)
        if not d:
            await itx.response.send_message("❌ Unbekannter Sanktions-Code.", ephemeral=True)
            return

        issued_at = utcnow()
        due_at = issued_at + timedelta(days=7)

        # Transaktion: Sanktion eintragen + NEGATIVEN Payout buchen (Abzug)
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO sanctions(user_id,code,section,title,amount,warn,reason,issued_at,due_at,issued_by,paid) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,0)",
                (
                    user.id,
                    code.value,
                    d["section"],
                    d["title"],
                    int(d["amount"]),
                    1 if d["warn"] else 0,
                    (reason or "").strip(),
                    issued_at.isoformat(),
                    due_at.isoformat(),
                    itx.user.id,
                ),
            )
            sanc_id = cur.lastrowid

            payout_reason = f"Sanktion #{sanc_id} {code.value} – {d['section']}: {d['title']}"
            conn.execute(
                "INSERT INTO payouts(user_id, amount, reason, created_at) VALUES(?,?,?,?)",
                (user.id, -int(d["amount"]), payout_reason, issued_at.isoformat()),
            )
            conn.commit()

        # Antwort-Embed
        emb = discord.Embed(
            title=f"📕 Sanktion #{sanc_id}",
            color=discord.Color.red(),
            description=f"**{user.mention}** erhält eine Sanktion.",
        )
        nr_for_label = code.value.replace("a", ".a").replace("b", ".b")
        emb.add_field(name="Art", value=f"{d['section']} {nr_for_label} – {d['title']}", inline=False)
        if reason:
            emb.add_field(name="Grund/Notiz", value=reason[:1000], inline=False)
        emb.add_field(name="Betrag", value=fmt_money(int(d["amount"])), inline=True)
        emb.add_field(name="Fam-Warn", value="✅" if d["warn"] else "—", inline=True)
        emb.add_field(name="Ausgestellt", value=_format_dt_iso(issued_at.isoformat(), "R"), inline=True)
        emb.add_field(name="Zahlungsfrist", value=_format_dt_iso(due_at.isoformat(), "R"), inline=True)
        emb.add_field(name="Abzug", value=f"➖ {fmt_money(-int(d['amount']))} aus Auszahlungsliste verbucht", inline=False)
        emb.set_footer(text="Zahlungsfrist: 7 Tage ab Ausstellung")
        await itx.response.send_message(embed=emb, ephemeral=True)

    # --------- /sanktion_liste ---------
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="sanktion_liste", description="Zeigt deine oder die Sanktionen eines Users.")
    @app_commands.describe(user="Optional: wessen Liste anzeigen (Standard: du selbst)", nur_offen="Nur offene (unbezahlt) zeigen")
    async def sanktion_liste(self, itx: discord.Interaction, user: Optional[discord.Member] = None, nur_offen: Optional[bool] = False):
        target = user or itx.user  # type: ignore
        with db() as conn:
            if nur_offen:
                rows = conn.execute(
                    "SELECT * FROM sanctions WHERE user_id=? AND paid=0 ORDER BY issued_at DESC LIMIT 50",
                    (target.id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sanctions WHERE user_id=? ORDER BY issued_at DESC LIMIT 50",
                    (target.id,),
                ).fetchall()

        if not rows:
            msg = "Keine Sanktionen gefunden." if target.id == itx.user.id else f"Keine Sanktionen für {target.mention}."
            await itx.response.send_message(msg, ephemeral=True)
            return

        emb = discord.Embed(
            title=f"📜 Sanktionsliste – {target}",
            color=THEME_COLOR_PRIMARY,
        )
        for r in rows:
            paid = bool(r["paid"])
            status = "✅ bezahlt" if paid else "⏳ offen"
            line = (
                f"**#{int(r['id'])}** • {r['section']} {r['code'].replace('a','.a').replace('b','.b')}\n"
                f"{r['title']}\n"
                f"**{fmt_money(int(r['amount']))}** • Warn: {'✅' if int(r['warn']) else '—'} • {status}\n"
                f"ausgestellt {_format_dt_iso(r['issued_at'],'R')} • Frist {_format_dt_iso(r['due_at'],'R')}\n"
                f"_Abzug wurde als negativer Auszahlungs-Eintrag verbucht._"
            )
            if (r["reason"] or "").strip():
                line += f"\n_Notiz:_ {r['reason']}"
            emb.add_field(name="\u200b", value=line, inline=False)

        emb.set_footer(text="Zahlungsfrist der Geldstrafen: 7 Tage ab Ausstellung")
        await itx.response.send_message(embed=emb, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(SanctionsCog(bot))
