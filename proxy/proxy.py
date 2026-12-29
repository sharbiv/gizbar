"""Minimal, auditable HTTPS CONNECT proxy enforcing a strict domain allowlist."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import sys
import time
from pathlib import Path

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [egress-proxy] %(levelname)s %(message)s",
)
log = logging.getLogger("egress-proxy")


def load_allowlist(path: Path) -> tuple[str, ...]:
    rules: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip().lower()
        if line:
            rules.append(line)
    return tuple(rules)


def is_host_allowed(host: str, port: int, rules: tuple[str, ...]) -> bool:
    if port != 443:
        return False
    clean = host.strip().lower().rstrip(".")
    if not clean:
        return False
    # Block raw IP literals to prevent DNS/allowlist bypass.
    try:
        ipaddress.ip_address(clean)
        return False
    except ValueError:
        pass

    for rule in rules:
        if rule.startswith("."):
            apex = rule[1:]
            if clean == apex or clean.endswith(rule):
                return True
        elif clean == rule:
            return True
    return False


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        if not writer.is_closing():
            writer.close()


class HostRateLimiter:
    """Per-host token bucket smoothing outbound CONNECT bursts."""

    def __init__(self, rate_per_sec: float, burst: float) -> None:
        self._rate = rate_per_sec
        self._burst = burst
        self._state: dict[str, tuple[float, float]] = {}

    def compute_delay(self, host: str, now: float | None = None) -> float:
        if self._rate <= 0:
            return 0.0
        ts = time.monotonic() if now is None else now
        tokens, last = self._state.get(host, (self._burst, ts))
        tokens = min(self._burst, tokens + max(0.0, ts - last) * self._rate)
        if tokens >= 1.0:
            self._state[host] = (tokens - 1.0, ts)
            return 0.0
        wait = (1.0 - tokens) / self._rate
        self._state[host] = (0.0, ts + wait)
        return wait

    async def acquire(self, host: str) -> None:
        wait = self.compute_delay(host)
        if wait > 0:
            log.info("THROTTLE %s (%.2fs)", host, wait)
            await asyncio.sleep(wait)


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    rules: tuple[str, ...],
    limiter: HostRateLimiter | None = None,
) -> None:
    remote_writer: asyncio.StreamWriter | None = None
    try:
        request_line = await asyncio.wait_for(reader.readline(), timeout=10)
        if not request_line:
            return
        parts = request_line.decode("ascii", errors="replace").strip().split()
        if len(parts) < 2:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            return

        method, target = parts[0].upper(), parts[1]
        # Drain remaining request headers.
        while True:
            header = await asyncio.wait_for(reader.readline(), timeout=10)
            if header in (b"\r\n", b"\n", b""):
                break

        if method != "CONNECT" or ":" not in target:
            log.warning("DENY %s %s (only HTTPS CONNECT allowed)", method, target)
            writer.write(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            await writer.drain()
            return

        host, port_str = target.rsplit(":", 1)
        try:
            port = int(port_str)
        except ValueError:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            return

        if not is_host_allowed(host, port, rules):
            log.warning("DENY %s:%d", host, port)
            writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            await writer.drain()
            return

        if limiter is not None:
            await limiter.acquire(host.lower())

        log.info("ALLOW %s:%d", host, port)
        remote_reader, remote_writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=15,
        )
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()

        await asyncio.gather(
            _pipe(reader, remote_writer),
            _pipe(remote_reader, writer),
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("Proxy session closed: %s", exc)
    finally:
        if remote_writer is not None and not remote_writer.is_closing():
            remote_writer.close()
        if not writer.is_closing():
            writer.close()


async def serve() -> None:
    allowlist_path = Path(os.environ.get("ALLOWLIST_PATH", "/etc/egress-proxy/allowlist.txt"))
    host = os.environ.get("PROXY_HOST", "0.0.0.0")
    port = int(os.environ.get("PROXY_PORT", "3128"))
    rate = float(os.environ.get("PROXY_RATE_LIMIT_PER_SEC", "5"))
    burst = float(os.environ.get("PROXY_RATE_BURST", "15"))
    limiter = HostRateLimiter(rate_per_sec=rate, burst=burst)
    rules = load_allowlist(allowlist_path)
    log.info(
        "Listening on %s:%d with %d allowlist rules (rate=%.1f/s burst=%.0f)",
        host,
        port,
        len(rules),
        rate,
        burst,
    )

    server = await asyncio.start_server(
        lambda r, w: handle_client(r, w, rules, limiter),
        host,
        port,
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
