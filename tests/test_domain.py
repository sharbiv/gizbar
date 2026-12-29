from gizbar.domain import Provider, TransactionStatus, parse_raw_transactions


def test_parse_disambiguates_identical_same_day_transactions() -> None:
    raw = [
        {"date": "2026-12-10T10:00:00Z", "chargedAmount": -18.5, "description": "  Cafe   Joe "},
        {"date": "2026-12-10T15:00:00Z", "chargedAmount": -18.5, "description": "Cafe Joe"},
    ]
    txns = parse_raw_transactions(Provider.MAX, "4580-1111", raw)
    assert len(txns) == 2
    assert txns[0].description == "Cafe Joe"
    assert txns[0].fingerprint != txns[1].fingerprint


def test_parse_installments_and_status() -> None:
    raw = [
        {
            "date": "2026-12-12T00:00:00Z",
            "chargedAmount": -400.0,
            "originalAmount": -1200.0,
            "originalCurrency": "ils",
            "description": "KSP",
            "identifier": 12345,
            "status": "pending",
            "installments": {"number": 1, "total": 3},
        }
    ]
    [txn] = parse_raw_transactions(Provider.ISRACARD, "5326-2222", raw)
    assert txn.status is TransactionStatus.PENDING
    assert txn.original_currency == "ILS"
    assert txn.installments is not None
    assert (txn.installments.number, txn.installments.total) == (1, 3)


def test_parse_handles_null_charged_amount_on_pending_foreign_charge() -> None:
    raw = [
        {
            "date": "2026-12-25",
            "chargedAmount": None,
            "originalAmount": -29.99,
            "originalCurrency": "USD",
            "description": "AWS",
            "status": "pending",
        }
    ]
    [txn] = parse_raw_transactions(Provider.AMEX, "3755-3333", raw)
    assert txn.charged_amount == -29.99
    assert txn.original_amount == -29.99


def test_normalize_iso_date_converts_utc_midnight_to_israel_date() -> None:
    raw = [
        # 2026-11-01 00:00 Asia/Jerusalem (winter UTC+2) -> 2026-10-31T22:00:00.000Z
        {"date": "2026-10-31T22:00:00.000Z", "chargedAmount": -100.0, "description": "Winter"},
        # 2026-06-21 00:00 Asia/Jerusalem (summer DST UTC+3) -> 2026-06-20T21:00:00.000Z
        {"date": "2026-06-20T21:00:00.000Z", "chargedAmount": -50.0, "description": "Summer"},
    ]
    txns = parse_raw_transactions(Provider.MAX, "1111", raw)
    assert [t.date for t in txns] == ["2026-11-01", "2026-06-21"]
