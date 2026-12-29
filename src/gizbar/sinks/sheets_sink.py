from __future__ import annotations

from pathlib import Path
from typing import Any

from gizbar.domain import ScrapeResult, TransactionStatus

SHEET_HEADERS = [
    "fingerprint",
    "date",
    "processed_date",
    "provider",
    "account_number",
    "charged_amount",
    "original_amount",
    "original_currency",
    "description",
    "category",
    "memo",
    "installment",
]


class GoogleSheetsSink:
    """Optional off-site mirror appending new completed transactions to Google Sheets."""

    def __init__(
        self,
        sheet_id: str,
        credentials_path: Path,
        *,
        worksheet_name: str = "Transactions",
    ) -> None:
        self._sheet_id = sheet_id
        self._credentials_path = credentials_path
        self._worksheet_name = worksheet_name
        self._worksheet: Any | None = None

    def _get_worksheet(self) -> Any:
        if self._worksheet is not None:
            return self._worksheet

        try:
            import gspread
            from google.oauth2.service_account import Credentials
        except ImportError as exc:
            raise RuntimeError(
                "Google Sheets support requires the 'sheets' extra: uv sync --extra sheets"
            ) from exc

        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        creds = Credentials.from_service_account_file(str(self._credentials_path), scopes=scopes)
        client = gspread.authorize(creds)
        spreadsheet = client.open_by_key(self._sheet_id)

        try:
            ws = spreadsheet.worksheet(self._worksheet_name)
        except gspread.WorksheetNotFound:
            ws = spreadsheet.add_worksheet(
                title=self._worksheet_name,
                rows=1000,
                cols=len(SHEET_HEADERS),
            )

        if ws.row_values(1) != SHEET_HEADERS:
            ws.update(values=[SHEET_HEADERS], range_name="A1")

        self._worksheet = ws
        return ws

    def write(self, result: ScrapeResult) -> int:
        if not result.ok:
            return 0

        ws = self._get_worksheet()
        existing_fps = set(ws.col_values(1)[1:])
        rows_to_append: list[list[Any]] = []

        for acc in result.accounts:
            for t in acc.transactions:
                if t.status != TransactionStatus.COMPLETED or t.fingerprint in existing_fps:
                    continue
                inst = f"{t.installments.number}/{t.installments.total}" if t.installments else ""
                rows_to_append.append(
                    [
                        t.fingerprint,
                        t.date,
                        t.processed_date,
                        t.provider.value,
                        t.account_number,
                        t.charged_amount,
                        t.original_amount,
                        t.original_currency,
                        t.description,
                        t.category,
                        t.memo,
                        inst,
                    ]
                )
                existing_fps.add(t.fingerprint)

        if rows_to_append:
            # RAW prevents "1/3" installments turning into dates and blocks '=' formula injection.
            ws.append_rows(rows_to_append, value_input_option="RAW")
        return len(rows_to_append)

    def replace_all(self, rows: list[list[Any]]) -> int:
        """Atomically overwrite the worksheet from SQLite (single source of truth)."""
        ws = self._get_worksheet()
        payload = [SHEET_HEADERS, *rows]
        ws.clear()
        ws.resize(rows=max(len(payload) + 100, 1000), cols=len(SHEET_HEADERS))
        ws.update(values=payload, range_name="A1", value_input_option="RAW")
        return len(rows)
