from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any


class Provider(StrEnum):
    HAPOALIM = "hapoalim"
    MAX = "max"
    ISRACARD = "isracard"
    AMEX = "amex"


class TransactionStatus(StrEnum):
    COMPLETED = "completed"
    PENDING = "pending"


@dataclass(frozen=True, slots=True)
class Installments:
    number: int
    total: int


@dataclass(frozen=True, slots=True)
class Transaction:
    provider: Provider
    account_number: str
    date: str  # YYYY-MM-DD
    processed_date: str  # YYYY-MM-DD or ""
    charged_amount: float
    original_amount: float
    original_currency: str
    description: str
    memo: str
    category: str
    status: TransactionStatus
    identifier: str
    installments: Installments | None
    fingerprint: str


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    provider: Provider
    account_number: str
    balance: float | None
    transactions: tuple[Transaction, ...]


@dataclass(frozen=True, slots=True)
class ScrapeResult:
    provider: Provider
    start_date: date
    accounts: tuple[AccountSnapshot, ...] = ()
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def normalize_iso_date(raw: str | None) -> str:
    if not raw:
        return ""
    return raw.strip()[:10]


def _normalize_text(raw: str | None) -> str:
    return " ".join((raw or "").strip().split())


def make_fingerprint(
    *,
    provider: Provider,
    account_number: str,
    txn_date: str,
    charged_amount: float,
    description: str,
    identifier: str,
    installments: Installments | None,
    occurrence: int = 0,
) -> str:
    """Deterministic SHA-256 prefix uniquely identifying a transaction."""
    cents = round(charged_amount * 100)
    inst = f"{installments.number}/{installments.total}" if installments else ""
    parts = [
        provider.value,
        account_number.strip(),
        txn_date,
        str(cents),
        identifier.strip() or _normalize_text(description).lower(),
        inst,
        str(occurrence),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


def parse_raw_transactions(
    provider: Provider,
    account_number: str,
    raw_txns: list[dict[str, Any]],
) -> tuple[Transaction, ...]:
    """Normalize raw israeli-bank-scrapers transaction dicts into domain objects."""
    seen: Counter[tuple[Any, ...]] = Counter()
    parsed: list[Transaction] = []

    for raw in raw_txns:
        txn_date = normalize_iso_date(raw.get("date"))
        processed_date = normalize_iso_date(raw.get("processedDate"))
        charged = float(raw.get("chargedAmount", 0.0))
        original = float(raw.get("originalAmount", charged))
        currency = str(raw.get("originalCurrency") or "ILS").upper()
        description = _normalize_text(raw.get("description"))
        memo = _normalize_text(raw.get("memo"))
        category = _normalize_text(raw.get("category"))
        raw_status = str(raw.get("status", "completed")).lower()
        status = (
            TransactionStatus.PENDING
            if raw_status == TransactionStatus.PENDING
            else TransactionStatus.COMPLETED
        )
        identifier = str(raw["identifier"]).strip() if raw.get("identifier") is not None else ""

        raw_inst = raw.get("installments")
        installments = (
            Installments(number=int(raw_inst["number"]), total=int(raw_inst["total"]))
            if isinstance(raw_inst, dict) and raw_inst.get("number") and raw_inst.get("total")
            else None
        )

        # Disambiguate identical same-day purchases (e.g. two identical coffees)
        dedupe_key = (
            txn_date,
            round(charged * 100),
            identifier or description.lower(),
            installments,
        )
        occurrence = seen[dedupe_key]
        seen[dedupe_key] += 1

        fp = make_fingerprint(
            provider=provider,
            account_number=account_number,
            txn_date=txn_date,
            charged_amount=charged,
            description=description,
            identifier=identifier,
            installments=installments,
            occurrence=occurrence,
        )
        parsed.append(
            Transaction(
                provider=provider,
                account_number=account_number,
                date=txn_date,
                processed_date=processed_date,
                charged_amount=charged,
                original_amount=original,
                original_currency=currency,
                description=description,
                memo=memo,
                category=category,
                status=status,
                identifier=identifier,
                installments=installments,
                fingerprint=fp,
            )
        )

    return tuple(parsed)
