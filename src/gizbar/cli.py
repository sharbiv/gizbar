from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from gizbar.categorizer import SmartCategorizer
from gizbar.config import EnvCredentialProvider, Settings
from gizbar.domain import Provider
from gizbar.otp import GoogleSheetsOtpProvider, TerminalOtpProvider, send_push_notification
from gizbar.pipeline import SyncPipeline
from gizbar.ports import CredentialProvider, OtpProvider, Scraper, TransactionSink
from gizbar.scrapers import MockScraper, NodeScraper
from gizbar.scrapers.mock_scraper import MOCK_PROVIDERS
from gizbar.sinks import GoogleSheetsSink, SQLiteSink


class _MockCredentialProvider:
    def configured_providers(self) -> list[Provider]:
        return list(MOCK_PROVIDERS)

    def get(self, provider: Provider) -> dict[str, str]:  # noqa: ARG002
        return {"mock": "true"}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gizbar", description="Personal finance sync pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    sync_cmd = sub.add_parser("sync", help="Scrape configured institutions and update sinks")
    sync_cmd.add_argument(
        "--providers",
        help="Comma-separated provider IDs (e.g. hapoalim,leumi,max,isracard,amex,visaCal)",
    )
    sync_cmd.add_argument("--days", type=int, help="Override lookback window in days")
    sync_cmd.add_argument(
        "--additional-info",
        action="store_true",
        help="Fetch extra per-transaction metadata (e.g. categories on Isracard/Amex; slower)",
    )
    sync_cmd.add_argument(
        "--interactive-otp",
        action="store_true",
        help="Prompt in terminal if an SMS OTP is requested (use for initial device trust)",
    )
    sync_cmd.add_argument(
        "--verbose",
        action="store_true",
        help="Enable scraper diagnostic logs on stderr (never prints credentials)",
    )
    sync_cmd.add_argument("--mock", action="store_true", help="Use local fixture data (no network)")

    query_cmd = sub.add_parser("query", help="Run a read-only SQL query against the local DB")
    query_cmd.add_argument("sql", help="SELECT query to execute")

    sub.add_parser(
        "sync-sheets",
        help="Rebuild the Google Sheets Transactions tab cleanly from SQLite",
    )

    backup_cmd = sub.add_parser("backup", help="Create an online SQLite backup snapshot")
    backup_cmd.add_argument("dest", type=Path, help="Destination .db file path")

    return parser


def _resolve_otp_provider(args: argparse.Namespace, settings: Settings) -> OtpProvider | None:
    if args.interactive_otp:
        return TerminalOtpProvider()
    if settings.sheet_id and settings.google_credentials_path:
        notifier = (
            (lambda title, body: send_push_notification(settings.notify_url, title, body))  # type: ignore[arg-type]
            if settings.notify_url
            else None
        )
        return GoogleSheetsOtpProvider(
            settings.sheet_id,
            settings.google_credentials_path,
            notifier=notifier,
            timeout_seconds=settings.otp_timeout_seconds,
        )
    return None


def _cmd_sync(args: argparse.Namespace, settings: Settings) -> int:
    sqlite_sink = SQLiteSink(settings.db_path)
    sinks: list[TransactionSink] = [sqlite_sink]
    if settings.sheet_id and settings.google_credentials_path:
        sinks.append(GoogleSheetsSink(settings.sheet_id, settings.google_credentials_path))

    categorizer = SmartCategorizer(sqlite_sink.merchant_category_history())
    additional_info = args.additional_info or settings.additional_info

    scraper: Scraper
    creds: CredentialProvider
    if args.mock:
        scraper = MockScraper()
        creds = _MockCredentialProvider()
    else:
        scraper = NodeScraper(
            settings.scraper_script,
            combine_installments=settings.combine_installments,
            additional_info=additional_info,
            request_delay_ms=settings.request_delay_ms,
            verbose=args.verbose,
            show_browser=settings.show_browser,
            browser_profile_dir=settings.browser_profile_dir,
            otp_provider=_resolve_otp_provider(args, settings),
        )
        creds = EnvCredentialProvider()

    providers = (
        [Provider.parse(p) for p in args.providers.split(",") if p.strip()]
        if args.providers
        else None
    )

    delay = 0.0 if args.mock else settings.provider_delay_seconds
    pipeline = SyncPipeline(
        scraper,
        sinks,
        creds,
        categorizer=categorizer,
        min_date_cutoffs=sqlite_sink.imported_cutoffs(),
        skip_card_settlements=settings.skip_card_settlements,
        ignore_patterns=settings.ignore_patterns,
        lookback_days=settings.lookback_days,
        provider_delay_seconds=delay,
    )
    summaries = pipeline.run(providers=providers, lookback_days=args.days)

    if not summaries:
        print("No providers configured. Set GIZBAR_* env vars or pass --mock.", file=sys.stderr)
        return 1

    had_error = False
    for s in summaries:
        status = "OK" if s.ok else f"ERR ({s.error})"
        writes = ", ".join(f"{name}={n}" for name, n in s.written_by_sink)
        print(
            f"[{s.provider.value:8}] {status} | "
            f"accounts={s.accounts} txns={s.transactions} ({writes})"
        )
        if not s.ok:
            had_error = True
    return 1 if had_error else 0


def _cmd_sync_sheets(settings: Settings) -> int:
    if not settings.sheet_id or not settings.google_credentials_path:
        print(
            "Google Sheets is not configured. Set GIZBAR_SHEET_ID and "
            "GIZBAR_GOOGLE_CREDENTIALS_PATH.",
            file=sys.stderr,
        )
        return 1

    db_rows = SQLiteSink(settings.db_path).query(
        """
        SELECT fingerprint, date, processed_date, provider, account_number,
               charged_amount, original_amount, original_currency,
               description, category, memo, installment_number, installment_total
        FROM transactions
        WHERE status = 'completed'
        ORDER BY date ASC, provider ASC, fingerprint ASC
        """
    )
    sheet_rows = [
        [
            r["fingerprint"],
            r["date"],
            r["processed_date"],
            r["provider"],
            r["account_number"],
            r["charged_amount"],
            r["original_amount"],
            r["original_currency"],
            r["description"],
            r["category"],
            r["memo"],
            f"{r['installment_number']}/{r['installment_total']}"
            if r["installment_number"] and r["installment_total"]
            else "",
        ]
        for r in db_rows
    ]
    sink = GoogleSheetsSink(settings.sheet_id, settings.google_credentials_path)
    written = sink.replace_all(sheet_rows)
    print(f"[SYNC-SHEETS] Replaced 'Transactions' with {written} completed rows from SQLite")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _build_parser().parse_args(argv)
    settings = Settings.from_env()

    if args.command == "sync":
        return _cmd_sync(args, settings)
    if args.command == "sync-sheets":
        return _cmd_sync_sheets(settings)
    if args.command == "query":
        rows = SQLiteSink(settings.db_path).query(args.sql)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if args.command == "backup":
        out = SQLiteSink(settings.db_path).backup(args.dest)
        print(f"Backup written to {out}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
