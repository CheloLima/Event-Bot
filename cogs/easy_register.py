# cogs/easy_register.py
from __future__ import annotations

import contextlib
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

# Konfig laden
from core.config import GUILD_ID, GUILD_OBJ, THEME_COLOR_PRIMARY
import core.config as cfg

# ==== DB Wrapper ====
try:
    from core.db import db
except Exception:
    # Fallback: sehr einfacher DB-Wrapper, falls core.db noch nicht existiert
    import sqlite3
    class _DBCtx:
        def __init__(self, path: str = getattr(cfg, "DB_PATH", "regbot.db")):
            self.path = path
            self.conn: Optional[sqlite3.Connection] = None
        def __enter__(self):
            self.conn = sqlite3.connect(self.path)
            self.conn.row_factory = sqlite3.Row
            return self.conn
        def __exit__(self, exc_type, exc, tb):
            if self.conn:
                if exc is None:
                    self.conn.commit()
                self.conn.close()
    def db():
        return _DBCtx(getattr(cfg, "DB_PATH", "regbot.db"))

# ==== Optionale Konfigs / Fallbacks ====
REGISTRATION_LOG_CHANNEL_ID: Optional[int] = getattr(cfg, "REGISTRATION_LOG_CHANNEL_ID", None)
REGISTRATION_PANEL_CHANNEL_ID: Optional[int] = getattr(cfg, "REGISTRATION_PANEL_CHANNEL_ID", None)
if REGISTRATION_LOG_CHANNEL_ID is None:
    REGISTRATION_LOG_CHANNEL_ID = getattr(cfg, "EVENT_HISTORY_CHANNEL_ID", None)

ADMIN_ROLE_ID: Optional[int] = getattr(cfg, "ADMIN_ROLE_ID", None)

# Deine beiden Rollen nach erfolgreicher Registrierung:
REGISTERED_ROLE_ID_PRIMARY: Optional[int] = getattr(cfg, "REGISTERED_ROLE_ID_PRIMARY", 1410626526885445674)
REGISTERED_ROLE_ID_SECONDARY: Optional[int] = getattr(cfg, "REGISTERED_ROLE_ID_SECONDARY", 1410626541078974494)
REGISTERED_ROLE_ID_LEGACY: Optional[int] = getattr(cfg, "REGISTERED_ROLE_ID", None)

def _roles_to_add() -> list[int]:
    out: list[int] = []
    for r in (REGISTERED_ROLE_ID_LEGACY, REGISTERED_ROLE_ID_PRIMARY, REGISTERED_ROLE_ID_SECONDARY):
        if r:
            try:
                out.append(int(r))
            except Exception:
                pass
    return list(dict.fromkeys(out))

# ========= DB =========
CREATE_USERS_TABLE = """
CREATE TABLE IF NOT EXISTS registrations_users (
    user_id     INTEGER PRIMARY KEY,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    state_id    TEXT NOT NULL,
    full_name   TEXT NOT NULL,   -- "Vorname Nachname"
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    registrar   INTEGER
);
"""

CREATE_PANEL_TABLE = """
CREATE TABLE IF NOT EXISTS easyreg_panel (
    id         INTEGER PRIMARY KEY CHECK(id=1),
    channel_id INTEGER,
    message_id INTEGER
);
"""

def migrate_users_table():
    with db() as conn:
        cols = []
        try:
            rows = conn.execute("PRAGMA table_info(registrations_users)").fetchall()
            cols = [r["name"] for r in rows]
        except Exception:
            pass
        if "state_id" not in cols:
            with contextlib.suppress(Exception):
                conn.execute("ALTER TABLE registrations_users ADD COLUMN state_id TEXT NOT NULL DEFAULT ''")
        if "full_name" not in cols:
            with contextlib.suppress(Exception):
                conn.execute("ALTER TABLE registrations_users ADD COLUMN full_name TEXT NOT NULL DEFAULT ''")
        conn.commit()

# ========= Helpers =========
def is_admin_or_owner(user: discord.abc.User) -> bool:
    if isinstance(user, discord.Member):
        if user.guild_permissions.administrator:
            return True
        if ADMIN_ROLE_ID and any(r.id == ADMIN_ROLE_ID for r in user.roles):
            return True
    return False

def safe_fullname(first: str, last: str) -> str:
    fn = " ".join(first.split()).strip()
    ln = " ".join(last.split()).strip()
    full = f"{fn} {ln}".strip()
    return full or "Unbekannt"

def format_nick(full_name: str, state_id: str) -> str:
    """ 'Vorname Nachname | 123865' mit max 32 Zeichen """
    core = f"{full_name} | {state_id}"
    if len(core) <= 32:
        return core
    suffix = f" | {state_id}"
    max_name_len = 32 - len(suffix)
    if max_name_len <= 1:
        return suffix.strip()[:32]
    short_name = full_name[:max_name_len].rstrip()
    return f"{short_name}{suffix}"

ID_CLEAN_RE = re.compile(r"[^\d]+")
def sanitize_state_id(raw: str) -> str:
    cleaned = ID_CLEAN_RE.sub("", str(raw))
    return cleaned[:12] if len(cleaned) > 12 else cleaned

def default_panel_embed() -> discord.Embed:
    emb = discord.Embed(
        title="👤 Registrierung",
        description=(
            "Bitte klicke auf **Jetzt registrieren** und trage **Vorname**, **Nachname** und **ID** (z. B. `123865`) ein.\n\n"
            "• Dein **Nickname** wird zu `Vorname Nachname | ID` gesetzt.\n"
            "• Du erhältst die **Familien-Rollen**.\n"
            "• Es wird ein **Log-Eintrag** erstellt."
        ),
        color=THEME_COLOR_PRIMARY
    )
    with contextlib.suppress(Exception):
        thumb = getattr(cfg, "FAM_LOGO_URL", "")
        if thumb:
            emb.set_thumbnail(url=thumb)
    return emb

# ========= Modal =========
class RegisterModal(discord.ui.Modal, title="Registrierung"):
    first_name = discord.ui.TextInput(label="Vorname", placeholder="Philipp", max_length=24, required=True)
    last_name  = discord.ui.TextInput(label="Nachname", placeholder="Tutuh", max_length=24, required=True)
    state_id   = discord.ui.TextInput(label="ID (nur Ziffern)", placeholder="123865", max_length=16, required=True)

    def __init__(self, parent: "EasyRegisterCog"):
        super().__init__(timeout=None)
        self.parent = parent

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Nur in einer Guild möglich.", ephemeral=True)
            return

        member: discord.Member = interaction.user
        guild = member.guild

        full_name = safe_fullname(str(self.first_name.value), str(self.last_name.value))
        state_id  = sanitize_state_id(str(self.state_id.value))
        if not state_id:
            await interaction.response.send_message("❌ Ungültige ID – bitte nur Ziffern.", ephemeral=True)
            return

        # Speichern
        from datetime import datetime, timezone
        now_iso = datetime.now(timezone.utc).isoformat()
        with db() as conn:
            conn.execute(CREATE_USERS_TABLE)
            conn.execute(
                "INSERT INTO registrations_users(user_id, first_name, last_name, state_id, full_name, created_at, updated_at, registrar) "
                "VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET first_name=excluded.first_name, last_name=excluded.last_name, "
                "state_id=excluded.state_id, full_name=excluded.full_name, updated_at=excluded.updated_at",
                (member.id, str(self.first_name.value).strip(), str(self.last_name.value).strip(),
                 state_id, full_name, now_iso, now_iso, interaction.user.id)
            )

        # Nickname setzen
        nick = format_nick(full_name, state_id)
        nick_changed = True
        try:
            await member.edit(nick=nick, reason="Registrierung")
        except Exception:
            nick_changed = False

        # Rollen zuweisen
        roles_to_add = _roles_to_add()
        added: list[str] = []
        for rid in roles_to_add:
            role = guild.get_role(int(rid))
            if role and role not in member.roles:
                with contextlib.suppress(Exception):
                    await member.add_roles(role, reason="Registrierung")
                    added.append(role.mention)

        # Log in Channel (optional)
        if REGISTRATION_LOG_CHANNEL_ID:
            ch = guild.get_channel(int(REGISTRATION_LOG_CHANNEL_ID))
            if isinstance(ch, discord.TextChannel):
                emb = discord.Embed(
                    title="✅ Registrierung",
                    description=f"{member.mention} hat sich registriert.",
                    color=THEME_COLOR_PRIMARY
                )
                emb.add_field(name="Name", value=f"`{full_name}`", inline=True)
                emb.add_field(name="ID", value=f"`{state_id}`", inline=True)
                emb.add_field(name="Neuer Nick", value=f"`{nick}`", inline=False)
                if added:
                    emb.add_field(name="Vergebene Rollen", value=" ".join(added), inline=False)
                emb.add_field(name="User-ID", value=f"`{member.id}`", inline=False)
                emb.set_footer(text=f"von: {member} • {member.id}")
                with contextlib.suppress(Exception):
                    await ch.send(embed=emb)

        msg = f"✅ Registriert als **{full_name}** mit **ID {state_id}**.\nDein Nickname ist jetzt: `{nick}`"
        if added:
            msg += f"\nRollen vergeben: {' '.join(added)}"
        if not nick_changed:
            msg += "\n⚠️ Konnte deinen Nickname nicht ändern (fehlende Rechte)."
        await interaction.response.send_message(msg, ephemeral=True)

# ========= View (persistente Buttons) =========
class RegisterView(discord.ui.View):
    def __init__(self, parent: "EasyRegisterCog"):
        super().__init__(timeout=None)
        self.parent = parent

    @discord.ui.button(label="Jetzt registrieren", style=discord.ButtonStyle.success, emoji="📝", custom_id="easyreg_open")
    async def open_modal(self, itx: discord.Interaction, _: discord.ui.Button):
        await itx.response.send_modal(RegisterModal(self.parent))

# ========= Cog =========
class EasyRegisterCog(commands.Cog):
    """Registrierungs-Panel (Vorname, Nachname, ID) → Nickname 'Vorname Nachname | ID', Rollen, Log + Auto-Ensure."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._panel_ensured = False

    async def cog_load(self):
        with db() as conn:
            conn.execute(CREATE_USERS_TABLE)
            conn.execute(CREATE_PANEL_TABLE)
            conn.commit()
        migrate_users_table()

        # Persistente View aktivieren
        self.bot.add_view(RegisterView(self))

    # ✅ Panel erst NACH dem Login/Ready erzeugen
    @commands.Cog.listener()
    async def on_ready(self):
        if self._panel_ensured:
            return
        try:
            await self.ensure_panel()
        finally:
            self._panel_ensured = True

    async def ensure_panel(self):
        """Sorgt dafür, dass genau EINE Panel-Nachricht im konfigurierten Channel existiert."""
        panel_ch_id = REGISTRATION_PANEL_CHANNEL_ID or REGISTRATION_LOG_CHANNEL_ID
        if not panel_ch_id:
            return  # kein Zielkanal konfiguriert

        guild = self.bot.get_guild(int(GUILD_ID))
        if not guild:
            return
        ch = guild.get_channel(int(panel_ch_id))
        if not isinstance(ch, discord.TextChannel):
            return

        emb = default_panel_embed()
        view = RegisterView(self)

        # 1) Gespeicherte Message holen
        saved_msg: Optional[discord.Message] = None
        saved_id: Optional[int] = None
        with db() as conn:
            row = conn.execute("SELECT message_id, channel_id FROM easyreg_panel WHERE id=1").fetchone()
            if row:
                saved_id = int(row["message_id"])

        if saved_id:
            with contextlib.suppress(Exception):
                saved_msg = await ch.fetch_message(saved_id)

        # 2) Fallback: Pins durchsuchen
        if saved_msg is None:
            try:
                pins = await ch.pins()
                candidates = [
                    m for m in pins
                    if m.author and self.bot.user and m.author.id == self.bot.user.id
                    and m.embeds and m.embeds[0].title and "Registrierung" in (m.embeds[0].title or "")
                ]
                if candidates:
                    candidates.sort(key=lambda m: m.created_at, reverse=True)
                    saved_msg = candidates[0]
                    # Doppler entfernen
                    for extra in candidates[1:]:
                        with contextlib.suppress(Exception):
                            await extra.unpin()
                            await extra.delete()
            except Exception:
                pass

        # 3) Erstellen oder Aktualisieren
        if saved_msg is None:
            msg = await ch.send(embed=emb, view=view)
            with contextlib.suppress(Exception):
                await msg.pin()
            with db() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO easyreg_panel(id, channel_id, message_id) VALUES(1, ?, ?)",
                    (ch.id, msg.id)
                )
                conn.commit()
        else:
            with contextlib.suppress(Exception):
                await saved_msg.edit(embed=emb, view=view)
            with db() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO easyreg_panel(id, channel_id, message_id) VALUES(1, ?, ?)",
                    (ch.id, saved_msg.id)
                )
                conn.commit()

    # ---------- Slash-Commands ----------
    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="register_panel", description="Registrierungs-Panel in diesem Kanal posten (Admin).")
    @app_commands.describe(title="Überschrift (optional)", text="Beschreibungstext (optional)")
    async def register_panel(self, itx: discord.Interaction, title: Optional[str] = None, text: Optional[str] = None):
        if not is_admin_or_owner(itx.user):
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True)
            return
        ch = itx.channel
        if not isinstance(ch, discord.TextChannel):
            await itx.response.send_message("Nur in Textkanälen möglich.", ephemeral=True)
            return

        emb = default_panel_embed()
        if title:
            emb.title = title
        if text:
            emb.description = text

        view = RegisterView(self)
        msg = await ch.send(embed=emb, view=view)
        with contextlib.suppress(Exception):
            await msg.pin()
        with db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO easyreg_panel(id, channel_id, message_id) VALUES(1, ?, ?)",
                (ch.id, msg.id)
            )
            conn.commit()
        await itx.response.send_message("Panel gesendet & gespeichert.", ephemeral=True)

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="register_me", description="Eigenen Namen/ID neu setzen.")
    async def register_me(self, itx: discord.Interaction):
        await itx.response.send_modal(RegisterModal(self))

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="register_list", description="Letzte Registrierungen anzeigen (Admin).")
    @app_commands.describe(limit="Anzahl Einträge (1–50)")
    async def register_list(self, itx: discord.Interaction, limit: Optional[int] = 20):
        if not is_admin_or_owner(itx.user):
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True)
            return
        limit = max(1, min(int(limit or 20), 50))
        with db() as conn:
            rows = conn.execute(
                "SELECT user_id, full_name, state_id, updated_at FROM registrations_users "
                "ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        if not rows:
            await itx.response.send_message("Keine Einträge.", ephemeral=True); return

        lines = []
        for r in rows:
            uid = int(r["user_id"])
            full = r["full_name"]
            sid  = r["state_id"]
            when = r["updated_at"]
            with contextlib.suppress(Exception):
                dt = discord.utils.parse_time(when)
                when = discord.utils.format_dt(dt, "R")
            lines.append(f"• <@{uid}> — `{full} | {sid}` — {when}")
        emb = discord.Embed(title=f"Registrierungen (Top {limit})", description="\n".join(lines), color=THEME_COLOR_PRIMARY)
        await itx.response.send_message(embed=emb, ephemeral=True)

    @app_commands.guilds(GUILD_OBJ)
    @app_commands.command(name="register_reset", description="Registrierung eines Users löschen (Admin).")
    @app_commands.describe(user="Wen zurücksetzen?", remove_roles="Familien-Rollen entfernen (falls vorhanden)")
    async def register_reset(self, itx: discord.Interaction, user: discord.Member, remove_roles: Optional[bool] = False):
        if not is_admin_or_owner(itx.user):
            await itx.response.send_message("⛔ Keine Berechtigung.", ephemeral=True)
            return

        with db() as conn:
            cur = conn.execute("DELETE FROM registrations_users WHERE user_id=?", (user.id,))
            conn.commit()
        removed = cur.rowcount > 0

        role_removed = []
        if remove_roles:
            for rid in _roles_to_add():
                role = user.guild.get_role(int(rid))
                if role and role in user.roles:
                    with contextlib.suppress(Exception):
                        await user.remove_roles(role, reason="Registration Reset")
                        role_removed.append(role.mention)

        msg = f"✅ Registrierung für {user.mention} gelöscht." if removed else f"ℹ️ Keine Registrierung für {user.mention} gefunden."
        if role_removed:
            msg += f" (Rollen entfernt: {' '.join(role_removed)})"
        await itx.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(EasyRegisterCog(bot))
