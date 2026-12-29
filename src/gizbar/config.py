from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from gizbar.domain import Provider

PROVIDER_CREDENTIAL_FIELDS: dict[Provider, tuple[tuple[str, str], ...]] = {
    Provider.HAPOALIM: (
        ("userCode", "GIZBAR_HAPOALIM_USER_CODE"),
        ("password", "GIZBAR_HAPOALIM_PASSWORD"),
    ),
    Provider.MAX: (
        ("username", "GIZBAR_MAX_USERNAME"),
        ("password", "GIZBAR_MAX_PASSWORD"),
    ),
    Provider.ISRACARD: (
        ("id", "GIZBAR_ISRACARD_ID"),
        ("card6Digits", "GIZBAR_ISRACARD_CARD6"),
        ("password", "GIZBAR_ISRACARD_PASSWORD"),
    ),
    Provider.AMEX: (
        ("id", "GIZBAR_AMEX_ID"),
        ("card6Digits", "GIZBAR_AMEX_CARD6"),
        ("password", "GIZBAR_AMEX_PASSWORD"),
    ),
}


def _read_secret(env_var: str) -> str | None:
    """Read secret from <VAR>_FILE (Docker secret) first, then <VAR>."""
    file_path = os.environ.get(f"{env_var}_FILE")
    if file_path:
        path = Path(file_path)
        if path.is_file():
            val = path.read_text(encoding="utf-8").strip()
            if val:
                return val
    val = os.environ.get(env_var, "").strip()
    return val or None


@dataclass(frozen=True, slots=True)
class Settings:
    db_path: Path = Path("data/gizbar.db")
    lookback_days: int = 45
    combine_installments: bool = False
    additional_info: bool = False
    provider_delay_seconds: float = 15.0
    request_delay_ms: int = 1200
    show_browser: bool = False
    scraper_script: Path = Path("scraper/run.mjs")
    browser_profile_dir: Path | None = None
    sheet_id: str | None = None
    google_credentials_path: Path | None = None
    notify_url: str | None = None
    otp_timeout_seconds: int = 180

    @classmethod
    def from_env(cls) -> Settings:
        profile = os.environ.get("GIZBAR_BROWSER_PROFILE_DIR")
        creds = os.environ.get("GIZBAR_GOOGLE_CREDENTIALS_PATH")
        return cls(
            db_path=Path(os.environ.get("GIZBAR_DB_PATH", "data/gizbar.db")),
            lookback_days=int(os.environ.get("GIZBAR_LOOKBACK_DAYS", "45")),
            combine_installments=os.environ.get("GIZBAR_COMBINE_INSTALLMENTS", "false").lower()
            == "true",
            additional_info=os.environ.get("GIZBAR_ADDITIONAL_INFO", "false").lower() == "true",
            provider_delay_seconds=float(os.environ.get("GIZBAR_PROVIDER_DELAY_SECONDS", "15")),
            request_delay_ms=int(os.environ.get("GIZBAR_REQUEST_DELAY_MS", "1200")),
            show_browser=os.environ.get("GIZBAR_SHOW_BROWSER", "false").lower() == "true",
            scraper_script=Path(os.environ.get("GIZBAR_SCRAPER_SCRIPT", "scraper/run.mjs")),
            browser_profile_dir=Path(profile) if profile else None,
            sheet_id=os.environ.get("GIZBAR_SHEET_ID") or None,
            google_credentials_path=Path(creds) if creds else None,
            notify_url=_read_secret("GIZBAR_NOTIFY_URL"),
            otp_timeout_seconds=int(os.environ.get("GIZBAR_OTP_TIMEOUT_SECONDS", "180")),
        )


class EnvCredentialProvider:
    """Loads provider credentials from Docker secret files or environment variables."""

    def configured_providers(self) -> list[Provider]:
        ready: list[Provider] = []
        for provider, fields in PROVIDER_CREDENTIAL_FIELDS.items():
            if all(_read_secret(env_var) for _, env_var in fields):
                ready.append(provider)
        return ready

    def get(self, provider: Provider) -> dict[str, str]:
        creds: dict[str, str] = {}
        missing: list[str] = []
        for scraper_field, env_var in PROVIDER_CREDENTIAL_FIELDS[provider]:
            val = _read_secret(env_var)
            if val is None:
                missing.append(env_var)
            else:
                creds[scraper_field] = val
        if missing:
            raise ValueError(f"Missing credentials for {provider.value}: {', '.join(missing)}")
        return creds
