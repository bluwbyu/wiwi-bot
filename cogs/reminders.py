"""Background task: remind overdue pending charges."""
from __future__ import annotations

import discord
from discord.ext import commands, tasks

import db
from config import REMINDER_DAYS
from views import format_thb


class RemindersCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.reminder_loop.start()

    def cog_unload(self) -> None:
        self.reminder_loop.cancel()

    @tasks.loop(hours=24)
    async def reminder_loop(self) -> None:
        # Fetch broadly (1 day old+), then filter per-guild using guild-specific threshold
        stale = db.list_stale_pending(days=1)
        for row in stale:
            guild_threshold = db.get_reminder_days(row["guild_id"], REMINDER_DAYS)
            age_days = self._age_days(row["created_at"])
            if age_days < guild_threshold:
                continue

            channel = self.bot.get_channel(int(row["channel_id"]))
            if channel is None:
                continue
            try:
                await channel.send(
                    f"⏰ <@{row['debtor_id']}> still hasn't paid **{row['title']}** "
                    f"({format_thb(row['amount'])}) to <@{row['creditor_id']}> "
                    f"— overdue for {int(age_days)} days"
                )
                db.mark_reminded(row["id"])
            except (discord.Forbidden, discord.HTTPException):
                continue

    @staticmethod
    def _age_days(created_at) -> float:
        from datetime import datetime
        # sqlite3 may return datetime or string depending on detect_types
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at.replace(" ", "T"))
        delta = datetime.utcnow() - created_at
        return delta.total_seconds() / 86400

    @reminder_loop.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(RemindersCog(bot))
