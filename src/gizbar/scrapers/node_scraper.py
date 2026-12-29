from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path
from typing import Any

from gizbar.domain import AccountSnapshot, Provider, ScrapeResult, parse_raw_transactions
from gizbar.ports import OtpProvider


class NodeScraper:
    """Runs scraper/run.mjs in a subprocess, piping credentials over memory-only stdin."""

    def __init__(
        self,
        script_path: Path,
        *,
        combine_installments: bool = False,
        additional_info: bool = False,
        request_delay_ms: int = 0,
        verbose: bool = False,
        show_browser: bool = False,
        browser_profile_dir: Path | None = None,
        otp_provider: OtpProvider | None = None,
        timeout_seconds: int | None = None,
        node_binary: str = "node",
    ) -> None:
        self._script_path = script_path
        self._combine_installments = combine_installments
        self._additional_info = additional_info
        self._request_delay_ms = request_delay_ms
        self._verbose = verbose
        self._show_browser = show_browser
        self._browser_profile_dir = browser_profile_dir
        self._otp_provider = otp_provider
        if timeout_seconds is not None:
            self._timeout = timeout_seconds
        elif additional_info and request_delay_ms > 0:
            self._timeout = 600
        elif additional_info or otp_provider is not None:
            self._timeout = 360
        else:
            self._timeout = 180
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
            "additionalTransactionInformation": self._additional_info,
            "requestDelayMs": self._request_delay_ms,
            "verbose": self._verbose,
            "showBrowser": self._show_browser,
            "enableOtp": self._otp_provider is not None,
            "credentials": credentials,
        }
        if self._browser_profile_dir is not None:
            profile = self._browser_profile_dir / provider.value
            profile.mkdir(parents=True, exist_ok=True)
            # Ephemeral Docker containers get a new hostname each run; remove stale
            # Chromium singleton symlinks left behind by interrupted runs.
            for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
                (profile / lock_name).unlink(missing_ok=True)
            payload["userDataDir"] = str(profile)

        env = os.environ.copy()
        if self._verbose:
            env["DEBUG"] = "israeli-bank-scrapers:*"

        if self._otp_provider is not None:
            return self._run_duplex(provider, start_date, payload, env, self._otp_provider)
        return self._run_oneshot(provider, start_date, payload, env)

    def _run_oneshot(
        self,
        provider: Provider,
        start_date: date,
        payload: dict[str, Any],
        env: dict[str, str],
    ) -> ScrapeResult:
        try:
            proc = subprocess.run(
                [self._node, str(self._script_path)],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                env=env,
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

        if self._verbose and proc.stderr:
            print(proc.stderr, file=sys.stderr, end="")

        return self._parse_result(
            provider,
            start_date,
            proc.stdout.strip(),
            proc.stderr.strip(),
            proc.returncode,
        )

    def _run_duplex(
        self,
        provider: Provider,
        start_date: date,
        payload: dict[str, Any],
        env: dict[str, str],
        otp_provider: OtpProvider,
    ) -> ScrapeResult:
        try:
            proc = subprocess.Popen(
                [self._node, str(self._script_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
        except OSError as exc:
            return ScrapeResult(
                provider=provider,
                start_date=start_date,
                error=f"Failed to launch scraper process: {exc}",
            )

        assert proc.stdin and proc.stdout and proc.stderr
        stderr_chunks: list[str] = []

        def _drain_stderr() -> None:
            while line := proc.stderr.readline():  # type: ignore[union-attr]
                stderr_chunks.append(line)
                if self._verbose:
                    print(line, file=sys.stderr, end="", flush=True)

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()

        timer = threading.Timer(self._timeout, proc.kill)
        timer.start()
        last_line = ""
        try:
            proc.stdin.write(f"{json.dumps(payload)}\n")
            proc.stdin.flush()

            while raw_line := proc.stdout.readline():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    last_line = line
                    continue

                if isinstance(msg, dict) and msg.get("event") == "OTP_REQUIRED":
                    try:
                        code = otp_provider.retrieve_otp(provider, str(msg.get("hint") or ""))
                        reply: dict[str, str] = {"otp": code}
                    except Exception as exc:  # noqa: BLE001
                        reply = {"error": str(exc)}
                    proc.stdin.write(f"{json.dumps(reply)}\n")
                    proc.stdin.flush()
                else:
                    last_line = line

            returncode = proc.wait()
            err_thread.join(timeout=2)
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()

        return self._parse_result(
            provider,
            start_date,
            last_line,
            "".join(stderr_chunks).strip(),
            returncode,
        )

    def _parse_result(
        self,
        provider: Provider,
        start_date: date,
        raw_out: str,
        stderr: str,
        returncode: int,
    ) -> ScrapeResult:
        if not raw_out:
            return ScrapeResult(
                provider=provider,
                start_date=start_date,
                error=stderr or f"exit code {returncode}",
            )

        try:
            data = json.loads(raw_out.splitlines()[-1])
        except json.JSONDecodeError as exc:
            return ScrapeResult(
                provider=provider,
                start_date=start_date,
                error=f"Invalid JSON from scraper: {exc}",
            )

        if not data.get("success"):
            err_type = data.get("errorType") or "SCRAPE_FAILED"
            err_msg = data.get("errorMessage") or stderr or "Unknown error"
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
