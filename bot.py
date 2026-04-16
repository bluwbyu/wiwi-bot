"""Wiwi bot entry point."""
from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

import db
from config import DISCORD_TOKEN, GUILD_ID, DATABASE_URL
from views import ChargeView


logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("wiwi")


class WiwiBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = False  # no prefix commands needed
        intents.members = True  # needed for fetch_member in embeds
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self) -> None:
        await db.init_db(DATABASE_URL)
        await self.load_extension("cogs.charges")
        await self.load_extension("cogs.reminders")

        # Register persistent views for all active charges so buttons survive restarts
        active_charges = await db.list_active_charge_ids()
        for charge_id in active_charges:
            self.add_view(ChargeView(charge_id))
        log.info(f"Registered {len(active_charges)} persistent charge views")

        if GUILD_ID:
            guild = discord.Object(id=GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info(f"Synced commands to guild {GUILD_ID}")
        else:
            await self.tree.sync()
            log.info("Synced commands globally (may take up to 1 hour to appear)")

    async def on_ready(self):
        log.info(f"Logged in as {self.user} (id={self.user.id})")

    async def close(self):
        await db.close_db()
        await super().close()


async def main():
    bot = WiwiBot()
    async with bot:
        await bot.start(DISCORD_TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
