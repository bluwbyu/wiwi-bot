"""SQLite helpers for wiwi bot.

Schema:
  charges
    - 1 row per debtor (splitting among N people creates N rows with the same group_id)
    - status: pending | paid_pending | confirmed | cancelled
"""
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from config import DB_PATH


SCHEMA = """
CREATE TABLE IF NOT EXISTS charges (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        TEXT NOT NULL,
    channel_id      TEXT NOT NULL,
    message_id      TEXT,
    creditor_id     TEXT NOT NULL,
    debtor_id       TEXT NOT NULL,
    title           TEXT NOT NULL,
    amount          REAL NOT NULL,
    group_id        TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    paid_at         TIMESTAMP,
    confirmed_at    TIMESTAMP,
    last_reminded_at TIMESTAMP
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


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_charges(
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
    debtor_ids and amounts must be the same length (caller handles splitting).
    Returns (group_id, [charge_ids]).
    """
    if len(debtor_ids) != len(amounts):
        raise ValueError("debtor_ids and amounts length mismatch")

    group_id = str(uuid.uuid4())
    ids: list[int] = []
    with connect() as conn:
        for debtor_id, amount in zip(debtor_ids, amounts):
            cur = conn.execute(
                """
                INSERT INTO charges
                    (guild_id, channel_id, creditor_id, debtor_id, title, amount, group_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (guild_id, channel_id, creditor_id, debtor_id, title, amount, group_id),
            )
            ids.append(cur.lastrowid)
    return group_id, ids


def set_message_id(charge_ids: list[int], message_id: str) -> None:
    with connect() as conn:
        conn.executemany(
            "UPDATE charges SET message_id = ? WHERE id = ?",
            [(message_id, cid) for cid in charge_ids],
        )


def get_charge(charge_id: int) -> Optional[sqlite3.Row]:
    with connect() as conn:
        return conn.execute("SELECT * FROM charges WHERE id = ?", (charge_id,)).fetchone()


def get_charges_by_group(group_id: str) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM charges WHERE group_id = ? ORDER BY id",
            (group_id,),
        ).fetchall()


def mark_paid_pending(charge_id: int, debtor_id: str) -> bool:
    """Debtor marks as paid. Returns True if update succeeded."""
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE charges
               SET status = 'paid_pending', paid_at = ?
             WHERE id = ? AND debtor_id = ? AND status = 'pending'
            """,
            (datetime.utcnow(), charge_id, debtor_id),
        )
        return cur.rowcount > 0


def confirm_paid(charge_id: int, creditor_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE charges
               SET status = 'confirmed', confirmed_at = ?
             WHERE id = ? AND creditor_id = ? AND status = 'paid_pending'
            """,
            (datetime.utcnow(), charge_id, creditor_id),
        )
        return cur.rowcount > 0


def reject_paid(charge_id: int, creditor_id: str) -> bool:
    """Creditor rejects payment claim — reverts to pending."""
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE charges
               SET status = 'pending', paid_at = NULL
             WHERE id = ? AND creditor_id = ? AND status = 'paid_pending'
            """,
            (charge_id, creditor_id),
        )
        return cur.rowcount > 0


def cancel_charge(charge_id: int, creditor_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE charges
               SET status = 'cancelled'
             WHERE id = ? AND creditor_id = ? AND status IN ('pending', 'paid_pending')
            """,
            (charge_id, creditor_id),
        )
        return cur.rowcount > 0


def edit_charge(charge_id: int, creditor_id: str, title: str, amount: float) -> bool:
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE charges
               SET title = ?, amount = ?
             WHERE id = ? AND creditor_id = ? AND status IN ('pending', 'paid_pending')
            """,
            (title, amount, charge_id, creditor_id),
        )
        return cur.rowcount > 0


def list_owed_by(debtor_id: str, guild_id: str) -> list[sqlite3.Row]:
    """Charges this user still owes."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT * FROM charges
             WHERE debtor_id = ? AND guild_id = ?
               AND status IN ('pending', 'paid_pending')
             ORDER BY created_at DESC
            """,
            (debtor_id, guild_id),
        ).fetchall()


def list_charges_by(creditor_id: str, guild_id: str) -> list[sqlite3.Row]:
    """Charges this user created (not yet confirmed/cancelled)."""
    with connect() as conn:
        return conn.execute(
            """
            SELECT * FROM charges
             WHERE creditor_id = ? AND guild_id = ?
               AND status IN ('pending', 'paid_pending')
             ORDER BY created_at DESC
            """,
            (creditor_id, guild_id),
        ).fetchall()


def list_stale_pending(days: int) -> list[sqlite3.Row]:
    """Pending charges older than N days that haven't been reminded in the last 24h."""
    with connect() as conn:
        return conn.execute(
            f"""
            SELECT * FROM charges
             WHERE status = 'pending'
               AND created_at <= datetime('now', '-{int(days)} days')
               AND (last_reminded_at IS NULL
                    OR last_reminded_at <= datetime('now', '-1 days'))
            """,
        ).fetchall()


def mark_reminded(charge_id: int) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE charges SET last_reminded_at = ? WHERE id = ?",
            (datetime.utcnow(), charge_id),
        )


def get_reminder_days(guild_id: str, default: int) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT reminder_days FROM guild_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
    return row["reminder_days"] if row else default


def set_reminder_days(guild_id: str, days: int) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO guild_config (guild_id, reminder_days) VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET reminder_days = excluded.reminder_days
            """,
            (guild_id, days),
        )
