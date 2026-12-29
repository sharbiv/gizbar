import json
import subprocess
from datetime import date
from pathlib import Path
from unittest.mock import patch

from gizbar.config import EnvCredentialProvider
from gizbar.domain import Provider, ScrapeResult
from gizbar.pipeline import SyncPipeline
from gizbar.scrapers.mock_scraper import MOCK_PROVIDERS, MockScraper
from gizbar.scrapers.node_scraper import NodeScraper
from gizbar.sinks.sqlite_sink import SQLiteSink


class _StaticCreds:
    def configured_providers(self) -> list[Provider]:
        return list(MOCK_PROVIDERS)

    def get(self, provider: Provider) -> dict[str, str]:  # noqa: ARG002
        return {"userCode": "u", "password": "p"}


class _RecordingSink:
    def __init__(self) -> None:
        self.results: list[ScrapeResult] = []

    def write(self, result: ScrapeResult) -> int:
        self.results.append(result)
        return sum(len(a.transactions) for a in result.accounts) if result.ok else 0


def test_pipeline_end_to_end_with_mock_scraper(tmp_path: Path) -> None:
    sqlite_sink = SQLiteSink(tmp_path / "gizbar.db")
    mirror_sink = _RecordingSink()
    pipeline = SyncPipeline(MockScraper(), [sqlite_sink, mirror_sink], _StaticCreds())

    summaries = pipeline.run(today=date(2026, 12, 27))
    assert len(summaries) == 4
    assert all(s.ok for s in summaries)
    assert len(mirror_sink.results) == 4

    rows = sqlite_sink.query("SELECT provider, COUNT(*) AS n FROM transactions GROUP BY provider")
    counts = {r["provider"]: r["n"] for r in rows}
    assert counts == {"hapoalim": 2, "max": 2, "isracard": 1, "amex": 1}


def test_node_scraper_pipes_credentials_via_stdin(tmp_path: Path) -> None:
    scraper = NodeScraper(tmp_path / "run.mjs")
    fake_stdout = json.dumps(
        {
            "success": True,
            "accounts": [
                {
                    "accountNumber": "123",
                    "balance": 100.0,
                    "txns": [
                        {
                            "date": "2026-12-10",
                            "chargedAmount": -25.0,
                            "description": "Test",
                            "status": "completed",
                        }
                    ],
                }
            ],
        }
    )

    with patch("gizbar.scrapers.node_scraper.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["node"], returncode=0, stdout=fake_stdout, stderr=""
        )
        res = scraper.scrape(
            Provider.HAPOALIM,
            {"userCode": "secret-user", "password": "secret-password"},
            date(2026, 12, 1),
        )

    assert res.ok
    assert len(res.accounts) == 1
    # Verify secrets were NEVER placed in CLI args, only in stdin payload.
    call_args = mock_run.call_args
    assert "secret-password" not in " ".join(call_args.args[0])
    sent = json.loads(call_args.kwargs["input"])
    assert sent["credentials"]["password"] == "secret-password"


def test_env_credential_provider_reads_docker_secret_files(tmp_path: Path, monkeypatch) -> None:
    user_file = tmp_path / "max_user"
    pass_file = tmp_path / "max_pass"
    user_file.write_text("alice\n", encoding="utf-8")
    pass_file.write_text("s3cr3t\n", encoding="utf-8")

    monkeypatch.setenv("GIZBAR_MAX_USERNAME_FILE", str(user_file))
    monkeypatch.setenv("GIZBAR_MAX_PASSWORD_FILE", str(pass_file))

    provider = EnvCredentialProvider()
    assert Provider.MAX in provider.configured_providers()
    assert provider.get(Provider.MAX) == {"username": "alice", "password": "s3cr3t"}


def test_provider_parse_and_optional_credentials(monkeypatch) -> None:
    assert Provider.parse("visacal") is Provider.VISA_CAL
    assert Provider.parse("visa_cal") is Provider.VISA_CAL
    assert Provider.parse("otsarHahayal") is Provider.OTSAR_HAHAYAL
    assert Provider.parse("one_zero") is Provider.ONE_ZERO

    monkeypatch.setenv("GIZBAR_ONE_ZERO_EMAIL", "user@example.com")
    monkeypatch.setenv("GIZBAR_ONE_ZERO_PASSWORD", "pw")
    monkeypatch.setenv("GIZBAR_ONE_ZERO_OTP_LONG_TERM_TOKEN", "tok-123")
    creds = EnvCredentialProvider().get(Provider.ONE_ZERO)
    assert creds == {"email": "user@example.com", "password": "pw", "otpLongTermToken": "tok-123"}


def test_pipeline_applies_provider_cooldown_and_additional_info_timeout(tmp_path: Path) -> None:
    sleeps: list[float] = []
    sqlite_sink = SQLiteSink(tmp_path / "gizbar.db")
    pipeline = SyncPipeline(
        MockScraper(),
        [sqlite_sink],
        _StaticCreds(),
        provider_delay_seconds=7.5,
        sleep_fn=sleeps.append,
    )
    pipeline.run(
        providers=[Provider.ISRACARD, Provider.AMEX, Provider.MAX],
        today=date(2026, 12, 27),
    )
    assert sleeps == [7.5, 7.5]

    scraper = NodeScraper(tmp_path / "run.mjs", additional_info=True, request_delay_ms=1200)
    assert scraper._timeout == 600
    with patch("gizbar.scrapers.node_scraper.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["node"],
            returncode=0,
            stdout=json.dumps({"success": True, "accounts": []}),
            stderr="",
        )
        scraper.scrape(Provider.ISRACARD, {"id": "1"}, date(2026, 12, 1))
    sent = json.loads(mock_run.call_args.kwargs["input"])
    assert sent["additionalTransactionInformation"] is True
    assert sent["requestDelayMs"] == 1200


def test_node_scraper_clears_stale_chromium_singleton_locks(tmp_path: Path) -> None:
    profile_root = tmp_path / "profiles"
    hapoalim_dir = profile_root / "hapoalim"
    hapoalim_dir.mkdir(parents=True)
    dangling_lock = hapoalim_dir / "SingletonLock"
    dangling_lock.symlink_to("deadcontainer-17")
    assert dangling_lock.is_symlink()

    scraper = NodeScraper(tmp_path / "run.mjs", browser_profile_dir=profile_root)
    with patch("gizbar.scrapers.node_scraper.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=["node"],
            returncode=0,
            stdout=json.dumps({"success": True, "accounts": []}),
            stderr="",
        )
        scraper.scrape(Provider.HAPOALIM, {"userCode": "u"}, date(2026, 12, 1))

    assert not dangling_lock.is_symlink()
