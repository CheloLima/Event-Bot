# cogs/rates_defaults.py
from __future__ import annotations

import contextlib
from typing import Dict, Any

import discord
from discord import app_commands
from discord.ext import commands

import sqlite3
import core.config as cfg

from core.config import GUILD_OBJ, ADMIN_ROLE_ID

DB_PATH = getattr(cfg, "DB_PATH", "regbot.db")


def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_rates_table(conn: sqlite3.Connection):
    # Basistabelle
    conn.execute("""
        CREATE TABLE IF NOT EXISTS rates(
            event_type TEXT PRIMARY KEY,
            kill_win_rate INTEGER DEFAULT 0
        )
    """)

    # Spalten nachrüsten, falls fehlen
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(rates)").fetchall()}
    to_add = []
    if "kill_lose_rate" not in cols:
        to_add.append(("kill_lose_rate", "INTEGER DEFAULT 0"))
    if "travel" not in cols:
        to_add.append(("travel", "INTEGER DEFAULT 0"))
    if "travel_min" not in cols:
        to_add.append(("travel_min", "INTEGER DEFAULT 0"))
    if "travel_max" not in cols:
        to_add.append(("travel_max", "INTEGER DEFAULT 0"))
    if "win_bonus" not in cols:
        to_add.append(("win_bonus", "INTEGER DEFAULT 0"))
    if "drop_rate" not in cols:
        to_add.append(("drop_rate", "INTEGER DEFAULT 0"))
    if "notes" not in cols:
        to_add.append(("notes", "TEXT DEFAULT ''"))

    for name, decl in to_add:
        with contextlib.suppress(Exception):
            conn.execute(f"ALTER TABLE rates ADD COLUMN {name} {decl}")

    conn.commit()


# Deine Liste → normalisierte Keys + Werte
def _defaults() -> Dict[str, Dict[str, Any]]:
    return {
        # RP-Fabrik
        "rpfabrik": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 0,
            "win_bonus": 300_000,
            "drop_rate": 0,
            "notes": "RP-Fabrik Bonus (Win). Zeiten: 10:30/16:30/22:30",
        },
        # Bizwar
        "bizwar": {
            # Range 50k..250k → setze konservativ 50k; bei Bedarf /set_rate anpassen
            "kill_win_rate": 50_000,
            "kill_lose_rate": 25_000,
            "travel": 25_000,
            "win_bonus": 0,
            "drop_rate": 0,
            "notes": "Kill (Win) 50k–250k (Standard 50k). Anfahrt 25k.",
        },
        # Hafen / Werft
        "hafen": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 20_000,
            "win_bonus": 0,
            "drop_rate": 70_000,
            "notes": "70k pro Drop, 20k Anfahrt.",
        },
        # State Control
        "statecontrol": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 0,
            "travel_min": 50_000,
            "travel_max": 250_000,
            "win_bonus": 0,  # „Win-Bonus“ nicht konkret → 0 + Hinweis
            "drop_rate": 0,
            "notes": "Anfahrt 50k–250k (je nach Lage). Win-Bonus variabel.",
        },
        # Weinberge
        "weinberge": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 40_000,
            "win_bonus": 100_000,
            "drop_rate": 0,
            "notes": "Win-Bonus 100k, kein Kill-Win. Anfahrt 40k.",
        },
        # Hotel (Übernahme des Hotels)
        "hotel": {
            "kill_win_rate": 40_000,
            "kill_lose_rate": 0,
            "travel": 30_000,
            "win_bonus": 0,
            "drop_rate": 0,
            "notes": "40k pro Kill (Win), 30k Anfahrt.",
        },
        # 40er
        "40er": {
            "kill_win_rate": 75_000,
            "kill_lose_rate": 5_000,
            "travel": 15_000,
            "win_bonus": 0,
            "drop_rate": 0,
            "notes": "XX:40. 75k/Kill (Win), 5k/Kill (Lose), 15k Anfahrt.",
        },
        # 50er
        "50er": {
            "kill_win_rate": 50_000,
            "kill_lose_rate": 0,
            "travel": 25_000,
            "win_bonus": 0,
            "drop_rate": 0,
            "notes": "20:50. 50k/Kill (Win), 25k Anfahrt.",
        },
        # Gießerei
        "giesserei": {
            "kill_win_rate": 50_000,
            "kill_lose_rate": 5_000,
            "travel": 15_000,
            "win_bonus": 0,
            "drop_rate": 0,
            "notes": "50k/Kill (Win), 5k/Kill (Lose), 15k Anfahrt.",
        },
        # Waffenfabrik
        "waffenfabrik": {
            "kill_win_rate": 60_000,
            "kill_lose_rate": 5_000,
            "travel": 30_000,
            "win_bonus": 0,
            "drop_rate": 0,
            "notes": "60k/Kill (Win), 5k/Kill (Lose), 30k Anfahrt.",
        },
        # Bank / Flugzeugträger
        "flugzeugtraeger": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 0,
            "win_bonus": 100_000,
            "drop_rate": 0,
            "notes": "Bank/Flugzeugträger Win-Bonus 100k (21:30).",
        },
        # Geiselnahmen / Shoprobs
        "robbery": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 0,
            "win_bonus": 50_000,
            "drop_rate": 0,
            "notes": "Geiselnahmen/Shoprobs Win-Bonus 50k.",
        },
        # Einkaufszentrum
        "ekz": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 0,
            "win_bonus": 150_000,
            "drop_rate": 0,
            "notes": "EKZ Win-Bonus 150k.",
        },
        # Fam-Raids
        "famraids": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 0,
            "win_bonus": 50_000,
            "drop_rate": 0,
            "notes": "Fam-Raids Win-Bonus 50k.",
        },
        # Cayo Perico
        "cayo": {
            "kill_win_rate": 0,
            "kill_lose_rate": 0,
            "travel": 0,
            "win_bonus": 150_000,
            "drop_rate": 0,
            "notes": "Cayo Perico Win-Bonus 150k.",
        },
    }


def _is_admin(member: discord.Member | discord.User) -> bool:
    if isinstance(member, discord.Member):
        if member.guild_permissions.administrator:
            return True
        if ADMIN_ROLE_ID and any(r.id == int(ADMIN_ROLE_ID) for r in member.roles):
            return True
    return False


class RatesDefaultsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="rates_apply_defaults", description="(Admin) Setzt/aktualisiert Standard-Raten laut Eventliste.")
    async def apply_defaults(self, itx: discord.Interaction):
        if not _is_admin(itx.user):
            await itx.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return
        await itx.response.defer(ephemeral=True)

        data = _defaults()
        conn = _db()
        try:
            _ensure_rates_table(conn)
            inserted = 0
            updated = 0
            for etype, vals in data.items():
                # Upsert
                cur = conn.execute("SELECT 1 FROM rates WHERE event_type=?", (etype,)).fetchone()
                cols = ["event_type"] + list(vals.keys())
                placeholders = ",".join("?" * len(cols))
                if cur is None:
                    conn.execute(
                        f"INSERT INTO rates({','.join(cols)}) VALUES({placeholders})",
                        (etype, *vals.values())
                    )
                    inserted += 1
                else:
                    sets = ",".join([f"{k}=?" for k in vals.keys()])
                    conn.execute(
                        f"UPDATE rates SET {sets} WHERE event_type=?",
                        (*vals.values(), etype)
                    )
                    updated += 1
            conn.commit()

            # hübsche Ausgabe
            lines = [f"✅ Defaults angewendet: {inserted} neu, {updated} aktualisiert.", "", "**Wichtige Hinweise**"]
            lines.append("• *Bizwar* Kill-Win ist als **50k** gesetzt (Range war 50k–250k). Passe bei Bedarf mit `/set_rate` an.")
            lines.append("• *State Control* Anfahrt ist **50k–250k (Range)** → als `travel_min/travel_max` gespeichert.")
            lines.append("• *Hafen/Werft* hat `drop_rate=70k` (pro Drop).")
            await itx.followup.send("\n".join(lines), ephemeral=True)

        finally:
            conn.close()

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="rates_show", description="Zeigt die gespeicherten Raten zu einem Eventtyp.")
    @app_commands.describe(event_type="z.B. bizwar, rpfabrik, waffenfabrik, 40er ...")
    async def rates_show(self, itx: discord.Interaction, event_type: str):
        await itx.response.defer(ephemeral=True)
        et = event_type.strip().lower()
        conn = _db()
        try:
            row = conn.execute("SELECT * FROM rates WHERE event_type=?", (et,)).fetchone()
            if not row:
                await itx.followup.send(f"Keine Raten für **{et}** gefunden.", ephemeral=True)
                return
            emb = discord.Embed(title=f"Raten: {et}", color=getattr(cfg, "THEME_COLOR_PRIMARY", 0x2b2d31))
            for k in row.keys():
                if k == "event_type": 
                    continue
                v = row[k]
                if isinstance(v, int) and v > 0:
                    emb.add_field(name=k, value=f"${v:,}".replace(",", "."), inline=True)
                elif isinstance(v, str) and v:
                    emb.add_field(name=k, value=v, inline=False)
                else:
                    emb.add_field(name=k, value=str(v), inline=True)
            await itx.followup.send(embed=emb, ephemeral=True)
        finally:
            conn.close()


async def setup(bot: commands.Bot):
    await bot.add_cog(RatesDefaultsCog(bot))
