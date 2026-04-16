"""PostgreSQL helpers for wiwi bot using asyncpg."""
import uuid
from datetime import datetime, timezone
from typing import Optional

import asyncpg

_pool: Optional[asyncpg.Pool] = None


SCHEMA = """
CREATE TABLE IF NOT EXISTS charges (
    id              SERIAL PRIMARY KEY,
    guild_id        TEXT NOT NULL,
    channel_id      TEXT NOT NULL,
    message_id      TEXT,
    creditor_id     TEXT NOT NULL,
    debtor_id       TEXT NOT NULL,
    title           TEXT NOT NULL,
    amount          DOUBLE PRECISION NOT NULL,
    group_id        TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    paid_at         TIMESTAMPTZ,
    confirmed_at    TIMESTAMPTZ,
    last_reminded_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_charges_debtor_status ON charges(debtor_id, status);
CREATE INDEX IF NOT EXISTS idx_charges_creditor_status ON charges(creditor_id, status);
CREATE INDEX IF NOT EXISTS idx_charges_message ON charges(message_id);
CREATE INDEX IF NOT EXISTS idx_charges_group ON charges(group_id);

CREATE TABLE IF NOT EXISTS guild_config (
    guild_id        TEXT PRIMARY KEY,
    reminder_days   INTEGER NOT NULL DEFAULT 3
);
"""


async def init_db(database_url: str) -> None:
    global _pool
    _pool = await asyncpg.create_pool(database_url)
    async with _pool.acquire() as conn:
        await conn.execute(SCHEMA)


async def close_db() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


def _row_to_dict(row: asyncpg.Record) -> dict:
    return dict(row)


async def create_charges(
    *,
    guild_id: str,
    channel_id: str,
    creditor_id: str,
    debtor_ids: list[str],
    amounts: list[float],
    title: str,
) -> tuple[str, list[int]]:
    """
    Create charge rows for multiple debtors.
    Returns (group_id, [charge_ids]).
    """
    if len(debtor_ids) != len(amounts):
        raise ValueError("debtor_ids and amounts length mismatch")

    group_id = str(uuid.uuid4())
    ids: list[int] = []
    async with _pool.acquire() as conn:
        for debtor_id, amount in zip(debtor_ids, amounts):
            row = await conn.fetchrow(
                """
                INSERT INTO charges
                    (guild_id, channel_id, creditor_id, debtor_id, title, amount, group_id)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                RETURNING id
                """,
                guild_id, channel_id, creditor_id, debtor_id, title, amount, group_id,
            )
            ids.append(row["id"])
    return group_id, ids


async def set_message_id(charge_ids: list[int], message_id: str) -> None:
    async with _pool.acquire() as conn:
        await conn.executemany(
            "UPDATE charges SET message_id = $1 WHERE id = $2",
            [(message_id, cid) for cid in charge_ids],
        )


async def get_charge(charge_id: int) -> Optional[dict]:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM charges WHERE id = $1", charge_id)
    return _row_to_dict(row) if row else None


async def get_charges_by_group(group_id: str) -> list[dict]:
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM charges WHERE group_id = $1 ORDER BY id", group_id
        )
    return [_row_to_dict(r) for r in rows]


async def mark_paid_pending(charge_id: int, debtor_id: str) -> bool:
    """Debtor marks as paid. Returns True if update succeeded."""
    async with _pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE charges
               SET status = 'paid_pending', paid_at = $1
             WHERE id = $2 AND debtor_id = $3 AND status = 'pending'
            """,
            datetime.now(timezone.utc), charge_id, debtor_id,
        )
        return result == "UPDATE 1"


async def confirm_paid(charge_id: int, creditor_id: str) -> bool:
    async with _pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE charges
               SET status = 'confirmed', confirmed_at = $1
             WHERE id = $2 AND creditor_id = $3 AND status = 'paid_pending'
            """,
            datetime.now(timezone.utc), charge_id, creditor_id,
        )
        return result == "UPDATE 1"


async def reject_paid(charge_id: int, creditor_id: str) -> bool:
    """Creditor rejects payment claim — reverts to pending."""
    async with _pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE charges
               SET status = 'pending', paid_at = NULL
             WHERE id = $1 AND creditor_id = $2 AND status = 'paid_pending'
            """,
            charge_id, creditor_id,
        )
        return result == "UPDATE 1"


async def cancel_charge(charge_id: int, creditor_id: str) -> bool:
    async with _pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE charges
               SET status = 'cancelled'
             WHERE id = $1 AND creditor_id = $2 AND status IN ('pending', 'paid_pending')
            """,
            charge_id, creditor_id,
        )
        return result == "UPDATE 1"


async def edit_charge(charge_id: int, creditor_id: str, title: str, amount: float) -> bool:
    async with _pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE charges
               SET title = $1, amount = $2
             WHERE id = $3 AND creditor_id = $4 AND status IN ('pending', 'paid_pending')
            """,
            title, amount, charge_id, creditor_id,
        )
        return result == "UPDATE 1"


async def list_owed_by(debtor_id: str, guild_id: str) -> list[dict]:
    """Charges this user still owes."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM charges
             WHERE debtor_id = $1 AND guild_id = $2
               AND status IN ('pending', 'paid_pending')
             ORDER BY created_at DESC
            """,
            debtor_id, guild_id,
        )
    return [_row_to_dict(r) for r in rows]


async def list_charges_by(creditor_id: str, guild_id: str) -> list[dict]:
    """Charges this user created (not yet confirmed/cancelled)."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM charges
             WHERE creditor_id = $1 AND guild_id = $2
               AND status IN ('pending', 'paid_pending')
             ORDER BY created_at DESC
            """,
            creditor_id, guild_id,
        )
    return [_row_to_dict(r) for r in rows]


async def list_stale_pending(days: int) -> list[dict]:
    """Pending charges older than N days that haven't been reminded in the last 24h."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM charges
             WHERE status = 'pending'
               AND created_at <= NOW() - MAKE_INTERVAL(days => $1)
               AND (last_reminded_at IS NULL
                    OR last_reminded_at <= NOW() - INTERVAL '1 day')
            """,
            days,
        )
    return [_row_to_dict(r) for r in rows]


async def mark_reminded(charge_id: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE charges SET last_reminded_at = $1 WHERE id = $2",
            datetime.now(timezone.utc), charge_id,
        )


async def get_reminder_days(guild_id: str, default: int) -> int:
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT reminder_days FROM guild_config WHERE guild_id = $1", guild_id
        )
    return row["reminder_days"] if row else default


async def list_active_charge_ids() -> list[int]:
    """Return IDs of all charges that still have active buttons (pending or paid_pending)."""
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id FROM charges WHERE status IN ('pending', 'paid_pending') ORDER BY id"
        )
    return [r["id"] for r in rows]


async def set_reminder_days(guild_id: str, days: int) -> None:
    async with _pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO guild_config (guild_id, reminder_days) VALUES ($1, $2)
            ON CONFLICT(guild_id) DO UPDATE SET reminder_days = EXCLUDED.reminder_days
            """,
            guild_id, days,
        )
