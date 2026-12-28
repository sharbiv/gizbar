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
