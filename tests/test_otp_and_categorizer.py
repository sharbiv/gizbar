import io
from datetime import date
from pathlib import Path

from gizbar.categorizer import SmartCategorizer
from gizbar.domain import (
    AccountSnapshot,
    Provider,
    ScrapeResult,
    Transaction,
    TransactionStatus,
    make_fingerprint,
    parse_raw_transactions,
)
from gizbar.otp import GoogleSheetsOtpProvider, TerminalOtpProvider
from gizbar.pipeline import SyncPipeline
from gizbar.scrapers.node_scraper import NodeScraper
from gizbar.sinks.sqlite_sink import SQLiteSink


class _FakeOtpSheet:
    def __init__(self, scheduled_code: str) -> None:
        self._scheduled = scheduled_code
        self.cells: list[list[str]] = [["", ""], ["", ""]]
        self.polls = 0

    def update(self, *, values: list[list[str]], range_name: str) -> None:
        if range_name == "A1:B2":
            self.cells = [list(r) for r in values]
        elif range_name == "B2":
            self.cells[1][1] = values[0][0]

    def row_values(self, idx: int) -> list[str]:
        self.polls += 1
        if self.polls == 2:
            self.cells[0][1] = self._scheduled
        return list(self.cells[idx - 1])


def test_google_sheets_otp_provider_polls_notifies_and_clears_cell() -> None:
    sent_alerts: list[tuple[str, str]] = []
    provider = GoogleSheetsOtpProvider(
        "sheet-id",
        Path("/tmp/unused.json"),
        notifier=lambda subj, body: sent_alerts.append((subj, body)),
        timeout_seconds=30,
        poll_interval_seconds=1.0,
        sleep_fn=lambda _: None,
    )
    fake_ws = _FakeOtpSheet("048291")
    provider._worksheet = fake_ws

    code = provider.retrieve_otp(Provider.HAPOALIM, "050-***1234")
    assert code == "048291"
    assert len(sent_alerts) == 1
    assert "HAPOALIM OTP Required" in sent_alerts[0][0]
    assert fake_ws.cells[0][1] == ""
    assert "OTP consumed" in fake_ws.cells[1][1]


def test_node_scraper_duplex_otp_handshake(tmp_path: Path) -> None:
    fake_runner = tmp_path / "fake_run.mjs"
    fake_runner.write_text(
        """
        import readline from "node:readline";
        const rl = readline.createInterface({ input: process.stdin });
        const it = rl[Symbol.asyncIterator]();
        const init = JSON.parse((await it.next()).value);
        process.stdout.write(JSON.stringify({ event: "OTP_REQUIRED", hint: "sms" }) + "\\n");
        const reply = JSON.parse((await it.next()).value);
        const ok = init.enableOtp === true && reply.otp === "654321";
        process.stdout.write(JSON.stringify({
          success: ok,
          accounts: [{ accountNumber: "111", balance: 50, txns: [] }]
        }) + "\\n");
        rl.close();
        """,
        encoding="utf-8",
    )

    class _StubOtp:
        def retrieve_otp(self, provider: Provider, hint: str = "") -> str:
            assert provider is Provider.HAPOALIM
            assert hint == "sms"
            return "654321"

    scraper = NodeScraper(fake_runner, otp_provider=_StubOtp())
    result = scraper.scrape(
        Provider.HAPOALIM,
        {"userCode": "u", "password": "p"},
        date(2026, 12, 1),
    )
    assert result.ok
    assert len(result.accounts) == 1


def test_terminal_otp_provider_interactive_stdin_end_to_end(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    fake_runner = tmp_path / "fake_hapoalim.mjs"
    fake_runner.write_text(
        """
        import readline from "node:readline";
        const rl = readline.createInterface({ input: process.stdin });
        const it = rl[Symbol.asyncIterator]();
        await it.next();
        const req = { event: "OTP_REQUIRED", hint: "054-***9999" };
        process.stdout.write(JSON.stringify(req) + "\\n");
        const reply = JSON.parse((await it.next()).value);
        process.stdout.write(JSON.stringify({
          success: reply.otp === "739182",
          accounts: [{ accountNumber: "12-345-6789", balance: 420, txns: [] }]
        }) + "\\n");
        rl.close();
        """,
        encoding="utf-8",
    )

    monkeypatch.setattr("sys.stdin", io.StringIO("739182\n"))
    scraper = NodeScraper(fake_runner, otp_provider=TerminalOtpProvider())
    result = scraper.scrape(
        Provider.HAPOALIM,
        {"userCode": "u", "password": "p"},
        date(2026, 12, 1),
    )
    assert result.ok
    captured = capsys.readouterr()
    assert "[OTP] Enter SMS code for hapoalim (054-***9999):" in captured.err


def test_hapoalim_categorizer_tags_inflows_as_income_and_card_bills_separately() -> None:
    # Even if prior history mapped Isracard to Cash, checking-bank card payoffs take precedence.
    cat = SmartCategorizer(history=[('ישראכרט בע"מ', "Cash", "", 5)])
    txns = parse_raw_transactions(
        Provider.HAPOALIM,
        "12-345-67890",
        [
            {
                "date": "2026-12-19",
                "processedDate": "2026-12-19",
                "chargedAmount": 276.0,
                "description": "קצבת ילדים",
                "memo": "עבור: בדיקה.",
                "identifier": 1001,
            },
            {
                "date": "2026-12-10",
                "processedDate": "2026-12-10",
                "chargedAmount": -4500.0,
                "description": 'ישראכרט בע"מ',
                "identifier": 1002,
            },
            {
                "date": "2026-12-10",
                "processedDate": "2026-12-10",
                "chargedAmount": -3200.0,
                "description": "פרימיום אקספרס",
                "identifier": 1003,
            },
            {
                "date": "2026-12-10",
                "processedDate": "2026-12-10",
                "chargedAmount": -2800.0,
                "description": "מקס איט פיננסי",
                "identifier": 1004,
            },
        ],
    )
    enriched = [cat.categorize(t) for t in txns]
    assert enriched[0].category == "Income"
    assert enriched[0].memo == "עבור: בדיקה."
    assert [t.category for t in enriched[1:]] == [
        "Credit Card Payment",
        "Credit Card Payment",
        "Credit Card Payment",
    ]


def test_categorizer_ignores_hebrew_punctuation_and_maps_mccs() -> None:
    cat = SmartCategorizer(
        history=[
            ("STORE ALPHA*ORD111", "Groceries", "Alpha", 12),
            ("מאפיית אלפא בעמ", "Food", "Bakery", 5),
            ("חנות גל", "Groceries", "Market", 10),
        ]
    )
    txns = parse_raw_transactions(
        Provider.MAX,
        "1111",
        [
            {"date": "2026-11-09", "chargedAmount": -85.0, "description": "STORE ALPHA*ORD999"},
            {"date": "2026-11-10", "chargedAmount": -40.0, "description": 'מאפיית אלפא בע"מ'},
            {"date": "2026-11-11", "chargedAmount": -200.0, "description": "חנות ג'ל"},
            {
                "date": "2026-11-12",
                "chargedAmount": -90.0,
                "description": "חנות חדשה",
                "category": "מזון וצריכה",
            },
            {
                "date": "2026-11-13",
                "chargedAmount": -300.0,
                "description": "חנות מחשבים",
                "category": "חשמל ומחשבים",
            },
        ],
    )
    out = [cat.categorize(t) for t in txns]
    assert [(t.category, t.memo) for t in out] == [
        ("Groceries", ""),
        ("Food", ""),
        ("Groceries", ""),
        ("Groceries", ""),
        ("General", ""),
    ]


def test_categorizer_never_copies_old_memo_and_handles_standing_orders_and_bills() -> None:
    cat = SmartCategorizer(
        history=[
            ("HOTEL ON BOOKING.COM", "Travel", "Trip 2024", 10),
            ("הוראת-קבע", "Education", "לטובת: גן אלפא", 6),
            ("הוראת-קבע", "Utilities", "לטובת: ועד בית", 3),
        ]
    )
    txns = parse_raw_transactions(
        Provider.HAPOALIM,
        "12-345-67890",
        [
            {"date": "2026-12-25", "chargedAmount": -850.0, "description": "HOTEL ON BOOKING COM"},
            {
                "date": "2026-12-01",
                "chargedAmount": -3500.0,
                "description": "הוראת-קבע",
                "memo": "לטובת: גן אלפא",
            },
            {
                "date": "2026-12-01",
                "chargedAmount": -400.0,
                "description": "הוראת-קבע",
                "memo": "לטובת: ועד בית",
            },
            {
                "date": "2026-12-01",
                "chargedAmount": -200.0,
                "description": "הוראת-קבע",
                "memo": "לטובת: ספק לא מוכר",
            },
            {"date": "2026-12-01", "chargedAmount": -6400.0, "description": "פועלים-משכנתא"},
            {"date": "2026-12-25", "chargedAmount": -120.0, "description": 'סלקום ישראל בע"מ'},
            {
                "date": "2026-12-15",
                "chargedAmount": -980.0,
                "description": "ט.ק. צהרונים וקייטנות",
                "category": "עיריות",
            },
        ],
    )
    out = [cat.categorize(t) for t in txns]
    assert [(t.category, t.memo) for t in out] == [
        ("Travel", ""),  # Inherits Travel, never copies "Trip 2024" memo
        ("Education", "לטובת: גן אלפא"),
        ("Utilities", "לטובת: ועד בית"),
        ("General", "לטובת: ספק לא מוכר"),
        ("Mortgage", ""),
        ("Utilities", ""),
        ("Education", ""),
    ]


def test_pipeline_skips_live_rows_at_or_before_imported_watermark(tmp_path: Path) -> None:
    sink = SQLiteSink(tmp_path / "gizbar.db")
    fp = make_fingerprint(
        provider=Provider.AMEX,
        account_number="3333",
        txn_date="2026-11-06",
        charged_amount=-50.0,
        description="OLD",
        identifier="",
        installments=None,
    )
    imported_txn = Transaction(
        provider=Provider.AMEX,
        account_number="3333",
        date="2026-11-06",
        processed_date="2026-11-06",
        charged_amount=-50.0,
        original_amount=-50.0,
        original_currency="ILS",
        description="OLD",
        memo="Food",
        category="Food",
        status=TransactionStatus.COMPLETED,
        identifier="",
        installments=None,
        fingerprint=fp,
        source="import",
    )
    sink.write(
        ScrapeResult(
            Provider.AMEX,
            date(2026, 11, 6),
            (AccountSnapshot(Provider.AMEX, "3333", None, (imported_txn,)),),
        )
    )
    cutoffs = sink.imported_cutoffs()
    assert cutoffs == {("amex", "3333"): "2026-11-06"}

    class _OverlapScraper:
        def scrape(
            self,
            provider: Provider,
            creds: dict[str, str],  # noqa: ARG002
            start_date: date,
        ) -> ScrapeResult:
            txns = parse_raw_transactions(
                provider,
                "3333",
                [
                    {
                        "date": "2026-11-06",
                        "chargedAmount": -50.0,
                        "description": "OLD",
                        "identifier": 901,
                    },
                    {
                        "date": "2026-11-07",
                        "chargedAmount": -80.0,
                        "description": "NEW",
                        "identifier": 902,
                    },
                ],
            )
            snap = AccountSnapshot(provider, "3333", None, txns)
            return ScrapeResult(provider, start_date, (snap,))

    class _Cred:
        def configured_providers(self) -> list[Provider]:
            return [Provider.AMEX]

        def get(self, provider: Provider) -> dict[str, str]:  # noqa: ARG002
            return {}

    pipeline = SyncPipeline(_OverlapScraper(), [sink], _Cred(), min_date_cutoffs=cutoffs)
    pipeline.run(today=date(2026, 12, 29))

    rows = sink.query("SELECT date, description, source FROM transactions ORDER BY date")
    assert rows == [
        {"date": "2026-11-06", "description": "OLD", "source": "import"},
        {"date": "2026-11-07", "description": "NEW", "source": "scraper"},
    ]


def test_pipeline_skips_configured_card_settlements_and_ignore_patterns(tmp_path: Path) -> None:
    sink = SQLiteSink(tmp_path / "gizbar.db")

    class _BankScraper:
        def scrape(
            self,
            provider: Provider,
            creds: dict[str, str],  # noqa: ARG002
            start_date: date,
        ) -> ScrapeResult:
            txns = parse_raw_transactions(
                provider,
                "12-345-67890",
                [
                    {
                        "date": "2026-12-10",
                        "chargedAmount": -8200.0,
                        "description": "מקס איט פיננסי",
                    },
                    {
                        "date": "2026-12-10",
                        "chargedAmount": -6300.0,
                        "description": "פרימיום אקספרס",
                    },
                    {"date": "2026-12-10", "chargedAmount": -7100.0, "description": 'ישראכרט בע"מ'},
                    {"date": "2026-12-10", "chargedAmount": -900.0, "description": "ויזה כאל"},
                    {"date": "2026-12-11", "chargedAmount": -1500.0, "description": "העברה פנימית"},
                    {"date": "2026-12-12", "chargedAmount": 5000.0, "description": "משכורת"},
                ],
            )
            snap = AccountSnapshot(provider, "12-345-67890", None, txns)
            return ScrapeResult(provider, start_date, (snap,))

    class _Creds:
        def configured_providers(self) -> list[Provider]:
            # Max, Isracard, Amex are configured — Visa Cal is NOT.
            return [Provider.HAPOALIM, Provider.MAX, Provider.ISRACARD, Provider.AMEX]

        def get(self, provider: Provider) -> dict[str, str]:  # noqa: ARG002
            return {}

    pipeline = SyncPipeline(
        _BankScraper(),
        [sink],
        _Creds(),
        skip_card_settlements=True,
        ignore_patterns=("העברה פנימית",),
    )
    pipeline.run(providers=[Provider.HAPOALIM], today=date(2026, 12, 29))

    rows = sink.query("SELECT description FROM transactions ORDER BY date, description")
    # Configured card payoffs & custom ignore dropped; unconfigured Visa Cal & salary kept.
    assert [r["description"] for r in rows] == ["ויזה כאל", "משכורת"]
