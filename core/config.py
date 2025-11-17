# core/config.py
from __future__ import annotations

import os
from typing import List, Optional

# .env laden
try:
    from dotenv import load_dotenv, find_dotenv
    _env_path = find_dotenv()
    load_dotenv(_env_path or None)
except Exception:
    pass

def _get_env(name: str, default: Optional[str] = None) -> Optional[str]:
    v = os.getenv(name)
    return v if (v is not None and v != "") else default

def _get_int(name: str, default: int = 0) -> int:
    v = _get_env(name)
    if v is None:
        return int(default)
    try:
        return int(v)
    except Exception:
        try:
            return int(v, 0)  # erlaubt 0x… Notation
        except Exception:
            return int(default)

def _get_hex_int(name: str, default: int = 0) -> int:
    v = _get_env(name)
    if v is None:
        return int(default)
    try:
        return int(v, 0)
    except Exception:
        try:
            return int(v)
        except Exception:
            return int(default)

def _get_bool(name: str, default: bool = False) -> bool:
    v = _get_env(name)
    if v is None:
        return bool(default)
    return v.strip().lower() in {"1", "true", "t", "yes", "y", "on"}

def _get_int_list(name: str) -> List[int]:
    raw = _get_env(name, "") or ""
    if not raw.strip():
        return []
    out: List[int] = []
    for token in raw.replace(";", ",").replace(" ", ",").split(","):
        tok = token.strip()
        if not tok:
            continue
        try:
            out.append(int(tok))
        except Exception:
            try:
                out.append(int(tok, 0))
            except Exception:
                continue
    return out

# -------------------------
# Discord / Guild
# -------------------------
DISCORD_TOKEN: str = _get_env("DISCORD_TOKEN", "") or ""
GUILD_ID: int = _get_int("GUILD_ID", 0)

# Optionales Discord-Objekt
try:
    import discord  # type: ignore
    GUILD_OBJ = discord.Object(id=GUILD_ID) if GUILD_ID else None  # type: ignore
except Exception:
    GUILD_OBJ = None  # type: ignore

# -------------------------
# Channels
# -------------------------
ANNOUNCE_CHANNEL_ID: int = _get_int("ANNOUNCE_CHANNEL_ID", 0)
PAYOUT_CHANNEL_ID: int = _get_int("PAYOUT_CHANNEL_ID", 0)
EVENT_HISTORY_CHANNEL_ID: int = _get_int("EVENT_HISTORY_CHANNEL_ID", 0)

# Log-Watch: Entweder Parent-Forum oder einzelne Channel/Threads
EVENT_LOG_PARENT_CHANNEL_ID: int = _get_int("EVENT_LOG_PARENT_CHANNEL_ID", 0)  # 0 = aus
LOGWATCH_CHANNEL_IDS: List[int] = _get_int_list("LOGWATCH_CHANNEL_IDS")        # [] = aus

# Registrierungspanel
REGISTRATION_PANEL_CHANNEL_ID: int = _get_int("REGISTRATION_PANEL_CHANNEL_ID", 0)
REGISTRATION_LOG_CHANNEL_ID: int = _get_int("REGISTRATION_LOG_CHANNEL_ID", 0)
REG_GRANTED_ROLE_IDS: List[int] = _get_int_list("REG_GRANTED_ROLE_IDS")

# -------------------------
# Rollen
# -------------------------
ALLOWED_ROLE_ID: int = _get_int("ALLOWED_ROLE_ID", 0)
ADMIN_ROLE_ID: int = _get_int("ADMIN_ROLE_ID", 0)

# -------------------------
# Voice
# -------------------------
VOICE_CATEGORY_ID: int = _get_int("VOICE_CATEGORY_ID", 0)
VOICE_CATEGORY_NAME: str = _get_env("VOICE_CATEGORY_NAME", "Event-Voice") or "Event-Voice"
_voice_bitrate_raw = _get_env("VOICE_BITRATE", "")
VOICE_BITRATE: Optional[int] = int(_voice_bitrate_raw) if (_voice_bitrate_raw and _voice_bitrate_raw.isdigit()) else None

# -------------------------
# Styling / Zeit
# -------------------------
THEME_COLOR: int = _get_hex_int("THEME_COLOR", 0x2F3136)
THEME_COLOR_PRIMARY: int = _get_hex_int("THEME_COLOR_PRIMARY", THEME_COLOR)
FAM_LOGO_URL: str = _get_env("FAM_LOGO_URL", "") or ""

# WICHTIG: sowohl Name als auch tzinfo exportieren
from zoneinfo import ZoneInfo
TZ_NAME: str = _get_env("TZ", "Europe/Berlin") or "Europe/Berlin"
TZ = ZoneInfo(TZ_NAME)

REG_LEAD_MINUTES: int = _get_int("REG_LEAD_MINUTES", 15)
NEXT_EVENTS_COUNT: int = _get_int("NEXT_EVENTS_COUNT", 5)

# -------------------------
# Datenbank
# -------------------------
DB_PATH: str = _get_env("DB_PATH", "regbot.db") or "regbot.db"

# -------------------------
# Gemini (Bildanalyse)
# -------------------------
GEMINI_API_KEY: str = _get_env("GEMINI_API_KEY", "") or ""
GEMINI_MODEL: str = _get_env("GEMINI_MODEL", "gemini-1.5-flash") or "gemini-1.5-flash"
GEMINI_TIMEOUT: int = _get_int("GEMINI_TIMEOUT", 20)
TARGET_FAMILY_NAME: str = _get_env("TARGET_FAMILY_NAME", "BACARDI") or "BACARDI"

# Für Logs
def _short_token(tok: str, keep: int = 5) -> str:
    if not tok:
        return "—"
    return f"{tok[:5]}…{tok[-keep:]}" if len(tok) > (5 + keep) else tok

if __name__ == "__main__":
    print("Token:", _short_token(DISCORD_TOKEN))
    print("Guild:", GUILD_ID)
    print("Parent:", EVENT_LOG_PARENT_CHANNEL_ID)
    print("Watch IDs:", LOGWATCH_CHANNEL_IDS)
    print("TZ_NAME:", TZ_NAME, "| TZ:", TZ)
