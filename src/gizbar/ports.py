from __future__ import annotations

from datetime import date
from typing import Protocol

from gizbar.domain import Provider, ScrapeResult


class CredentialProvider(Protocol):
    def configured_providers(self) -> list[Provider]: ...

    def get(self, provider: Provider) -> dict[str, str]: ...


class Scraper(Protocol):
    def scrape(
        self,
        provider: Provider,
        credentials: dict[str, str],
        start_date: date,
    ) -> ScrapeResult: ...


class TransactionSink(Protocol):
    def write(self, result: ScrapeResult) -> int: ...
