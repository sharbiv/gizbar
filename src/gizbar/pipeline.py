from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from gizbar.domain import (
    BANK_PROVIDERS,
    CARD_SETTLEMENT_KEYWORDS_BY_PROVIDER,
    Provider,
    ScrapeResult,
    clean_text,
)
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
        skip_card_settlements: bool = True,
        ignore_patterns: Sequence[str] = (),
        lookback_days: int = 45,
        provider_delay_seconds: float = 0.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._scraper = scraper
        self._sinks = tuple(sinks)
        self._credentials = credentials
        self._categorizer = categorizer
        self._min_date_cutoffs = min_date_cutoffs or {}
        self._skip_card_settlements = skip_card_settlements
        self._ignore_patterns = tuple(p.strip().lower() for p in ignore_patterns if p.strip())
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

    def _active_settlement_keywords(self) -> tuple[str, ...]:
        if not self._skip_card_settlements:
            return ()
        configured = set(self._credentials.configured_providers())
        return tuple(
            kw
            for provider, kws in CARD_SETTLEMENT_KEYWORDS_BY_PROVIDER.items()
            if provider in configured
            for kw in kws
        )

    def _sync_one(self, provider: Provider, start_date: date) -> SyncSummary:
        try:
            creds = self._credentials.get(provider)
            result = self._scraper.scrape(provider, creds, start_date)
        except Exception as exc:  # noqa: BLE001
            log.error("Provider %s failed before sink dispatch: %s", provider.value, exc)
            result = ScrapeResult(provider=provider, start_date=start_date, error=str(exc))

        if result.ok and self._min_date_cutoffs:
            result = self._filter_after_cutoffs(result, self._min_date_cutoffs)
        if result.ok:
            settlement_kws = self._active_settlement_keywords()
            if settlement_kws or self._ignore_patterns:
                result = self._filter_ignored(result, settlement_kws, self._ignore_patterns)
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
    def _filter_ignored(
        result: ScrapeResult,
        settlement_keywords: tuple[str, ...],
        ignore_patterns: tuple[str, ...],
    ) -> ScrapeResult:
        """Drop double-counted checking-bank card payoffs and user-configured ignore patterns."""
        skipped = 0
        filtered_accounts = []
        for acc in result.accounts:
            kept = []
            for t in acc.transactions:
                desc = clean_text(t.description).lower()
                memo = clean_text(t.memo).lower()
                is_card_payoff = (
                    t.provider in BANK_PROVIDERS
                    and t.charged_amount < 0
                    and any(kw in desc for kw in settlement_keywords)
                )
                is_ignored = any(pat in desc or pat in memo for pat in ignore_patterns)
                if is_card_payoff or is_ignored:
                    skipped += 1
                    continue
                kept.append(t)
            filtered_accounts.append(replace(acc, transactions=tuple(kept)))
        if skipped:
            log.info(
                "Skipped %d ignored/card-settlement txn(s) for %s",
                skipped,
                result.provider.value,
            )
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
