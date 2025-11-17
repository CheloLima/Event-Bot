# cogs/admin_panel.py
from __future__ import annotations

import json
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

SETTINGS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
)
"""

def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

def set_setting(key: str, value: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        conn.commit()

# ---------- Modals ----------
class ChannelsModal(discord.ui.Modal, title="Channels konfigurieren"):
    announce_id  = discord.ui.TextInput(label="ANNOUNCE_CHANNEL_ID", placeholder="Zahl", required=False)
    payout_id    = discord.ui.TextInput(label="PAYOUT_CHANNEL_ID",   placeholder="Zahl", required=False)
    history_id   = discord.ui.TextInput(label="EVENT_HISTORY_CHANNEL_ID", placeholder="Zahl", required=False)

    def __init__(self, parent_view: "AdminPanelView"):
        super().__init__()
        self.parent_view = parent_view

    async def on_submit(self, itx: discord.Interaction):
        try:
            if str(self.announce_id.value).strip():
                set_setting("ANNOUNCE_CHANNEL_ID", str(int(str(self.announce_id.value).strip())))
            if str(self.payout_id.value).strip():
                set_setting("PAYOUT_CHANNEL_ID", str(int(str(self.payout_id.value).strip())))
            if str(self.history_id.value).strip():
                set_setting("EVENT_HISTORY_CHANNEL_ID", str(int(str(self.history_id.value).strip())))
        except ValueError:
            await itx.response.send_message("❌ Ungültige Zahl bei einer Channel-ID.", ephemeral=True); return
        await itx.response.send_message("✅ Channels gespeichert.", ephemeral=True)
        await self.parent_view.refresh_panel(itx)

class GeminiModal(discord.ui.Modal, title="Gemini konfigurieren"):
    api_key  = discord.ui.TextInput(label="GEMINI_API_KEY (AIza…)", required=False)
    model    = discord.ui.TextInput(label="GEMINI_MODEL", default="gemini-1.5-flash", required=False)
    fam_name = discord.ui.TextInput(label="TARGET_FAMILY_NAME", default="BACARDI", required=False)

    def __init__(self, parent_view: "AdminPanelView"):
        super().__init__()
        self.parent_view = parent_view

    async def on_submit(self, itx: discord.Interaction):
        if str(self.api_key.value).strip():
            set_setting("GEMINI_API_KEY", str(self.api_key.value).strip())
        if str(self.model.value).strip():
            set_setting("GEMINI_MODEL", str(self.model.value).strip())
        if str(self.fam_name.value).strip():
            set_setting("TARGET_FAMILY_NAME", str(self.fam_name.value).strip())
        await itx.response.send_message("✅ Gemini-Einstellungen gespeichert.", ephemeral=True)
        await self.parent_view.refresh_panel(itx)

class ThreadsModal(discord.ui.Modal, title="Event-Threads konfigurieren"):
    help_text = "Pro Zeile: alias=thread_id (alias: bizwar, rpfabrik, waffenfabrik, ekz, weinberge, 50er, 40er)"
    mapping   = discord.ui.TextInput(label="Mapping", style=discord.TextStyle.paragraph, placeholder=help_text, required=False)

    def __init__(self, parent_view: "AdminPanelView"):
        super().__init__()
        self.parent_view = parent_view

    async def on_submit(self, itx: discord.Interaction):
        raw = str(self.mapping.value).strip()
        if not raw:
            await itx.response.send_message("ℹ️ Keine Änderung.", ephemeral=True); return
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        m: dict[str, str] = {}
        for ln in lines:
            if "=" not in ln:
                await itx.response.send_message(f"❌ Ungültig: `{ln}` (alias=thread_id)", ephemeral=True); return
            alias, tid = [x.strip() for x in ln.split("=", 1)]
            try:
                m[alias.lower()] = str(int(tid))
            except ValueError:
                await itx.response.send_message(f"❌ Ungültige Thread-ID: `{tid}`", ephemeral=True); return
        set_setting("EVENT_THREAD_MAP", json.dumps(m))
        await itx.response.send_message("✅ Threads gespeichert.", ephemeral=True)
        await self.parent_view.refresh_panel(itx)

# ---------- Panel-View ----------
class AdminPanelView(discord.ui.View):
    def __init__(self, cog: "AdminPanelCog"):
        super().__init__(timeout=300)
        self.cog = cog

    async def refresh_panel(self, itx: discord.Interaction):
        emb = self.cog.build_panel_embed(itx.user)  # type: ignore
        await itx.message.edit(embed=emb, view=self)  # type: ignore

    @discord.ui.button(label="Channels setzen", style=discord.ButtonStyle.primary, emoji="🧭")
    async def btn_channels(self, itx: discord.Interaction, _: discord.ui.Button):
        if not self.cog.check_admin(itx.user):  # type: ignore
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True); return
        await itx.response.send_modal(ChannelsModal(self))

    @discord.ui.button(label="Gemini setzen", style=discord.ButtonStyle.success, emoji="🧠")
    async def btn_gemini(self, itx: discord.Interaction, _: discord.ui.Button):
        if not self.cog.check_admin(itx.user):  # type: ignore
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True); return
        await itx.response.send_modal(GeminiModal(self))

    @discord.ui.button(label="Threads setzen", style=discord.ButtonStyle.secondary, emoji="🧵")
    async def btn_threads(self, itx: discord.Interaction, _: discord.ui.Button):
        if not self.cog.check_admin(itx.user):  # type: ignore
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True); return
        await itx.response.send_modal(ThreadsModal(self))

    @discord.ui.button(label="Cogs reload", style=discord.ButtonStyle.danger, emoji="🔁")
    async def btn_reload(self, itx: discord.Interaction, _: discord.ui.Button):
        if not self.cog.check_admin(itx.user):  # type: ignore
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True); return
        await itx.response.defer(ephemeral=True, thinking=True)
        for ext in ("cogs.logwatch_gemini", "cogs.payout"):
            try:
                await self.cog.bot.reload_extension(ext)
            except commands.ExtensionNotLoaded:
                try:
                    await self.cog.bot.load_extension(ext)
                except Exception:
                    pass
            except Exception:
                pass
        await itx.followup.send("✅ Cogs neu geladen.", ephemeral=True)
        try:
            await self.refresh_panel(itx)
        except Exception:
            pass

# ---------- Cog ----------
class AdminPanelCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        with db() as conn:
            conn.execute(SETTINGS_TABLE_SQL)
            conn.commit()

    def check_admin(self, user: discord.abc.User) -> bool:
        if not isinstance(user, discord.Member):
            return False
        return any(r.id == ADMIN_ROLE_ID for r in user.roles)

    def build_panel_embed(self, user: discord.abc.User) -> discord.Embed:
        emb = discord.Embed(
            title="🛠️ Admin-Panel",
            description="Konfiguriere Bot-Einstellungen. Nur sichtbar für Admins.",
            color=THEME_COLOR_PRIMARY,
        )
        emb.add_field(
            name="Channels",
            value=(
                f"• ANNOUNCE_CHANNEL_ID: `{get_setting('ANNOUNCE_CHANNEL_ID','—')}`\n"
                f"• PAYOUT_CHANNEL_ID:   `{get_setting('PAYOUT_CHANNEL_ID','—')}`\n"
                f"• EVENT_HISTORY_CHANNEL_ID: `{get_setting('EVENT_HISTORY_CHANNEL_ID','—')}`"
            ),
            inline=False,
        )
        gk = get_setting("GEMINI_API_KEY")
        gm = get_setting("GEMINI_MODEL", "gemini-1.5-flash")
        tf = get_setting("TARGET_FAMILY_NAME", "BACARDI")
        emb.add_field(
            name="Gemini",
            value=f"• MODEL: `{gm}`\n• FAMILY: `{tf}`\n• API_KEY: `{'gesetzt' if gk else '—'}`",
            inline=False,
        )
        raw = get_setting("EVENT_THREAD_MAP", "{}")
        try:
            mapping = json.loads(raw or "{}")
            if isinstance(mapping, dict) and mapping:
                lines = [f"• {k} → `{v}`" for k, v in mapping.items()]
                emb.add_field(name="Event-Threads", value="\n".join(lines), inline=False)
            else:
                emb.add_field(name="Event-Threads", value="—", inline=False)
        except Exception:
            emb.add_field(name="Event-Threads", value="(Parsing-Fehler)", inline=False)

        emb.set_footer(text=f"Nur sichtbar für: {user}")
        return emb

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="admin_panel", description="Admin-Panel öffnen")
    async def admin_panel_cmd(self, itx: discord.Interaction):
        if not self.check_admin(itx.user):  # type: ignore
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True); return
        view = AdminPanelView(self)
        emb = self.build_panel_embed(itx.user)  # type: ignore
        await itx.response.send_message(embed=emb, view=view, ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(AdminPanelCog(bot))
