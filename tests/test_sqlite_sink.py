import sqlite3
from datetime import date
from pathlib import Path

import pytest

from gizbar.domain import AccountSnapshot, Provider, ScrapeResult, parse_raw_transactions
from gizbar.sinks.sqlite_sink import SQLiteSink


def test_idempotent_upsert_and_pending_settlement(tmp_path: Path) -> None:
    sink = SQLiteSink(tmp_path / "gizbar.db")
    start = date(2026, 12, 1)

    pending_res = ScrapeResult(
        provider=Provider.MAX,
        start_date=start,
        accounts=(
            AccountSnapshot(
                provider=Provider.MAX,
                account_number="4580-1111",
                balance=None,
                transactions=parse_raw_transactions(
                    Provider.MAX,
                    "4580-1111",
                    [
                        {
                            "date": "2026-12-20",
                            "chargedAmount": -50.0,
                            "description": "Aroma",
                            "status": "pending",
                        }
                    ],
                ),
            ),
        ),
    )
    assert sink.write(pending_res) == 1

    # Next day: the pending charge settles with an identifier.
    settled_res = ScrapeResult(
        provider=Provider.MAX,
        start_date=start,
        accounts=(
            AccountSnapshot(
                provider=Provider.MAX,
                account_number="4580-1111",
                balance=None,
                transactions=parse_raw_transactions(
                    Provider.MAX,
                    "4580-1111",
                    [
                        {
                            "date": "2026-12-20",
                            "processedDate": "2026-12-21",
                            "chargedAmount": -50.0,
                            "description": "Aroma",
                            "identifier": 999001,
                            "status": "completed",
                        }
                    ],
                ),
            ),
        ),
    )
    assert sink.write(settled_res) == 1
    assert sink.write(settled_res) == 1  # idempotent repeat

    rows = sink.query("SELECT status, identifier FROM transactions")
    assert rows == [{"status": "completed", "identifier": "999001"}]


def test_query_is_strictly_read_only_and_backup_works(tmp_path: Path) -> None:
    sink = SQLiteSink(tmp_path / "gizbar.db")
    with pytest.raises(sqlite3.OperationalError):
        sink.query("DELETE FROM transactions")

    backup_path = sink.backup(tmp_path / "backups" / "snap.db")
    assert backup_path.exists()
    assert SQLiteSink(backup_path).query("SELECT COUNT(*) AS n FROM transactions") == [{"n": 0}]
