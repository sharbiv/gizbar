from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

_BIDI_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_IL_TZ = ZoneInfo("Asia/Jerusalem")


class Provider(StrEnum):
    # Banks
    HAPOALIM = "hapoalim"
    LEUMI = "leumi"
    DISCOUNT = "discount"
    MERCANTILE = "mercantile"
    MIZRAHI = "mizrahi"
    BEINLEUMI = "beinleumi"
    OTSAR_HAHAYAL = "otsarHahayal"
    MASSAD = "massad"
    PAGI = "pagi"
    YAHAV = "yahav"
    UNION = "union"
    ONE_ZERO = "oneZero"
    # Credit cards & clubs
    MAX = "max"
    ISRACARD = "isracard"
    AMEX = "amex"
    VISA_CAL = "visaCal"
    BEHATSDAA = "behatsdaa"
    BEYAHAD_BISHVILHA = "beyahadBishvilha"

    @classmethod
    def parse(cls, raw: str) -> Provider:
        """Case- and underscore-insensitive lookup (e.g. 'visacal' / 'visa_cal' -> VISA_CAL)."""
        needle = raw.strip().lower().replace("_", "").replace("-", "")
        for member in cls:
            if member.value.lower() == needle or member.name.lower().replace("_", "") == needle:
                return member
        valid = ", ".join(m.value for m in cls)
        raise ValueError(f"Unknown provider '{raw}'. Supported: {valid}")


BANK_PROVIDERS: frozenset[Provider] = frozenset(
    {
        Provider.HAPOALIM,
        Provider.LEUMI,
        Provider.DISCOUNT,
        Provider.MERCANTILE,
        Provider.MIZRAHI,
        Provider.BEINLEUMI,
        Provider.OTSAR_HAHAYAL,
        Provider.MASSAD,
        Provider.PAGI,
        Provider.YAHAV,
        Provider.UNION,
        Provider.ONE_ZERO,
    }
)

# Outbound checking-bank debit substrings that settle itemized credit card bills.
CARD_SETTLEMENT_KEYWORDS_BY_PROVIDER: dict[Provider, tuple[str, ...]] = {
    Provider.MAX: ("מקס איט", "לאומי קארד"),
    Provider.ISRACARD: ("ישראכרט",),
    Provider.AMEX: ("אמריקן אקספרס", "פרימיום אקספרס"),
    Provider.VISA_CAL: ("ויזה כאל", "כ.א.ל", "כרטיסי אשראי לישראל", "דיינרס"),
}

ALL_CARD_SETTLEMENT_KEYWORDS: tuple[str, ...] = tuple(
    kw for kws in CARD_SETTLEMENT_KEYWORDS_BY_PROVIDER.values() for kw in kws
)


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
    raw_category: str = ""
    source: str = "scraper"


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
    """Parse ISO dates/timestamps into Israel local YYYY-MM-DD (handles T21/22:00:00Z midnights)."""
    if not raw:
        return ""
    text = raw.strip()
    if "T" in text:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                return dt.astimezone(_IL_TZ).date().isoformat()
            return dt.date().isoformat()
        except ValueError:
            pass
    return text[:10]


def clean_text(raw: str | None) -> str:
    """Strip hidden BiDi control chars and collapse internal whitespace."""
    if not raw:
        return ""
    stripped = _BIDI_RE.sub("", raw)
    return " ".join(stripped.strip().split())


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
        identifier.strip() or clean_text(description).lower(),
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
        raw_charged = raw.get("chargedAmount")
        raw_original = raw.get("originalAmount")
        fallback = raw_original if raw_original is not None else 0.0
        charged = float(raw_charged if raw_charged is not None else fallback)
        original = float(raw_original if raw_original is not None else charged)
        currency = str(raw.get("originalCurrency") or "ILS").upper()
        description = clean_text(raw.get("description"))
        memo = clean_text(raw.get("memo"))
        raw_cat = clean_text(raw.get("category"))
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
                category=raw_cat,
                status=status,
                identifier=identifier,
                installments=installments,
                fingerprint=fp,
                raw_category=raw_cat,
                source="scraper",
            )
        )

    return tuple(parsed)
