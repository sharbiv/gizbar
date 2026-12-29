from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace

from gizbar.domain import ALL_CARD_SETTLEMENT_KEYWORDS, BANK_PROVIDERS, Transaction, clean_text

# Strip order suffixes (*AB12CD34), intraword quotes, separator punctuation, and branch digits.
_ORDER_CODE_RE = re.compile(r"\*[A-Za-z0-9_-]+.*$")
_INTRAWORD_PUNCT_RE = re.compile(r"[\"'״׳`]+")
_SEP_PUNCT_RE = re.compile(r"[.,/\\()\-]+")
_TRAILING_DIGITS_RE = re.compile(r"[\s#]+\d+$")

# Generic bank descriptors whose real payee lives in `memo` rather than `description`.
_GENERIC_BANK_KEYS: frozenset[str] = frozenset(
    {
        "הוראת קבע",
        "העברה",
        "העברה בנקאית",
        "העברה לאחר",
        "העב לאחר",
        "העב לאחר נייד",
    }
)

# Recurring Israeli bill/institution keywords (run before coarse bank MCCs).
_RECURRING_BILL_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("משכנתא",), "Mortgage"),
    (
        (
            "סלקום",
            "פרטנר",
            "פלאפון",
            "בזק",
            "חברת החשמל",
            "פזגז",
            "דור גז",
            "אמישראגז",
            "מקורות",
            "מי כרמל",
            "מי אביבים",
        ),
        "Utilities",
    ),
    (("צהרונים", "קייטנות", "גן ילדים", "מעון יום"), "Education"),
)

# Fallback mapping from Israeli issuer Hebrew MCC labels to canonical English categories.
_HEBREW_MCC_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("מזון וצריכה", "סופרמרקט", "מרכול", "מכולת", "מזון ומשקאות קמעונאי"), "Groceries"),
    (("מסעדות", "בתי קפה", "קפה וברים", "מזון מהיר", "מזון ומשקאות", "אוכל"), "Food"),
    (("דלק", "אנרגיה", "תחנות דלק"), "Gas"),
    (("ביטוח",), "Insurance"),
    (("רפואה", "בריאות", "קופת חולים", "שיניים", "אופטיקה"), "Health"),
    (("פארם", "בתי מרקחת"), "Health"),
    (("אופנה", "הלבשה", "ביגוד", "הנעלה"), "Clothing"),
    (
        ("תקשורת", "עירייה", "עיריות", "ממשלה", "חברת החשמל", "חשמל ומים", "מים", "ארנונה"),
        "Utilities",
    ),
    (("העברת כספים", "מזומן", "כספומט", "משיכת"), "Cash"),
)


def normalize_merchant_key(description: str) -> str:
    """Reduce dynamic merchant strings (order IDs, quotes, branch numbers) to a stable key."""
    base = clean_text(description).lower()
    base = _ORDER_CODE_RE.sub("", base)
    base = _INTRAWORD_PUNCT_RE.sub("", base)
    base = _SEP_PUNCT_RE.sub(" ", base)
    base = _TRAILING_DIGITS_RE.sub("", base)
    return " ".join(base.split())


class SmartCategorizer:
    """3-tier categorizer: (1) learned merchant history, (2) bills/MCC map, (3) General."""

    def __init__(
        self,
        history: Iterable[tuple[str, str, str, int]] = (),
    ) -> None:
        self._exact: dict[str, str] = {}
        self._by_key: dict[str, str] = {}
        self._by_generic_memo: dict[tuple[str, str], str] = {}

        # History arrives ordered by descending frequency so first seen wins.
        for desc, cat, memo, _freq in history:
            clean_cat = clean_text(cat)
            if not clean_cat or clean_cat == "General":
                continue

            norm_desc = clean_text(desc).lower()
            mkey = normalize_merchant_key(desc)
            if mkey in _GENERIC_BANK_KEYS:
                memo_key = normalize_merchant_key(memo)
                if (
                    memo_key
                    and memo_key != "general"
                    and (mkey, memo_key) not in self._by_generic_memo
                ):
                    self._by_generic_memo[(mkey, memo_key)] = clean_cat
                continue

            if norm_desc and norm_desc not in self._exact:
                self._exact[norm_desc] = clean_cat
            if mkey and mkey not in self._by_key:
                self._by_key[mkey] = clean_cat

    def categorize(self, txn: Transaction) -> Transaction:
        norm_desc = clean_text(txn.description).lower()
        norm_memo = clean_text(txn.memo).lower()
        mkey = normalize_merchant_key(txn.description)

        # Checking-bank credit card payoffs take precedence over learned history.
        if (
            txn.provider in BANK_PROVIDERS
            and txn.charged_amount < 0
            and any(kw in norm_desc for kw in ALL_CARD_SETTLEMENT_KEYWORDS)
        ):
            return replace(txn, category="Credit Card Payment")

        # Tier 1: learned category from DB history (never copy per-transaction memos).
        if mkey in _GENERIC_BANK_KEYS:
            memo_key = normalize_merchant_key(txn.memo)
            matched_cat = self._by_generic_memo.get((mkey, memo_key)) if memo_key else None
        else:
            matched_cat = self._exact.get(norm_desc) or self._by_key.get(mkey)
        if matched_cat is not None:
            return replace(txn, category=matched_cat)

        # Default unseen positive inflows on checking accounts to Income.
        if txn.provider in BANK_PROVIDERS and txn.charged_amount > 0:
            return replace(txn, category="Income")

        # Tier 2a: recurring Israeli bill keywords on description + memo.
        combined = f"{norm_desc} {norm_memo}"
        for keywords, target_cat in _RECURRING_BILL_RULES:
            if any(kw in combined for kw in keywords):
                return replace(txn, category=target_cat)

        # Tier 2b: translate bank Hebrew MCC into canonical English category.
        raw_cat = txn.raw_category or txn.category
        for keywords, target_cat in _HEBREW_MCC_RULES:
            if any(kw in raw_cat for kw in keywords):
                return replace(txn, category=target_cat)

        # Preserve already-English curated categories.
        cleaned_cat = clean_text(txn.category)
        if cleaned_cat and cleaned_cat.isascii():
            return replace(txn, category=cleaned_cat)

        # Tier 3: default fallback.
        return replace(txn, category="General")
