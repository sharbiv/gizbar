from __future__ import annotations

from datetime import date
from typing import Protocol

from gizbar.domain import Provider, ScrapeResult, Transaction


class CredentialProvider(Protocol):
    def configured_providers(self) -> list[Provider]: ...

    def get(self, provider: Provider) -> dict[str, str]: ...


class OtpProvider(Protocol):
    def retrieve_otp(self, provider: Provider, hint: str = "") -> str: ...


class Categorizer(Protocol):
    def categorize(self, txn: Transaction) -> Transaction: ...


class Scraper(Protocol):
    def scrape(
        self,
        provider: Provider,
        credentials: dict[str, str],
        start_date: date,
    ) -> ScrapeResult: ...


class TransactionSink(Protocol):
    def write(self, result: ScrapeResult) -> int: ...
