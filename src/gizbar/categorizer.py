from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace

from gizbar.domain import BANK_PROVIDERS, Transaction, clean_text

# Strip order suffixes (*AB12CD34), Hebrew/ASCII punctuation, and trailing branch digits.
_ORDER_CODE_RE = re.compile(r"\*[A-Za-z0-9_-]+.*$")
_PUNCT_RE = re.compile(r"[\"'״׳`.,/\\()\-]+")
_TRAILING_DIGITS_RE = re.compile(r"[\s#]+\d+$")

# Outbound bank checking debits that settle itemized credit card bills (avoid double-counting).
_CARD_SETTLEMENT_KEYWORDS: tuple[str, ...] = (
    "ישראכרט",
    "אמריקן אקספרס",
    "מקס איט",
    "לאומי קארד",
    "ויזה כאל",
    "כ.א.ל",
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
    base = _PUNCT_RE.sub("", base)
    base = _TRAILING_DIGITS_RE.sub("", base)
    return " ".join(base.split())


class SmartCategorizer:
    """3-tier categorizer: (1) learned merchant history, (2) Hebrew MCC map, (3) General."""

    def __init__(
        self,
        history: Iterable[tuple[str, str, str, int]] = (),
    ) -> None:
        self._exact: dict[str, tuple[str, str]] = {}
        self._by_key: dict[str, tuple[str, str]] = {}

        # History arrives ordered by descending frequency so first seen wins.
        for desc, cat, memo, _freq in history:
            norm_desc = clean_text(desc).lower()
            clean_cat = clean_text(cat) or "General"
            clean_memo = clean_text(memo)
            if norm_desc and norm_desc not in self._exact:
                self._exact[norm_desc] = (clean_cat, clean_memo)
            mkey = normalize_merchant_key(desc)
            if mkey and mkey not in self._by_key:
                self._by_key[mkey] = (clean_cat, clean_memo)

    def categorize(self, txn: Transaction) -> Transaction:
        norm_desc = clean_text(txn.description).lower()
        mkey = normalize_merchant_key(txn.description)

        # Tier 1: exact or normalized merchant match from DB history.
        matched = self._exact.get(norm_desc) or self._by_key.get(mkey)
        if matched is not None:
            cat, learned_memo = matched
            memo = txn.memo or learned_memo
            return replace(txn, category=cat, memo=memo)

        # Bank checking account heuristics (avoid double-counting card bill debits & tag inflows).
        if txn.provider in BANK_PROVIDERS:
            if txn.charged_amount < 0 and any(kw in norm_desc for kw in _CARD_SETTLEMENT_KEYWORDS):
                return replace(txn, category="Credit Card Payment")
            if txn.charged_amount > 0:
                return replace(txn, category="Income")

        # Tier 2: translate bank Hebrew MCC into canonical English category.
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
