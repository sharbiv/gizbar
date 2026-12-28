from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from gizbar.config import EnvCredentialProvider, Settings
from gizbar.domain import Provider
from gizbar.pipeline import SyncPipeline
from gizbar.ports import CredentialProvider, Scraper, TransactionSink
from gizbar.scrapers import MockScraper, NodeScraper
from gizbar.sinks import GoogleSheetsSink, SQLiteSink


class _MockCredentialProvider:
    def configured_providers(self) -> list[Provider]:
        return list(Provider)

    def get(self, provider: Provider) -> dict[str, str]:  # noqa: ARG002
        return {"mock": "true"}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gizbar", description="Personal finance sync pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    sync_cmd = sub.add_parser("sync", help="Scrape configured institutions and update sinks")
    sync_cmd.add_argument(
        "--providers",
        help="Comma-separated subset: hapoalim,max,isracard,amex",
    )
    sync_cmd.add_argument("--days", type=int, help="Override lookback window in days")
    sync_cmd.add_argument("--mock", action="store_true", help="Use local fixture data (no network)")

    query_cmd = sub.add_parser("query", help="Run a read-only SQL query against the local DB")
    query_cmd.add_argument("sql", help="SELECT query to execute")

    backup_cmd = sub.add_parser("backup", help="Create an online SQLite backup snapshot")
    backup_cmd.add_argument("dest", type=Path, help="Destination .db file path")

    return parser


def _cmd_sync(args: argparse.Namespace, settings: Settings) -> int:
    sinks: list[TransactionSink] = [SQLiteSink(settings.db_path)]
    if settings.sheet_id and settings.google_credentials_path:
        sinks.append(GoogleSheetsSink(settings.sheet_id, settings.google_credentials_path))

    scraper: Scraper
    creds: CredentialProvider
    if args.mock:
        scraper = MockScraper()
        creds = _MockCredentialProvider()
    else:
        scraper = NodeScraper(
            settings.scraper_script,
            combine_installments=settings.combine_installments,
            show_browser=settings.show_browser,
            browser_profile_dir=settings.browser_profile_dir,
        )
        creds = EnvCredentialProvider()

    providers = (
        [Provider(p.strip().lower()) for p in args.providers.split(",") if p.strip()]
        if args.providers
        else None
    )

    pipeline = SyncPipeline(scraper, sinks, creds, lookback_days=settings.lookback_days)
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


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _build_parser().parse_args(argv)
    settings = Settings.from_env()

    if args.command == "sync":
        return _cmd_sync(args, settings)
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
