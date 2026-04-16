"""Slash command cog: /wiwi ..."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

import db
from views import UserSelectView, format_thb


class ChargesCog(commands.Cog):
    wiwi = app_commands.Group(name="wiwi", description="Wiwi - charge tracking in the room")

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @wiwi.command(name="charge", description="Create a new charge request")
    async def charge(self, interaction: discord.Interaction):
        view = UserSelectView()
        await interaction.response.send_message(
            "Select who should pay:", view=view, ephemeral=True
        )

    @wiwi.command(name="owed", description="View charges you owe (unpaid)")
    async def owed(self, interaction: discord.Interaction):
        rows = db.list_owed_by(str(interaction.user.id), str(interaction.guild_id))
        if not rows:
            await interaction.response.send_message(
                "🎉 You have no outstanding charges", ephemeral=True
            )
            return

        total = sum(r["amount"] for r in rows if r["status"] == "pending")
        lines = []
        for r in rows:
            status_icon = "🟡" if r["status"] == "pending" else "🟠"
            creditor = f"<@{r['creditor_id']}>"
            lines.append(
                f"{status_icon} `#{r['id']}` **{r['title']}** — {format_thb(r['amount'])} → {creditor}"
            )

        embed = discord.Embed(
            title="📋 Charges you owe",
            description="\n".join(lines),
            color=discord.Color.gold(),
        )
        embed.set_footer(text=f"Total unpaid: {format_thb(total)}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @wiwi.command(name="charges", description="View charges you've created for others")
    async def charges(self, interaction: discord.Interaction):
        rows = db.list_charges_by(str(interaction.user.id), str(interaction.guild_id))
        if not rows:
            await interaction.response.send_message(
                "You have no outstanding charge requests", ephemeral=True
            )
            return

        total = sum(r["amount"] for r in rows)
        lines = []
        for r in rows:
            status_icon = "🟡" if r["status"] == "pending" else "🟠"
            debtor = f"<@{r['debtor_id']}>"
            lines.append(
                f"{status_icon} `#{r['id']}` **{r['title']}** — {format_thb(r['amount'])} ← {debtor}"
            )

        embed = discord.Embed(
            title="📤 Charges you've created",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=f"Total: {format_thb(total)}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @wiwi.command(name="cancel", description="Cancel a charge (creator only)")
    @app_commands.describe(charge_id="Charge ID (see /wiwi charges)")
    async def cancel(self, interaction: discord.Interaction, charge_id: int):
        if not db.cancel_charge(charge_id, str(interaction.user.id)):
            await interaction.response.send_message(
                "Cancel failed — may not be your charge, already confirmed, or invalid ID",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"✅ Cancelled charge `#{charge_id}`", ephemeral=True
        )
        # Try to disable buttons on the original message
        charge = db.get_charge(charge_id)
        if charge and charge["message_id"]:
            await self._try_disable_message(charge)

    @wiwi.command(name="edit", description="Edit title/amount of a charge (creator only)")
    @app_commands.describe(
        charge_id="Charge ID",
        title="New title",
        amount="New amount (THB)",
    )
    async def edit(
        self,
        interaction: discord.Interaction,
        charge_id: int,
        title: str,
        amount: float,
    ):
        if amount <= 0:
            await interaction.response.send_message("Amount must be > 0", ephemeral=True)
            return
        if not db.edit_charge(charge_id, str(interaction.user.id), title, amount):
            await interaction.response.send_message(
                "Edit failed — may not be your charge or already confirmed/cancelled",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"✅ Edited charge `#{charge_id}`", ephemeral=True
        )
        charge = db.get_charge(charge_id)
        if charge and charge["message_id"]:
            await self._try_refresh_message(charge)

    @wiwi.command(name="config", description="Set reminder days for overdue charges")
    @app_commands.describe(reminder_days="Number of days (1-30)")
    @app_commands.default_permissions(manage_guild=True)
    async def config(self, interaction: discord.Interaction, reminder_days: int):
        if not 1 <= reminder_days <= 30:
            await interaction.response.send_message(
                "reminder_days must be between 1-30", ephemeral=True
            )
            return
        db.set_reminder_days(str(interaction.guild_id), reminder_days)
        await interaction.response.send_message(
            f"✅ Reminder set to: {reminder_days} days", ephemeral=True
        )

    # ---------- helpers ----------
    async def _try_disable_message(self, charge) -> None:
        try:
            channel = self.bot.get_channel(int(charge["channel_id"]))
            if channel is None:
                return
            msg = await channel.fetch_message(int(charge["message_id"]))
            view = discord.ui.View.from_message(msg)
            for item in view.children:
                item.disabled = True
            embed = msg.embeds[0] if msg.embeds else None
            if embed:
                embed.color = discord.Color.dark_grey()
                for i, field in enumerate(embed.fields):
                    if field.name == "Status":
                        embed.set_field_at(i, name="Status", value="❌ Cancelled", inline=False)
            await msg.edit(embed=embed, view=view)
        except (discord.NotFound, discord.Forbidden):
            pass

    async def _try_refresh_message(self, charge) -> None:
        from views import ChargeView, build_charge_embed, _resolve_members

        try:
            channel = self.bot.get_channel(int(charge["channel_id"]))
            if channel is None:
                return
            msg = await channel.fetch_message(int(charge["message_id"]))
            members = await _resolve_members(
                channel.guild, [charge["creditor_id"], charge["debtor_id"]]
            )
            embed = build_charge_embed(charge, members)
            await msg.edit(embed=embed, view=ChargeView(charge["id"]))
        except (discord.NotFound, discord.Forbidden):
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(ChargesCog(bot))
