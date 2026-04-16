"""Configuration loader."""
import os
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = os.getenv("GUILD_ID")  # optional — set for faster command sync during dev
GUILD_ID = int(GUILD_ID) if GUILD_ID else None
DATABASE_URL = os.getenv("DATABASE_URL", "")
REMINDER_DAYS = int(os.getenv("REMINDER_DAYS", "3"))

if not DISCORD_TOKEN:
    raise RuntimeError("DISCORD_TOKEN is required. Copy .env.example to .env and fill it in.")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is required. Set it to your PostgreSQL connection string.")
