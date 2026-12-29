from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from gizbar.domain import Provider

PROVIDER_CREDENTIAL_FIELDS: dict[Provider, tuple[tuple[str, str], ...]] = {
    # Banks
    Provider.HAPOALIM: (
        ("userCode", "GIZBAR_HAPOALIM_USER_CODE"),
        ("password", "GIZBAR_HAPOALIM_PASSWORD"),
    ),
    Provider.LEUMI: (
        ("username", "GIZBAR_LEUMI_USERNAME"),
        ("password", "GIZBAR_LEUMI_PASSWORD"),
    ),
    Provider.DISCOUNT: (
        ("id", "GIZBAR_DISCOUNT_ID"),
        ("password", "GIZBAR_DISCOUNT_PASSWORD"),
        ("num", "GIZBAR_DISCOUNT_NUM"),
    ),
    Provider.MERCANTILE: (
        ("id", "GIZBAR_MERCANTILE_ID"),
        ("password", "GIZBAR_MERCANTILE_PASSWORD"),
        ("num", "GIZBAR_MERCANTILE_NUM"),
    ),
    Provider.MIZRAHI: (
        ("username", "GIZBAR_MIZRAHI_USERNAME"),
        ("password", "GIZBAR_MIZRAHI_PASSWORD"),
    ),
    Provider.BEINLEUMI: (
        ("username", "GIZBAR_BEINLEUMI_USERNAME"),
        ("password", "GIZBAR_BEINLEUMI_PASSWORD"),
    ),
    Provider.OTSAR_HAHAYAL: (
        ("username", "GIZBAR_OTSAR_HAHAYAL_USERNAME"),
        ("password", "GIZBAR_OTSAR_HAHAYAL_PASSWORD"),
    ),
    Provider.MASSAD: (
        ("username", "GIZBAR_MASSAD_USERNAME"),
        ("password", "GIZBAR_MASSAD_PASSWORD"),
    ),
    Provider.PAGI: (
        ("username", "GIZBAR_PAGI_USERNAME"),
        ("password", "GIZBAR_PAGI_PASSWORD"),
    ),
    Provider.YAHAV: (
        ("username", "GIZBAR_YAHAV_USERNAME"),
        ("nationalID", "GIZBAR_YAHAV_NATIONAL_ID"),
        ("password", "GIZBAR_YAHAV_PASSWORD"),
    ),
    Provider.UNION: (
        ("username", "GIZBAR_UNION_USERNAME"),
        ("password", "GIZBAR_UNION_PASSWORD"),
    ),
    Provider.ONE_ZERO: (
        ("email", "GIZBAR_ONE_ZERO_EMAIL"),
        ("password", "GIZBAR_ONE_ZERO_PASSWORD"),
    ),
    # Credit cards & clubs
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
    Provider.VISA_CAL: (
        ("username", "GIZBAR_VISA_CAL_USERNAME"),
        ("password", "GIZBAR_VISA_CAL_PASSWORD"),
    ),
    Provider.BEHATSDAA: (
        ("id", "GIZBAR_BEHATSDAA_ID"),
        ("password", "GIZBAR_BEHATSDAA_PASSWORD"),
    ),
    Provider.BEYAHAD_BISHVILHA: (
        ("id", "GIZBAR_BEYAHAD_BISHVILHA_ID"),
        ("password", "GIZBAR_BEYAHAD_BISHVILHA_PASSWORD"),
    ),
}

PROVIDER_OPTIONAL_CREDENTIAL_FIELDS: dict[Provider, tuple[tuple[str, str], ...]] = {
    Provider.ONE_ZERO: (
        ("phoneNumber", "GIZBAR_ONE_ZERO_PHONE_NUMBER"),
        ("otpLongTermToken", "GIZBAR_ONE_ZERO_OTP_LONG_TERM_TOKEN"),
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
    skip_card_settlements: bool = True
    ignore_patterns: tuple[str, ...] = ()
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
            skip_card_settlements=os.environ.get("GIZBAR_SKIP_CARD_SETTLEMENTS", "true").lower()
            == "true",
            ignore_patterns=tuple(
                p.strip().lower()
                for p in os.environ.get("GIZBAR_IGNORE_PATTERNS", "").split(",")
                if p.strip()
            ),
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
        for scraper_field, env_var in PROVIDER_OPTIONAL_CREDENTIAL_FIELDS.get(provider, ()):
            val = _read_secret(env_var)
            if val is not None:
                creds[scraper_field] = val
        return creds
