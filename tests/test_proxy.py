import importlib.util
from pathlib import Path

_PROXY_PATH = Path(__file__).resolve().parents[1] / "proxy" / "proxy.py"
_SPEC = importlib.util.spec_from_file_location("gizbar_egress_proxy", _PROXY_PATH)
assert _SPEC and _SPEC.loader
_PROXY = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_PROXY)


def test_allowlist_rules_enforce_strict_https_and_domain_boundaries() -> None:
    rules = (".bankhapoalim.co.il", ".max.co.il", "sheets.googleapis.com", "ntfy.sh")

    assert _PROXY.is_host_allowed("bankhapoalim.co.il", 443, rules)
    assert _PROXY.is_host_allowed("login.bankhapoalim.co.il", 443, rules)
    assert _PROXY.is_host_allowed("mpg.max.co.il", 443, rules)
    assert _PROXY.is_host_allowed("sheets.googleapis.com", 443, rules)
    assert _PROXY.is_host_allowed("ntfy.sh", 443, rules)

    # Suffix spoofing, wrong port, raw IP, and unlisted domains must be blocked.
    assert not _PROXY.is_host_allowed("ntfy.sh", 465, rules)
    assert not _PROXY.is_host_allowed("evilmax.co.il", 443, rules)
    assert not _PROXY.is_host_allowed("sub.sheets.googleapis.com", 443, rules)
    assert not _PROXY.is_host_allowed("mpg.max.co.il", 80, rules)
    assert not _PROXY.is_host_allowed("1.2.3.4", 443, rules)
    assert not _PROXY.is_host_allowed("attacker.example.com", 443, rules)


def test_shipped_allowlist_file_loads_cleanly() -> None:
    allowlist = Path(__file__).resolve().parents[1] / "proxy" / "allowlist.txt"
    rules = _PROXY.load_allowlist(allowlist)
    assert ".bankhapoalim.co.il" in rules
    assert ".max.co.il" in rules
    assert ".isracard.co.il" in rules
    assert ".americanexpress.co.il" in rules


def test_host_rate_limiter_enforces_burst_and_pacing() -> None:
    limiter = _PROXY.HostRateLimiter(rate_per_sec=2.0, burst=2.0)
    assert limiter.compute_delay("web.isracard.co.il", now=100.0) == 0.0
    assert limiter.compute_delay("web.isracard.co.il", now=100.0) == 0.0
    # Third immediate connection must wait 0.5s (1 / 2.0 req/s).
    assert limiter.compute_delay("web.isracard.co.il", now=100.0) == 0.5
    # Independent host keeps its own bucket.
    assert limiter.compute_delay("mpg.max.co.il", now=100.0) == 0.0
