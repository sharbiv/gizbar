from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from gizbar.domain import Provider, ScrapeResult
from gizbar.ports import CredentialProvider, Scraper, TransactionSink

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SyncSummary:
    provider: Provider
    ok: bool
    accounts: int = 0
    transactions: int = 0
    written_by_sink: tuple[tuple[str, int], ...] = ()
    error: str | None = None


class SyncPipeline:
    """Coordinates scraping configured providers and fanning results out to sinks."""

    def __init__(
        self,
        scraper: Scraper,
        sinks: Sequence[TransactionSink],
        credentials: CredentialProvider,
        *,
        lookback_days: int = 45,
    ) -> None:
        self._scraper = scraper
        self._sinks = tuple(sinks)
        self._credentials = credentials
        self._lookback_days = lookback_days

    def run(
        self,
        providers: Sequence[Provider] | None = None,
        *,
        lookback_days: int | None = None,
        today: date | None = None,
    ) -> list[SyncSummary]:
        target_providers = (
            list(providers) if providers else self._credentials.configured_providers()
        )
        days = lookback_days if lookback_days is not None else self._lookback_days
        start_date = (today or date.today()) - timedelta(days=days)
        summaries: list[SyncSummary] = []

        for provider in target_providers:
            summaries.append(self._sync_one(provider, start_date))
        return summaries

    def _sync_one(self, provider: Provider, start_date: date) -> SyncSummary:
        try:
            creds = self._credentials.get(provider)
            result = self._scraper.scrape(provider, creds, start_date)
        except Exception as exc:  # noqa: BLE001
            log.error("Provider %s failed before sink dispatch: %s", provider.value, exc)
            result = ScrapeResult(provider=provider, start_date=start_date, error=str(exc))

        sink_counts: list[tuple[str, int]] = []
        for sink in self._sinks:
            sink_name = type(sink).__name__
            try:
                count = sink.write(result)
                sink_counts.append((sink_name, count))
            except Exception as exc:  # noqa: BLE001
                log.error("Sink %s failed for %s: %s", sink_name, provider.value, exc)
                sink_counts.append((sink_name, -1))

        txn_total = sum(len(acc.transactions) for acc in result.accounts)
        return SyncSummary(
            provider=provider,
            ok=result.ok,
            accounts=len(result.accounts),
            transactions=txn_total,
            written_by_sink=tuple(sink_counts),
            error=result.error,
        )
