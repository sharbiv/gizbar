from __future__ import annotations

from datetime import date
from typing import Any

from gizbar.domain import AccountSnapshot, Provider, ScrapeResult, parse_raw_transactions

_FIXTURES: dict[Provider, list[dict[str, Any]]] = {
    Provider.HAPOALIM: [
        {
            "accountNumber": "12-345-678901",
            "balance": 24500.50,
            "txns": [
                {
                    "date": "2026-12-01T00:00:00.000Z",
                    "processedDate": "2026-12-01T00:00:00.000Z",
                    "chargedAmount": 18500.0,
                    "originalAmount": 18500.0,
                    "originalCurrency": "ILS",
                    "description": "משכורת",
                    "memo": "Salary",
                    "category": "Income",
                    "status": "completed",
                    "identifier": 900101,
                },
                {
                    "date": "2026-12-05T00:00:00.000Z",
                    "processedDate": "2026-12-05T00:00:00.000Z",
                    "chargedAmount": -6200.0,
                    "originalAmount": -6200.0,
                    "originalCurrency": "ILS",
                    "description": "שכר דירה",
                    "memo": "Rent",
                    "category": "Housing",
                    "status": "completed",
                    "identifier": 900102,
                },
            ],
        }
    ],
    Provider.MAX: [
        {
            "accountNumber": "4580-1111",
            "balance": None,
            "txns": [
                {
                    "date": "2026-12-10T00:00:00.000Z",
                    "processedDate": "2026-12-10T00:00:00.000Z",
                    "chargedAmount": -312.40,
                    "originalAmount": -312.40,
                    "originalCurrency": "ILS",
                    "description": "שופרסל דיל",
                    "category": "Groceries",
                    "status": "completed",
                    "identifier": 551001,
                },
                {
                    "date": "2026-12-26T00:00:00.000Z",
                    "processedDate": "2026-12-26T00:00:00.000Z",
                    "chargedAmount": -48.00,
                    "originalAmount": -48.00,
                    "originalCurrency": "ILS",
                    "description": "ארומה אספרסו בר",
                    "category": "Dining",
                    "status": "pending",
                },
            ],
        }
    ],
    Provider.ISRACARD: [
        {
            "accountNumber": "5326-2222",
            "balance": None,
            "txns": [
                {
                    "date": "2026-12-12T00:00:00.000Z",
                    "processedDate": "2026-12-15T00:00:00.000Z",
                    "chargedAmount": -400.00,
                    "originalAmount": -1200.00,
                    "originalCurrency": "ILS",
                    "description": "KSP מחשבים",
                    "category": "Electronics",
                    "status": "completed",
                    "identifier": 771001,
                    "installments": {"number": 1, "total": 3},
                }
            ],
        }
    ],
    Provider.AMEX: [
        {
            "accountNumber": "3755-3333",
            "balance": None,
            "txns": [
                {
                    "date": "2026-12-18T00:00:00.000Z",
                    "processedDate": "2026-12-20T00:00:00.000Z",
                    "chargedAmount": -74.20,
                    "originalAmount": -20.00,
                    "originalCurrency": "USD",
                    "description": "OPENAI *CHATGPT",
                    "category": "Software",
                    "status": "completed",
                    "identifier": 881001,
                }
            ],
        }
    ],
}


MOCK_PROVIDERS: tuple[Provider, ...] = tuple(_FIXTURES.keys())


class MockScraper:
    """Deterministic local fixture scraper for credential-free testing."""

    def scrape(
        self,
        provider: Provider,
        credentials: dict[str, str],  # noqa: ARG002
        start_date: date,
    ) -> ScrapeResult:
        accounts = tuple(
            AccountSnapshot(
                provider=provider,
                account_number=acc["accountNumber"],
                balance=acc["balance"],
                transactions=parse_raw_transactions(provider, acc["accountNumber"], acc["txns"]),
            )
            for acc in _FIXTURES.get(provider, ())
        )
        return ScrapeResult(provider=provider, start_date=start_date, accounts=accounts)
