from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

from gizbar.domain import AccountSnapshot, Provider, ScrapeResult, parse_raw_transactions


class NodeScraper:
    """Runs scraper/run.mjs in a subprocess, piping credentials over memory-only stdin."""

    def __init__(
        self,
        script_path: Path,
        *,
        combine_installments: bool = False,
        show_browser: bool = False,
        browser_profile_dir: Path | None = None,
        timeout_seconds: int = 180,
        node_binary: str = "node",
    ) -> None:
        self._script_path = script_path
        self._combine_installments = combine_installments
        self._show_browser = show_browser
        self._browser_profile_dir = browser_profile_dir
        self._timeout = timeout_seconds
        self._node = node_binary

    def scrape(
        self,
        provider: Provider,
        credentials: dict[str, str],
        start_date: date,
    ) -> ScrapeResult:
        payload: dict[str, Any] = {
            "companyId": provider.value,
            "startDate": start_date.isoformat(),
            "combineInstallments": self._combine_installments,
            "showBrowser": self._show_browser,
            "credentials": credentials,
        }
        if self._browser_profile_dir is not None:
            profile = self._browser_profile_dir / provider.value
            profile.mkdir(parents=True, exist_ok=True)
            payload["userDataDir"] = str(profile)

        try:
            proc = subprocess.run(
                [self._node, str(self._script_path)],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return ScrapeResult(
                provider=provider,
                start_date=start_date,
                error=f"Scraper timed out after {self._timeout}s",
            )
        except OSError as exc:
            return ScrapeResult(
                provider=provider,
                start_date=start_date,
                error=f"Failed to launch scraper process: {exc}",
            )

        raw_out = proc.stdout.strip()
        if not raw_out:
            stderr = proc.stderr.strip() or f"exit code {proc.returncode}"
            return ScrapeResult(provider=provider, start_date=start_date, error=stderr)

        try:
            # Parse the last JSON line in case browser libraries wrote stray stdout lines.
            data = json.loads(raw_out.splitlines()[-1])
        except json.JSONDecodeError as exc:
            return ScrapeResult(
                provider=provider,
                start_date=start_date,
                error=f"Invalid JSON from scraper: {exc}",
            )

        if not data.get("success"):
            err_type = data.get("errorType") or "SCRAPE_FAILED"
            err_msg = data.get("errorMessage") or proc.stderr.strip() or "Unknown error"
            return ScrapeResult(
                provider=provider,
                start_date=start_date,
                error=f"{err_type}: {err_msg}",
            )

        accounts: list[AccountSnapshot] = []
        for acc in data.get("accounts") or []:
            acc_num = str(acc.get("accountNumber") or "unknown")
            balance = float(acc["balance"]) if acc.get("balance") is not None else None
            txns = parse_raw_transactions(provider, acc_num, acc.get("txns") or [])
            accounts.append(
                AccountSnapshot(
                    provider=provider,
                    account_number=acc_num,
                    balance=balance,
                    transactions=txns,
                )
            )

        return ScrapeResult(
            provider=provider,
            start_date=start_date,
            accounts=tuple(accounts),
        )
