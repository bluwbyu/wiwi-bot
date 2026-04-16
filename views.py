"""Discord UI components: Modals and Views for charges."""
from __future__ import annotations

import re
import discord

import db


def format_thb(amount: float) -> str:
    return f"{amount:,.2f} ฿"


def split_equal(total: float, n: int) -> list[float]:
    """Split total equally among n people. Remainder goes to the first person."""
    total_cents = round(total * 100)
    base_cents = total_cents // n
    remainder_cents = total_cents - base_cents * n
    amounts = [base_cents / 100] * n
    amounts[0] = (base_cents + remainder_cents) / 100
    return amounts


def parse_custom_amounts(text: str, debtor_ids: list[str], total: float) -> list[float]:
    """
    Parse custom amounts from text like '100, 50, 50'.
    Must have exactly len(debtor_ids) values and sum to total.
    """
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) != len(debtor_ids):
        raise ValueError(
            f"Expected {len(debtor_ids)} amounts (one per person), got {len(parts)}"
        )

    amounts: list[float] = []
    for i, part in enumerate(parts):
        try:
            amt = float(part.replace(",", ""))
        except ValueError:
            raise ValueError(f"Cannot parse amount '{part}'")
        if amt <= 0:
            raise ValueError(f"Amount must be > 0 (got '{part}')")
        amounts.append(round(amt, 2))

    s = round(sum(amounts), 2)
    if abs(s - total) > 0.01:
        raise ValueError(
            f"Amounts sum to {format_thb(s)} but total is {format_thb(total)}"
        )

    return amounts


def build_charge_embed(charge_row, members: dict[str, str]) -> discord.Embed:
    """Build an embed for a single charge row. members maps user_id -> display_name."""
    status_display = {
        "pending": "🟡 Pending",
        "paid_pending": "🟠 Awaiting confirmation",
        "confirmed": "✅ Confirmed",
        "cancelled": "❌ Cancelled",
    }
    creditor = members.get(charge_row["creditor_id"], f"<@{charge_row['creditor_id']}>")
    debtor = members.get(charge_row["debtor_id"], f"<@{charge_row['debtor_id']}>")

    color = {
        "pending": discord.Color.gold(),
        "paid_pending": discord.Color.orange(),
        "confirmed": discord.Color.green(),
        "cancelled": discord.Color.dark_grey(),
    }[charge_row["status"]]

    embed = discord.Embed(
        title=f"💰 {charge_row['title']}",
        color=color,
    )
    embed.add_field(name="Creditor", value=creditor, inline=True)
    embed.add_field(name="Debtor", value=debtor, inline=True)
    embed.add_field(name="Amount", value=format_thb(charge_row["amount"]), inline=True)
    embed.add_field(name="Status", value=status_display[charge_row["status"]], inline=False)
    embed.set_footer(text=f"Charge ID: {charge_row['id']}")
    return embed


class UserSelectView(discord.ui.View):
    """Step 1: User select dropdown to pick debtors."""

    def __init__(self):
        super().__init__(timeout=120)

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Select who should pay...",
        min_values=1,
        max_values=10,
    )
    async def user_select(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        selected_users = select.values
        # Filter out bots and the creditor themselves
        debtor_ids = []
        debtor_names = []
        for user in selected_users:
            if user.bot:
                continue
            if user.id == interaction.user.id:
                continue
            debtor_ids.append(str(user.id))
            debtor_names.append(user.display_name)

        if not debtor_ids:
            await interaction.response.send_message(
                "You must select at least one other (non-bot) user", ephemeral=True
            )
            return

        modal = CreateChargeModal(debtor_ids, debtor_names)
        await interaction.response.send_modal(modal)


class CreateChargeModal(discord.ui.Modal, title="Create a charge"):
    title_input = discord.ui.TextInput(
        label="Title",
        placeholder="e.g. Lunch",
        max_length=100,
        required=True,
    )
    amount_input = discord.ui.TextInput(
        label="Total amount (THB)",
        placeholder="e.g. 200",
        max_length=20,
        required=True,
    )
    custom_amounts_input = discord.ui.TextInput(
        label="Custom amounts (leave empty for equal split)",
        placeholder="e.g. 100, 50, 50",
        style=discord.TextStyle.short,
        max_length=200,
        required=False,
    )

    def __init__(self, debtor_ids: list[str], debtor_names: list[str]):
        super().__init__()
        self.debtor_ids = debtor_ids
        self.debtor_names = debtor_names
        # Update placeholder to show selected users
        names = ", ".join(debtor_names)
        self.custom_amounts_input.placeholder = f"One amount per person: {names}"

    async def on_submit(self, interaction: discord.Interaction):
        # Validate amount
        try:
            total = float(str(self.amount_input.value).replace(",", "").strip())
            if total <= 0:
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "Invalid amount — must be a number greater than 0", ephemeral=True
            )
            return

        custom_text = str(self.custom_amounts_input.value).strip()
        if custom_text:
            # Custom split
            try:
                amounts = parse_custom_amounts(custom_text, self.debtor_ids, total)
            except ValueError as e:
                await interaction.response.send_message(f"❌ {e}", ephemeral=True)
                return
            is_custom = True
        else:
            # Equal split
            amounts = split_equal(total, len(self.debtor_ids))
            is_custom = False

        creditor_id = str(interaction.user.id)
        title = str(self.title_input.value).strip()
        guild_id = str(interaction.guild_id)
        channel_id = str(interaction.channel_id)

        group_id, charge_ids = db.create_charges(
            guild_id=guild_id,
            channel_id=channel_id,
            creditor_id=creditor_id,
            debtor_ids=self.debtor_ids,
            amounts=amounts,
            title=title,
        )

        mode_label = "custom" if is_custom else f"split equally among {len(self.debtor_ids)}"
        await interaction.response.send_message(
            f"✅ Created **{title}** ({format_thb(total)}) — {mode_label}",
            ephemeral=True,
        )

        members = await _resolve_members(interaction.guild, [creditor_id] + self.debtor_ids)

        # 1 message per debtor (separate status tracking)
        for cid in charge_ids:
            charge = db.get_charge(cid)
            embed = build_charge_embed(charge, members)
            view = ChargeView(cid)
            msg = await interaction.channel.send(
                content=f"<@{charge['debtor_id']}>",
                embed=embed,
                view=view,
            )
            db.set_message_id([cid], str(msg.id))


class ChargeView(discord.ui.View):
    """
    Persistent view for a charge message.
    - "Mark as paid" button — only the debtor can press
    - "Confirm payment" / "Not received" buttons — only the creditor can press
    - Buttons change based on the charge status
    """

    def __init__(self, charge_id: int):
        super().__init__(timeout=None)
        self.charge_id = charge_id
        self.mark_paid_btn.custom_id = f"wiwi:mark_paid:{charge_id}"
        self.confirm_btn.custom_id = f"wiwi:confirm:{charge_id}"
        self.reject_btn.custom_id = f"wiwi:reject:{charge_id}"
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        """Show/hide buttons based on current charge status."""
        charge = db.get_charge(self.charge_id)
        if charge is None:
            self.mark_paid_btn.disabled = True
            self.confirm_btn.disabled = True
            self.reject_btn.disabled = True
            return

        status = charge["status"]
        self.mark_paid_btn.disabled = status != "pending"
        self.confirm_btn.disabled = status != "paid_pending"
        self.reject_btn.disabled = status != "paid_pending"

    @discord.ui.button(label="Mark as paid", style=discord.ButtonStyle.primary, emoji="💸")
    async def mark_paid_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        charge = db.get_charge(self.charge_id)
        if charge is None:
            await interaction.response.send_message("Charge not found", ephemeral=True)
            return
        if str(interaction.user.id) != charge["debtor_id"]:
            await interaction.response.send_message(
                "Only the debtor can press this button", ephemeral=True
            )
            return
        if not db.mark_paid_pending(self.charge_id, str(interaction.user.id)):
            await interaction.response.send_message(
                "Update failed — may have already been pressed. Try refreshing.", ephemeral=True
            )
            return

        await self._refresh_message(interaction)
        await interaction.followup.send(
            f"<@{charge['creditor_id']}> — <@{charge['debtor_id']}> says they've paid "
            f"{format_thb(charge['amount'])} for **{charge['title']}** "
            f"— press ✅ to confirm or ❌ if not received"
        )

    @discord.ui.button(label="Confirm payment", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        charge = db.get_charge(self.charge_id)
        if charge is None:
            await interaction.response.send_message("Charge not found", ephemeral=True)
            return
        if str(interaction.user.id) != charge["creditor_id"]:
            await interaction.response.send_message(
                "Only the creditor can press this button", ephemeral=True
            )
            return
        if not db.confirm_paid(self.charge_id, str(interaction.user.id)):
            await interaction.response.send_message("Update failed", ephemeral=True)
            return
        await self._refresh_message(interaction, disable_all=True)

    @discord.ui.button(label="Not received", style=discord.ButtonStyle.danger, emoji="❌")
    async def reject_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        charge = db.get_charge(self.charge_id)
        if charge is None:
            await interaction.response.send_message("Charge not found", ephemeral=True)
            return
        if str(interaction.user.id) != charge["creditor_id"]:
            await interaction.response.send_message(
                "Only the creditor can press this button", ephemeral=True
            )
            return
        if not db.reject_paid(self.charge_id, str(interaction.user.id)):
            await interaction.response.send_message("Update failed", ephemeral=True)
            return
        await self._refresh_message(interaction)
        await interaction.followup.send(
            f"<@{charge['debtor_id']}> — creditor says the payment wasn't received. Please double-check your transfer."
        )

    async def _refresh_message(
        self, interaction: discord.Interaction, disable_all: bool = False
    ) -> None:
        charge = db.get_charge(self.charge_id)
        if charge is None:
            return
        members = await _resolve_members(interaction.guild, [charge["creditor_id"], charge["debtor_id"]])
        embed = build_charge_embed(charge, members)

        if disable_all:
            for item in self.children:
                item.disabled = True
        else:
            self._sync_buttons()

        await interaction.response.edit_message(embed=embed, view=self)


async def _resolve_members(guild: discord.Guild | None, user_ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    if guild is None:
        return out
    for uid in user_ids:
        member = guild.get_member(int(uid))
        if member is None:
            try:
                member = await guild.fetch_member(int(uid))
            except discord.HTTPException:
                continue
        out[uid] = member.mention
    return out
