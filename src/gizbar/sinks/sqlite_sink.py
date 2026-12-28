from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gizbar.domain import ScrapeResult, TransactionStatus

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS accounts (
    provider TEXT NOT NULL,
    account_number TEXT NOT NULL,
    balance REAL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider, account_number)
);

CREATE TABLE IF NOT EXISTS transactions (
    fingerprint TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    account_number TEXT NOT NULL,
    date TEXT NOT NULL,
    processed_date TEXT NOT NULL,
    charged_amount REAL NOT NULL,
    original_amount REAL NOT NULL,
    original_currency TEXT NOT NULL,
    description TEXT NOT NULL,
    memo TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    identifier TEXT NOT NULL,
    installment_number INTEGER,
    installment_total INTEGER,
    scraped_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_txns_date ON transactions(date DESC);
CREATE INDEX IF NOT EXISTS idx_txns_provider_acc_status
    ON transactions(provider, account_number, status, date);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    started_at TEXT NOT NULL,
    start_date TEXT NOT NULL,
    ok INTEGER NOT NULL,
    txns_written INTEGER NOT NULL,
    error TEXT
);
"""


class SQLiteSink:
    """ACID SQLite source of truth with read-only agent querying and online backups."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)
        os.chmod(self.db_path, 0o600)

    def write(self, result: ScrapeResult) -> int:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        start_iso = result.start_date.isoformat()

        with self._connect() as conn:
            if not result.ok:
                conn.execute(
                    """
                    INSERT INTO sync_runs
                        (provider, started_at, start_date, ok, txns_written, error)
                    VALUES (?, ?, ?, 0, 0, ?)
                    """,
                    (result.provider.value, now, start_iso, result.error),
                )
                return 0

            written = 0
            for acc in result.accounts:
                conn.execute(
                    """
                    INSERT INTO accounts (provider, account_number, balance, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(provider, account_number) DO UPDATE SET
                        balance = COALESCE(excluded.balance, accounts.balance),
                        updated_at = excluded.updated_at
                    """,
                    (acc.provider.value, acc.account_number, acc.balance, now),
                )

                # Atomically replace pending rows in the scraped window so settled
                # charges never leave stale pending duplicates behind.
                conn.execute(
                    """
                    DELETE FROM transactions
                    WHERE provider = ? AND account_number = ?
                      AND status = ? AND date >= ?
                    """,
                    (
                        acc.provider.value,
                        acc.account_number,
                        TransactionStatus.PENDING.value,
                        start_iso,
                    ),
                )

                rows = [
                    (
                        t.fingerprint,
                        t.provider.value,
                        t.account_number,
                        t.date,
                        t.processed_date,
                        t.charged_amount,
                        t.original_amount,
                        t.original_currency,
                        t.description,
                        t.memo,
                        t.category,
                        t.status.value,
                        t.identifier,
                        t.installments.number if t.installments else None,
                        t.installments.total if t.installments else None,
                        now,
                    )
                    for t in acc.transactions
                ]
                conn.executemany(
                    """
                    INSERT INTO transactions (
                        fingerprint, provider, account_number, date, processed_date,
                        charged_amount, original_amount, original_currency,
                        description, memo, category, status, identifier,
                        installment_number, installment_total, scraped_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(fingerprint) DO UPDATE SET
                        processed_date = excluded.processed_date,
                        memo = COALESCE(NULLIF(excluded.memo, ''), transactions.memo),
                        category = COALESCE(NULLIF(excluded.category, ''), transactions.category),
                        status = excluded.status,
                        scraped_at = excluded.scraped_at
                    """,
                    rows,
                )
                written += len(rows)

            conn.execute(
                """
                INSERT INTO sync_runs
                    (provider, started_at, start_date, ok, txns_written, error)
                VALUES (?, ?, ?, 1, ?, NULL)
                """,
                (result.provider.value, now, start_iso, written),
            )
            return written

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        """Execute a strictly read-only SQL query (safe for AI agents)."""
        uri = f"file:{self.db_path.resolve()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in rows]

    def backup(self, dest_path: Path) -> Path:
        """Create a consistent online snapshot safe under WAL mode."""
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as src, sqlite3.connect(dest_path) as dst:
            src.backup(dst)
        os.chmod(dest_path, 0o600)
        return dest_path
