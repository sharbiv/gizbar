"""Minimal, auditable HTTPS CONNECT proxy enforcing a strict domain allowlist."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import sys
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


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    rules: tuple[str, ...],
) -> None:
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
        if not writer.is_closing():
            writer.close()


async def serve() -> None:
    allowlist_path = Path(os.environ.get("ALLOWLIST_PATH", "/etc/egress-proxy/allowlist.txt"))
    host = os.environ.get("PROXY_HOST", "0.0.0.0")
    port = int(os.environ.get("PROXY_PORT", "3128"))
    rules = load_allowlist(allowlist_path)
    log.info("Listening on %s:%d with %d allowlist rules", host, port, len(rules))

    server = await asyncio.start_server(lambda r, w: handle_client(r, w, rules), host, port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
