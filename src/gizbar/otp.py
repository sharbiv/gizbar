from __future__ import annotations

import logging
import sys
import time
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gizbar.domain import Provider

log = logging.getLogger(__name__)


def send_push_notification(notify_url: str, title: str, body: str) -> None:
    """Send a plain-text HTTPS POST alert (compatible with ntfy.sh or custom webhooks)."""
    req = urllib.request.Request(
        notify_url,
        data=body.encode("utf-8"),
        headers={"Title": title, "Priority": "high"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10):
            pass
    except OSError as exc:
        log.warning("Failed to send OTP alert to %s: %s", notify_url, exc)


class TerminalOtpProvider:
    """Interactive terminal prompt for one-time manual device trust."""

    def retrieve_otp(self, provider: Provider, hint: str = "") -> str:
        suffix = f" ({hint})" if hint else ""
        print(f"\n[OTP] Enter SMS code for {provider.value}{suffix}: ", file=sys.stderr, end="")
        sys.stderr.flush()
        code = sys.stdin.readline().strip()
        if not code:
            raise RuntimeError(f"Empty OTP entered for {provider.value}")
        return code


class GoogleSheetsOtpProvider:
    """Polls cell OTP!B1 in Google Sheets for an SMS code during unattended runs."""

    def __init__(
        self,
        sheet_id: str,
        credentials_path: Path,
        *,
        worksheet_name: str = "OTP",
        notifier: Callable[[str, str], None] | None = None,
        timeout_seconds: int = 180,
        poll_interval_seconds: float = 5.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._sheet_id = sheet_id
        self._credentials_path = credentials_path
        self._worksheet_name = worksheet_name
        self._notifier = notifier
        self._timeout = timeout_seconds
        self._poll_interval = poll_interval_seconds
        self._sleep = sleep_fn
        self._worksheet: Any | None = None

    def _get_worksheet(self) -> Any:
        if self._worksheet is not None:
            return self._worksheet

        try:
            import gspread
            from google.oauth2.service_account import Credentials
        except ImportError as exc:
            raise RuntimeError(
                "Google Sheets OTP requires the 'sheets' extra: uv sync --extra sheets"
            ) from exc

        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        creds = Credentials.from_service_account_file(str(self._credentials_path), scopes=scopes)
        spreadsheet = gspread.authorize(creds).open_by_key(self._sheet_id)

        try:
            ws = spreadsheet.worksheet(self._worksheet_name)
        except gspread.WorksheetNotFound:
            ws = spreadsheet.add_worksheet(title=self._worksheet_name, rows=10, cols=2)
            # Plain-text format preserves leading zeros in 6-digit SMS codes (e.g. "048291").
            ws.format("B1", {"numberFormat": {"type": "TEXT"}})

        self._worksheet = ws
        return ws

    def retrieve_otp(self, provider: Provider, hint: str = "") -> str:
        ws = self._get_worksheet()
        now = datetime.now(UTC).isoformat(timespec="seconds")
        prompt = f"Waiting for {provider.value} OTP{f' ({hint})' if hint else ''} since {now}"

        ws.update(
            values=[["Enter OTP in B1 ->", ""], ["Status", prompt]],
            range_name="A1:B2",
        )
        log.warning(
            "OTP required for %s — paste code into Google Sheet '%s'!B1",
            provider,
            self._worksheet_name,
        )

        if self._notifier is not None:
            sheet_url = f"https://docs.google.com/spreadsheets/d/{self._sheet_id}/edit"
            self._notifier(
                f"Gizbar: {provider.value.upper()} OTP Required",
                f"Paste {provider.value} SMS code into tab '{self._worksheet_name}' cell B1 "
                f"within {self._timeout}s:\n{sheet_url}",
            )

        elapsed = 0.0
        while elapsed < self._timeout:
            self._sleep(self._poll_interval)
            elapsed += self._poll_interval
            rows = ws.row_values(1)
            candidate = rows[1].strip() if len(rows) >= 2 else ""
            if candidate:
                now_iso = datetime.now(UTC).isoformat(timespec="seconds")
                consumed = f"OTP consumed for {provider.value} at {now_iso}"
                ws.update(
                    values=[["Enter OTP in B1 ->", ""], ["Status", consumed]],
                    range_name="A1:B2",
                )
                return candidate

        ws.update(values=[[f"Timed out after {self._timeout}s at {now}"]], range_name="B2")
        raise TimeoutError(
            f"Timed out waiting {self._timeout}s for {provider.value} OTP "
            f"in '{self._worksheet_name}'!B1"
        )
