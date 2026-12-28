import json
import subprocess
from datetime import date
from pathlib import Path
from unittest.mock import patch

from gizbar.config import EnvCredentialProvider
from gizbar.domain import Provider, ScrapeResult
from gizbar.pipeline import SyncPipeline
from gizbar.scrapers.mock_scraper import MockScraper
from gizbar.scrapers.node_scraper import NodeScraper
from gizbar.sinks.sqlite_sink import SQLiteSink


class _StaticCreds:
    def configured_providers(self) -> list[Provider]:
        return list(Provider)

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
