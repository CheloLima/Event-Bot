# main.py
import os
import sys
import asyncio
import logging
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

# ---------- Logging ----------
LOG_FMT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
logging.basicConfig(level=logging.INFO, format=LOG_FMT)
log = logging.getLogger("grandrp-bot")

# ---------- Pfade / Env ----------
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")
log.info("✅ .env geladen")

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID = int(os.getenv("GUILD_ID", "0") or 0)

if not DISCORD_TOKEN:
    raise RuntimeError("DISCORD_TOKEN fehlt in .env")

# ---------- Intents (WICHTIG: message_content = True) ----------
intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.message_content = True  # <- zwingend für auto Analyse

bot = commands.Bot(command_prefix="!", intents=intents)

# ---------- Cogs dynamisch laden ----------
def discover_cogs():
    cogs_dir = ROOT / "cogs"
    log.info("📂 cogs-Verzeichnis: %s", cogs_dir)
    found = []
    if cogs_dir.exists():
        for p in cogs_dir.glob("*.py"):
            name = f"cogs.{p.stem}"
            found.append(name)
    log.info("🔎 Gefundene Cogs: %s", ", ".join(found) if found else "—")
    return found

async def load_extensions():
    skip_without_setup = {"cogs.db", "cogs.settings"}  # Hilfsdateien ohne setup()
    for ext in discover_cogs():
        if ext in skip_without_setup:
            log.warning("🟡 Übersprungen (ohne setup): %s", ext)
            continue
        try:
            await bot.load_extension(ext)
            log.info("🪝 geladen: %s", ext)
        except Exception as e:
            log.error("❌ Fehler beim Laden von %s: %r", ext, e)

@bot.event
async def on_ready():
    try:
        if GUILD_ID:
            guild = discord.Object(id=GUILD_ID)
            cmds = await bot.tree.sync(guild=guild)
            log.info("🟦 Guild-Sync → %d Commands", len(cmds))
        else:
            cmds = await bot.tree.sync()
            log.info("🟦 Global-Sync → %d Commands", len(cmds))
    except Exception as e:
        log.error("Sync-Fehler: %r", e)

    # Präsenz
    try:
        await bot.change_presence(
            activity=discord.Game(name="GrandRP"),
            status=discord.Status.online
        )
    except Exception:
        pass

    log.info("✅ Eingeloggt als %s (%s)", bot.user, bot.user.id)

async def main():
    await load_extensions()
    # Hinweis: Discord-Portal: Message Content Intent muss aktiv sein
    if not intents.message_content:
        log.warning("Privileged message content intent is missing, commands may not work as expected.")
    await bot.start(DISCORD_TOKEN)

if __name__ == "__main__":
    asyncio.run(main())
