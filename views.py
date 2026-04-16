"""Discord UI components: Modals and Views for charges."""
from __future__ import annotations

import re
import discord

import db


MENTION_RE = re.compile(r"<@!?(\d+)>")
# Match <@id> followed by optional whitespace then a number (with optional decimals)
MENTION_AMOUNT_RE = re.compile(r"<@!?(\d+)>\s*([\d,]+(?:\.\d+)?)")


def parse_mentions(text: str) -> list[str]:
    """Extract user IDs from <@123> or <@!123> mentions in text."""
    return MENTION_RE.findall(text)


class SplitParseError(ValueError):
    pass


def parse_split(text: str, total: float) -> tuple[list[str], list[float], bool]:
    """
    Parse mention + amount from text.

    Returns (debtor_ids, amounts, is_custom)
    - is_custom = True: amount found after every mention — use specified amounts
    - is_custom = False: no amounts — split total equally

    Error cases:
    - No mentions found
    - Amounts specified for some but not all (must be all-or-nothing)
    - Per-person sum != total (in custom mode, tolerance 0.01)
    - Duplicate mentions
    """
    all_mentions = parse_mentions(text)
    if not all_mentions:
        raise SplitParseError(
            "No mentions found — tag users with @user so Discord converts them to mentions"
        )

    # Check for duplicates
    seen = set()
    for m in all_mentions:
        if m in seen:
            raise SplitParseError(f"<@{m}> is tagged more than once — duplicates not allowed")
        seen.add(m)

    # Find mention+amount pairs (mentions followed by a number)
    pairs = MENTION_AMOUNT_RE.findall(text)
    mentions_with_amount = {uid for uid, _ in pairs}

    if not mentions_with_amount:
        # No amounts specified — split equally
        # Remainder goes to the first person (e.g. 100/3 = 33.34, 33.33, 33.33)
        n = len(all_mentions)
        total_cents = round(total * 100)
        base_cents = total_cents // n
        remainder_cents = total_cents - base_cents * n
        amounts = [base_cents / 100] * n
        amounts[0] = (base_cents + remainder_cents) / 100
        return all_mentions, amounts, False

    # Custom mode: must specify amount for every mention (all-or-nothing)
    if len(mentions_with_amount) != len(all_mentions):
        missing = [m for m in all_mentions if m not in mentions_with_amount]
        raise SplitParseError(
            f"When using custom amounts, you must specify for everyone "
            f"(missing: {', '.join('<@'+m+'>' for m in missing)})"
        )

    # Parse in order of appearance
    debtor_ids: list[str] = []
    amounts: list[float] = []
    for uid, amt_str in pairs:
        try:
            amt = float(amt_str.replace(",", ""))
        except ValueError:
            raise SplitParseError(f"Cannot parse amount for <@{uid}>: '{amt_str}'")
        if amt <= 0:
            raise SplitParseError(f"Amount for <@{uid}> must be > 0")
        debtor_ids.append(uid)
        amounts.append(round(amt, 2))

    # Validate sum == total (tolerance 0.01)
    s = round(sum(amounts), 2)
    if abs(s - total) > 0.01:
        raise SplitParseError(
            f"Per-person total ({format_thb(s)}) doesn't match the overall total ({format_thb(total)})"
        )

    return debtor_ids, amounts, True


def format_thb(amount: float) -> str:
    return f"{amount:,.2f} ฿"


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
    mentions_input = discord.ui.TextInput(
        label="Tag people who should pay",
        placeholder="Equal split: @A @B @C | Custom: @A 100, @B 50, @C 50",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True,
    )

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

        # Parse split (supports both equal and custom modes)
        try:
            debtor_ids, amounts, is_custom = parse_split(
                str(self.mentions_input.value), total
            )
        except SplitParseError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        creditor_id = str(interaction.user.id)
        if creditor_id in debtor_ids:
            await interaction.response.send_message(
                "You can't charge yourself — tag other people", ephemeral=True
            )
            return

        title = str(self.title_input.value).strip()
        guild_id = str(interaction.guild_id)
        channel_id = str(interaction.channel_id)

        group_id, charge_ids = db.create_charges(
            guild_id=guild_id,
            channel_id=channel_id,
            creditor_id=creditor_id,
            debtor_ids=debtor_ids,
            amounts=amounts,
            title=title,
        )

        mode_label = "custom" if is_custom else f"split equally among {len(debtor_ids)}"
        await interaction.response.send_message(
            f"✅ Created **{title}** ({format_thb(total)}) — {mode_label}",
            ephemeral=True,
        )

        members = await _resolve_members(interaction.guild, [creditor_id] + debtor_ids)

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
