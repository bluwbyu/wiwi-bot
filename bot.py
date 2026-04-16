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

        # Register a persistent view dispatcher — Discord matches by custom_id prefix
        self.add_view(PersistentChargeDispatcher())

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


class PersistentChargeDispatcher(discord.ui.View):
    """
    This view has no buttons of its own. It intercepts interactions from
    persistent buttons whose custom_id starts with 'wiwi:' and delegates
    to a fresh ChargeView created from the charge_id.
    """

    def __init__(self):
        super().__init__(timeout=None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:  # type: ignore[override]
        return True


async def _dispatch_charge_interaction(bot: commands.Bot, interaction: discord.Interaction):
    """Handle persistent button interactions via on_interaction."""
    if interaction.type != discord.InteractionType.component:
        return
    cid = interaction.data.get("custom_id", "") if interaction.data else ""
    if not cid.startswith("wiwi:"):
        return
    try:
        _, action, charge_id_str = cid.split(":")
        charge_id = int(charge_id_str)
    except ValueError:
        return

    # Create a temporary view for this charge and find the matching button
    view = ChargeView(charge_id)
    button_map = {
        "mark_paid": view.mark_paid_btn,
        "confirm": view.confirm_btn,
        "reject": view.reject_btn,
    }
    button = button_map.get(action)
    if button is None:
        return
    await button.callback(interaction)


async def main():
    bot = WiwiBot()

    @bot.event
    async def on_interaction(interaction: discord.Interaction):
        await _dispatch_charge_interaction(bot, interaction)

    async with bot:
        await bot.start(DISCORD_TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
