# cogs/payout.py
# LIVE-Auszahlung (nur offene Beträge) + Profil + Admin-Aktionen
from __future__ import annotations

import asyncio
from typing import Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands

from core.config import (
    FAM_LOGO_URL,
    PAYOUT_CHANNEL_ID,
    GUILD_OBJ,
    THEME_COLOR_PRIMARY,
    ADMIN_ROLE_ID,
)
from core.db import db
from core.utils import fmt_money, utcnow, now_local, is_owner

# 3 Spalten x 4 Reihen
PAGE_SIZE = 12


# -------------------------
# kleine Helfer
# -------------------------
def has_admin(member: discord.Member) -> bool:
    """Owner oder ADMIN_ROLE_ID."""
    if is_owner(member):
        return True
    try:
        return any(r.id == int(ADMIN_ROLE_ID) for r in getattr(member, "roles", []))
    except Exception:
        return False


def ensure_schema():
    """Sicherstellen, dass payouts-Tabelle und Spalten existieren."""
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                reason TEXT,
                created_at TEXT,
                paid INTEGER DEFAULT 0,
                paid_at TEXT
            )
            """
        )
        # Migrations (idempotent)
        try:
            conn.execute("ALTER TABLE payouts ADD COLUMN paid INTEGER DEFAULT 0")
        except Exception:
            pass
        try:
            conn.execute("ALTER TABLE payouts ADD COLUMN paid_at TEXT")
        except Exception:
            pass
        conn.commit()


# =========================
# View: Pagination + Buttons (Live-Embed)
# =========================
class PagedPayoutView(discord.ui.View):
    def __init__(self, parent: "PayoutCog", page: int = 0):
        super().__init__(timeout=None)
        self.parent = parent
        self.page = page

    async def _update(self, itx: discord.Interaction, delta: int = 0):
        self.page = max(0, self.page + delta)
        ch = itx.channel
        if not isinstance(ch, discord.TextChannel):
            await itx.response.defer()
            return
        if not self.parent.message_id:
            await itx.response.defer()
            return

        try:
            msg = await ch.fetch_message(self.parent.message_id)
            emb, new_page, total_pages = await self.parent.build_embed(
                itx.guild, page=self.page
            )
            self.page = new_page
            for child in self.children:
                if isinstance(child, discord.ui.Button):
                    if child.custom_id == "payout_prev":
                        child.disabled = self.page <= 0
                    if child.custom_id == "payout_next":
                        child.disabled = self.page >= total_pages - 1
            await msg.edit(embed=emb, view=self)
            await itx.response.defer()
        except Exception:
            await itx.response.defer()

    @discord.ui.button(
        label="◀︎", style=discord.ButtonStyle.secondary, custom_id="payout_prev"
    )
    async def prev(self, itx: discord.Interaction, _: discord.ui.Button):
        await self._update(itx, delta=-1)

    @discord.ui.button(
        label="aktualisieren",
        style=discord.ButtonStyle.primary,
        custom_id="payout_refresh",
    )
    async def refresh(self, itx: discord.Interaction, _: discord.ui.Button):
        await self._update(itx, delta=0)

    @discord.ui.button(
        label="▶︎", style=discord.ButtonStyle.secondary, custom_id="payout_next"
    )
    async def next(self, itx: discord.Interaction, _: discord.ui.Button):
        await self._update(itx, delta=1)

    @discord.ui.button(
        label="Meine Auszahlungen",
        style=discord.ButtonStyle.success,
        custom_id="payout_me_btn",
    )
    async def me(self, itx: discord.Interaction, _: discord.ui.Button):
        # gleiche Profilkarte wie /payout_me
        if hasattr(self.parent, "send_profile_embed"):
            await self.parent.send_profile_embed(itx, target=itx.user)
        else:
            with db() as conn:
                total_open = conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE user_id=? AND COALESCE(paid,0)=0",
                    (itx.user.id,),
                ).fetchone()[0]
            await itx.response.send_message(
                f"Deine offenen Auszahlungen: **{fmt_money(int(total_open))}**",
                ephemeral=True,
            )


# ===== Profil-Ansicht (Buttons) =====
class ProfileView(discord.ui.View):
    def __init__(self, target_id: int):
        super().__init__(timeout=120)
        self.target_id = target_id

    @discord.ui.button(
        label="alle Auszahlungen",
        style=discord.ButtonStyle.secondary,
        custom_id="prof_payouts",
    )
    async def all_payouts(self, itx: discord.Interaction, _: discord.ui.Button):
        with db() as conn:
            rows = conn.execute(
                "SELECT amount, reason, created_at, COALESCE(paid,0) AS paid "
                "FROM payouts WHERE user_id=? ORDER BY created_at DESC LIMIT 30",
                (self.target_id,),
            ).fetchall()
        if not rows:
            await itx.response.send_message(
                "Keine Auszahlungen gefunden.", ephemeral=True
            )
            return
        lines = []
        for r in rows:
            amt = fmt_money(int(r["amount"]))
            reason = (r["reason"] or "—").strip()
            when = r["created_at"] or ""
            status = "✅ bezahlt" if int(r["paid"]) else "⏳ offen"
            lines.append(f"• {amt} — {reason} — {when} ({status})")
        await itx.response.send_message("\n".join(lines[:30]), ephemeral=True)

    @discord.ui.button(
        label="Statistik", style=discord.ButtonStyle.primary, custom_id="prof_stats"
    )
    async def stats(self, itx: discord.Interaction, _: discord.ui.Button):
        with db() as conn:
            total_open = conn.execute(
                "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE user_id=? AND COALESCE(paid,0)=0",
                (self.target_id,),
            ).fetchone()[0]
            total_paid = conn.execute(
                "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE user_id=? AND COALESCE(paid,0)=1",
                (self.target_id,),
            ).fetchone()[0]
        lines = [
            f"• **Offen:** {fmt_money(int(total_open))}",
            f"• **Bereits bezahlt:** {fmt_money(int(total_paid))}",
        ]
        await itx.response.send_message("\n".join(lines), ephemeral=True)


# ================
# Cog: Payout
# ================
class PayoutCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.message_id: Optional[int] = None
        self.current_page_by_guild: dict[int, int] = {}
        self._ready_done: bool = False  # verhindert doppeltes Ausführen

    async def cog_load(self):
        # Schema sicherstellen – das geht schon beim Laden
        ensure_schema()

    @commands.Cog.listener()
    async def on_ready(self):
        # Hier sind wir sicher eingeloggt; keine Nutzung von bot.loop nötig
        if self._ready_done:
            return
        self._ready_done = True
        try:
            guild = self.bot.get_guild(GUILD_OBJ.id) if hasattr(GUILD_OBJ, "id") else None
            if guild:
                await self.ensure_live_embed(guild)
        except Exception:
            pass

    # ---------- gemeinsame Profilkarte ----------
    async def send_profile_embed(
        self, itx: discord.Interaction, *, target: discord.Member
    ):
        uid = target.id
        with db() as conn:
            total_open = int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE user_id=? AND COALESCE(paid,0)=0",
                    (uid,),
                ).fetchone()[0]
            )
            total_paid = int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE user_id=? AND COALESCE(paid,0)=1",
                    (uid,),
                ).fetchone()[0]
            )
            last_payouts = conn.execute(
                "SELECT amount, reason, created_at, COALESCE(paid,0) AS paid "
                "FROM payouts WHERE user_id=? ORDER BY created_at DESC LIMIT 5",
                (uid,),
            ).fetchall()

        emb = discord.Embed(
            title=f"{target.display_name} ({target.id})", color=THEME_COLOR_PRIMARY
        )
        emb.set_author(name=str(target), icon_url=target.display_avatar.url)
        if FAM_LOGO_URL:
            emb.set_thumbnail(url=FAM_LOGO_URL)

        if last_payouts:
            lines = []
            for r in last_payouts:
                amt = fmt_money(int(r["amount"]))
                reason = r["reason"] or "—"
                when = r["created_at"] or ""
                status = "✅ bezahlt" if int(r["paid"]) else "⏳ offen"
                lines.append(f"• {amt} — {reason} — {when} ({status})")
            emb.add_field(
                name="💰 Letzte Auszahlungen", value="\n".join(lines), inline=False
            )
        else:
            emb.add_field(name="💰 Keine Auszahlungen", value="—", inline=False)

        emb.add_field(name="Offen", value=f"**{fmt_money(total_open)}**", inline=True)
        emb.add_field(name="Bezahlt", value=f"**{fmt_money(total_paid)}**", inline=True)
        emb.set_footer(text="Profilansicht • nur für dich sichtbar")
        view = ProfileView(uid)
        await itx.response.send_message(embed=emb, view=view, ephemeral=True)

    # ---------- Slash-Commands ----------
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(
        name="payout_live",
        description="Live-Auszahlungs-Embed (offene Beträge) anzeigen/erzeugen",
    )
    async def payout_live(self, itx: discord.Interaction):
        await itx.response.defer(ephemeral=True)
        if itx.guild_id is not None:
            self.current_page_by_guild[itx.guild_id] = 0
        await self.ensure_live_embed(itx.guild)
        await itx.followup.send("Live-Embed aktiv.", ephemeral=True)

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(
        name="payout_me", description="Dein Profil: Auszahlungen & Statistik"
    )
    async def payout_me(
        self, itx: discord.Interaction, user: Optional[discord.Member] = None
    ):
        target: discord.Member = user or itx.user
        await self.send_profile_embed(itx, target=target)

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(
        name="hinzufuegenauszahlung",
        description="Manuelle Auszahlung hinzufügen (Admin/Owner)",
    )
    @app_commands.describe(
        amount="Betrag in $ (negativ = Abzug/Sanktion)",
        user="Optional: für wen (Standard: du selbst)",
        reason="Grund/Notiz",
    )
    async def hinzufuegenauszahlung(
        self,
        itx: discord.Interaction,
        amount: int,
        user: Optional[discord.Member] = None,
        reason: Optional[str] = None,
    ):
        if not isinstance(itx.user, discord.Member) or not has_admin(itx.user):
            await itx.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return
        target = user or itx.user
        with db() as conn:
            conn.execute(
                "INSERT INTO payouts(user_id, amount, reason, created_at, paid) VALUES(?,?,?,?,0)",
                (target.id, int(amount), (reason or "manuell"), utcnow().isoformat()),
            )
            conn.commit()
        await itx.response.send_message(
            f"✅ {fmt_money(int(amount))} für {target.mention} hinzugefügt (offen).",
            ephemeral=True,
        )
        await self.refresh_live_embed(itx.guild)

    # *** offene Auszahlungen als 'bezahlt' markieren (User) ***
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(
        name="auszahlung_bekommen",
        description="Markiert alle offenen Auszahlungen eines Users als ausbezahlt",
    )
    @app_commands.describe(user="Mitglied, das ausgezahlt wurde")
    async def auszahlung_bekommen(self, itx: discord.Interaction, user: discord.Member):
        if not isinstance(itx.user, discord.Member) or not has_admin(itx.user):
            await itx.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return

        with db() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(amount),0), COUNT(*) FROM payouts WHERE user_id=? AND COALESCE(paid,0)=0",
                (user.id,),
            ).fetchone()
            total_open = int(row[0] or 0)
            count_open = int(row[1] or 0)
            if count_open == 0:
                await itx.response.send_message(
                    f"ℹ️ {user.mention} hat aktuell **keine** offenen Auszahlungen.",
                    ephemeral=True,
                )
                return
            now_iso = utcnow().isoformat()
            conn.execute(
                "UPDATE payouts SET paid=1, paid_at=? WHERE user_id=? AND COALESCE(paid,0)=0",
                (now_iso, user.id),
            )
            conn.commit()

        await itx.response.send_message(
            f"✅ **{user.mention}**: {count_open} Position(en) als *bezahlt* markiert — Summe {fmt_money(total_open)}.",
            ephemeral=True,
        )
        await self.refresh_live_embed(itx.guild)
        try:
            await user.send(
                f"💸 Deine Auszahlungen wurden als *bezahlt* markiert: {fmt_money(total_open)} (aus {count_open} Positionen)."
            )
        except Exception:
            pass

    # *** systemweit alle offenen Posten als bezahlt markieren (Reset) ***
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(
        name="auszahlungen_reset",
        description="Markiert ALLE offenen Auszahlungen serverweit als ausbezahlt",
    )
    async def auszahlungen_reset(self, itx: discord.Interaction):
        if not isinstance(itx.user, discord.Member) or not has_admin(itx.user):
            await itx.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return
        with db() as conn:
            total = int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE COALESCE(paid,0)=0"
                ).fetchone()[0]
                or 0
            )
            count_rows = int(
                conn.execute(
                    "SELECT COUNT(*) FROM payouts WHERE COALESCE(paid,0)=0"
                ).fetchone()[0]
                or 0
            )
            now_iso = utcnow().isoformat()
            conn.execute(
                "UPDATE payouts SET paid=1, paid_at=? WHERE COALESCE(paid,0)=0",
                (now_iso,),
            )
            conn.commit()
        await itx.response.send_message(
            f"✅ Reset: {count_rows} offene Positionen als *bezahlt* markiert — Summe {fmt_money(total)}.",
            ephemeral=True,
        )
        await self.refresh_live_embed(itx.guild)

    # *** Übersicht offene Auszahlungen ***
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(
        name="offene_auszahlungen",
        description="Zeigt offene Auszahlungen (optional: nur für einen User)",
    )
    async def offene_auszahlungen(
        self, itx: discord.Interaction, user: Optional[discord.Member] = None
    ):
        await itx.response.defer(ephemeral=True)
        if user:
            with db() as conn:
                rows = conn.execute(
                    "SELECT amount, reason, created_at FROM payouts WHERE user_id=? AND COALESCE(paid,0)=0 ORDER BY created_at ASC",
                    (user.id,),
                ).fetchall()
                total = conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE user_id=? AND COALESCE(paid,0)=0",
                    (user.id,),
                ).fetchone()[0]
            if not rows:
                await itx.followup.send(
                    f"ℹ️ {user.mention} hat keine offenen Auszahlungen.",
                    ephemeral=True,
                )
                return
            lines = [
                f"• {fmt_money(int(r['amount']))} — {(r['reason'] or '—')} — {(r['created_at'] or '')}"
                for r in rows
            ]
            lines.append(f"\n**Summe offen:** {fmt_money(int(total))}")
            await itx.followup.send("\n".join(lines[:30]), ephemeral=True)
        else:
            with db() as conn:
                rows = conn.execute(
                    "SELECT user_id, COALESCE(SUM(amount),0) AS total "
                    "FROM payouts WHERE COALESCE(paid,0)=0 "
                    "GROUP BY user_id HAVING total>0 ORDER BY total DESC LIMIT 25"
                ).fetchall()
                grand = conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE COALESCE(paid,0)=0"
                ).fetchone()[0]
            if not rows:
                await itx.followup.send(
                    "🎉 Es gibt aktuell **keine** offenen Auszahlungen.",
                    ephemeral=True,
                )
                return
            out = [f"**Gesamt offen:** {fmt_money(int(grand))}\n"]
            for r in rows:
                uid = int(r["user_id"])
                total = int(r["total"])
                out.append(f"• <@{uid}> — **{fmt_money(total)}**")
            await itx.followup.send("\n".join(out), ephemeral=True)

    # ---------- Live-Embed Handling ----------
    async def ensure_live_embed(self, guild: discord.Guild):
        if guild is None:
            return
        ch = guild.get_channel(PAYOUT_CHANNEL_ID)
        if not isinstance(ch, discord.TextChannel):
            return

        page = self.current_page_by_guild.get(guild.id, 0)
        emb, page, total_pages = await self.build_embed(guild, page=page)
        view = PagedPayoutView(self, page=page)
        for child in view.children:
            if isinstance(child, discord.ui.Button):
                if child.custom_id == "payout_prev":
                    child.disabled = page <= 0
                if child.custom_id == "payout_next":
                    child.disabled = page >= total_pages - 1

        if self.message_id:
            try:
                msg = await ch.fetch_message(self.message_id)
                await msg.edit(embed=emb, view=view)
                return
            except Exception:
                self.message_id = None

        msg = await ch.send(embed=emb, view=view)
        self.message_id = msg.id

    async def refresh_live_embed(self, guild: discord.Guild):
        ch = guild.get_channel(PAYOUT_CHANNEL_ID) if guild else None
        if not isinstance(ch, discord.TextChannel):
            return
        await self.ensure_live_embed(guild)

    # =========== Embed-Builder ===========
    def _user_field(self, member: discord.Member | None, user_id: int) -> Tuple[str, str]:
        """
        Feldaufbau für die Kachel:
        - Feldtitel = Betrag (fett)
        - Feldwert  = "Name | `ID`\n@Mention"
        """
        name = (member.display_name if member else "Unbekannt").strip()
        value = f"{name} | `{user_id}`\n<@{user_id}>"
        return ("", value)

    async def build_embed(self, guild: discord.Guild, *, page: int = 0):
        with db() as conn:
            total_all_open = int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM payouts WHERE COALESCE(paid,0)=0"
                ).fetchone()[0]
            )
            rows_all = conn.execute(
                "SELECT user_id, COALESCE(SUM(amount),0) AS total "
                "FROM payouts WHERE COALESCE(paid,0)=0 "
                "GROUP BY user_id HAVING total>0 ORDER BY total DESC"
            ).fetchall()

        total_users = len(rows_all)
        total_pages = max(1, (total_users + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(0, min(page, total_pages - 1))
        self.current_page_by_guild[guild.id] = page
        start = page * PAGE_SIZE
        chunk = rows_all[start : start + PAGE_SIZE]

        emb = discord.Embed(title="💰 LIVE Auszahlung (offen)", color=THEME_COLOR_PRIMARY)
        if FAM_LOGO_URL:
            emb.set_thumbnail(url=FAM_LOGO_URL)
        emb.add_field(name="Offen gesamt", value=fmt_money(total_all_open), inline=False)

        if chunk:
            for r in chunk:
                uid = int(r["user_id"])
                amt = int(r["total"] or 0)
                member = guild.get_member(uid)
                field_name, field_value = self._user_field(member, uid)
                field_name = f"**{fmt_money(amt)}**"
                emb.add_field(name=field_name, value=field_value, inline=True)

            # Kacheln bündig machen (3 pro Zeile)
            missing = (3 - (len(chunk) % 3)) % 3
            for _ in range(missing):
                emb.add_field(name="\u200b", value="\u200b", inline=True)
        else:
            emb.add_field(
                name="Rangliste", value="Keine offenen Auszahlungen vorhanden.", inline=False
            )

        emb.set_footer(
            text=f"Update: {now_local().strftime('%H:%M:%S')} • Seite {page+1}/{total_pages}"
        )
        return emb, page, total_pages


async def setup(bot: commands.Bot):
    await bot.add_cog(PayoutCog(bot))
