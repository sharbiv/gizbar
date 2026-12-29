from datetime import date
from pathlib import Path
from typing import Any

from gizbar.domain import AccountSnapshot, Provider, ScrapeResult, parse_raw_transactions
from gizbar.sinks.sheets_sink import SHEET_HEADERS, GoogleSheetsSink


class _FakeWorksheet:
    def __init__(self) -> None:
        self.rows: list[list[Any]] = []
        self.last_input_option: str | None = None
        self.cleared = False
        self.resized: tuple[int, int] | None = None

    def row_values(self, idx: int) -> list[Any]:
        return self.rows[idx - 1] if len(self.rows) >= idx else []

    def col_values(self, idx: int) -> list[Any]:
        return [r[idx - 1] for r in self.rows if len(r) >= idx]

    def clear(self) -> None:
        self.cleared = True
        self.rows.clear()

    def resize(self, *, rows: int, cols: int) -> None:
        self.resized = (rows, cols)

    def update(
        self,
        *,
        values: list[list[Any]],
        range_name: str,
        value_input_option: str | None = None,
    ) -> None:
        assert range_name == "A1"
        if value_input_option is not None:
            self.last_input_option = value_input_option
        self.rows[: len(values)] = values

    def append_rows(self, rows: list[list[Any]], *, value_input_option: str) -> None:
        self.last_input_option = value_input_option
        self.rows.extend(rows)


def test_sheets_sink_uses_raw_input_and_deduplicates() -> None:
    sink = GoogleSheetsSink("sheet-123", Path("/tmp/unused.json"))
    fake_ws = _FakeWorksheet()
    fake_ws.update(values=[SHEET_HEADERS], range_name="A1")
    sink._worksheet = fake_ws

    txns = parse_raw_transactions(
        Provider.ISRACARD,
        "5326-2222",
        [
            {
                "date": "2026-12-12",
                "processedDate": "2026-12-15",
                "chargedAmount": -400.0,
                "description": "=CMD()",
                "status": "completed",
                "identifier": 771001,
                "installments": {"number": 1, "total": 3},
            },
            {
                "date": "2026-12-26",
                "chargedAmount": -20.0,
                "description": "Pending Cafe",
                "status": "pending",
            },
        ],
    )
    res = ScrapeResult(
        provider=Provider.ISRACARD,
        start_date=date(2026, 12, 1),
        accounts=(AccountSnapshot(Provider.ISRACARD, "5326-2222", None, txns),),
    )

    assert sink.write(res) == 1
    assert fake_ws.last_input_option == "RAW"
    assert fake_ws.rows[1][-1] == "1/3"
    # Second write of identical completed row appends 0 rows.
    assert sink.write(res) == 0


def test_sheets_sink_replace_all_clears_resizes_and_writes_raw() -> None:
    sink = GoogleSheetsSink("sheet-123", Path("/tmp/unused.json"))
    fake_ws = _FakeWorksheet()
    fake_ws.rows = [["old"], ["stale"]]
    sink._worksheet = fake_ws

    row = [
        "fp1", "2026-12-01", "2026-12-01", "max", "1111",
        -50.0, -50.0, "ILS", "Cafe", "Food", "", "",
    ]
    written = sink.replace_all([row])
    assert written == 1
    assert fake_ws.cleared is True
    assert fake_ws.resized == (1000, len(SHEET_HEADERS))
    assert fake_ws.last_input_option == "RAW"
    assert fake_ws.rows[0] == SHEET_HEADERS
    assert fake_ws.rows[1][0] == "fp1"
