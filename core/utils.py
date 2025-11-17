# core/utils.py
from __future__ import annotations
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import re
import discord
from core.config import TZ, ADMIN_ROLE_ID

def utcnow() -> datetime:
    return datetime.now(timezone.utc)

def now_local() -> datetime:
    return utcnow().astimezone(TZ)

def fmt_money(amount: int) -> str:
    s = f"{int(amount):,}".replace(",", ".")
    return f"${s}"

def is_owner(user: discord.abc.User | discord.Member) -> bool:
    """Owner/Leitung: hat Admin-Panel-Rolle oder Administrator-Recht."""
    if isinstance(user, discord.Member):
        if any(r.id == ADMIN_ROLE_ID for r in user.roles):
            return True
        perms = user.guild_permissions
        return bool(perms.administrator or perms.manage_guild)
    return False

def normalize_name(n: str) -> str:
    return re.sub(r"\s+", " ", str(n or "").strip().lower())

def find_member_by_display_name(guild: discord.Guild, name: str) -> discord.Member | None:
    """Sehr einfache Heuristik: exakter Match auf normalisierten Anzeigenamen."""
    target = normalize_name(name)
    for m in guild.members:
        if normalize_name(m.display_name) == target or normalize_name(str(m)) == target:
            return m
    return None
