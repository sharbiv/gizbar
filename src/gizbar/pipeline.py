from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from gizbar.domain import Provider, ScrapeResult
from gizbar.ports import Categorizer, CredentialProvider, Scraper, TransactionSink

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
    """Coordinates scraping configured providers, categorizing, and fanning out to sinks."""

    def __init__(
        self,
        scraper: Scraper,
        sinks: Sequence[TransactionSink],
        credentials: CredentialProvider,
        *,
        categorizer: Categorizer | None = None,
        min_date_cutoffs: dict[tuple[str, str], str] | None = None,
        lookback_days: int = 45,
        provider_delay_seconds: float = 0.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._scraper = scraper
        self._sinks = tuple(sinks)
        self._credentials = credentials
        self._categorizer = categorizer
        self._min_date_cutoffs = min_date_cutoffs or {}
        self._lookback_days = lookback_days
        self._provider_delay = provider_delay_seconds
        self._sleep = sleep_fn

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

        for idx, provider in enumerate(target_providers):
            if idx > 0 and self._provider_delay > 0:
                log.info(
                    "Rate-limit cooldown: waiting %.1fs before %s",
                    self._provider_delay,
                    provider.value,
                )
                self._sleep(self._provider_delay)
            summaries.append(self._sync_one(provider, start_date))
        return summaries

    def _sync_one(self, provider: Provider, start_date: date) -> SyncSummary:
        try:
            creds = self._credentials.get(provider)
            result = self._scraper.scrape(provider, creds, start_date)
        except Exception as exc:  # noqa: BLE001
            log.error("Provider %s failed before sink dispatch: %s", provider.value, exc)
            result = ScrapeResult(provider=provider, start_date=start_date, error=str(exc))

        if result.ok and self._min_date_cutoffs:
            result = self._filter_after_cutoffs(result, self._min_date_cutoffs)
        if result.ok and self._categorizer is not None:
            result = self._apply_categorizer(result, self._categorizer)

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

    @staticmethod
    def _filter_after_cutoffs(
        result: ScrapeResult,
        cutoffs: dict[tuple[str, str], str],
    ) -> ScrapeResult:
        """Drop live rows on or before an account's imported historical watermark."""
        filtered_accounts = []
        for acc in result.accounts:
            cutoff = cutoffs.get((acc.provider.value, acc.account_number))
            if not cutoff:
                filtered_accounts.append(acc)
            else:
                kept = tuple(t for t in acc.transactions if t.date > cutoff)
                filtered_accounts.append(replace(acc, transactions=kept))
        return replace(result, accounts=tuple(filtered_accounts))

    @staticmethod
    def _apply_categorizer(result: ScrapeResult, categorizer: Categorizer) -> ScrapeResult:
        enriched_accounts = tuple(
            replace(
                acc,
                transactions=tuple(categorizer.categorize(t) for t in acc.transactions),
            )
            for acc in result.accounts
        )
        return replace(result, accounts=enriched_accounts)
