# gizbar

Automated Israeli personal finance sync pipeline (Bank Hapoalim, Max, Isracard, Amex) written in Python, backed by SQLite + optional Google Sheets mirror, isolated behind a strict HTTPS egress allowlist.

## Architecture

```
[gizbar container (internal Docker network, no direct internet)]
   Python CLI -> SyncPipeline -> NodeScraper (stdin/stdout) -> israeli-bank-scrapers
                      |
                      +-> SQLiteSink (/data/gizbar.db, WAL, host bind-mount)
                      +-> GoogleSheetsSink (optional off-site mirror)
                      |
                      v HTTPS_PROXY
[egress-proxy container] -> ONLY allows port 443 to domains in proxy/allowlist.txt
```

- **Security:** Credentials are passed to Node over memory-only `stdin` (never CLI args/temp files), support Docker secret `*_FILE` paths, and `gizbar` has zero direct internet access outside `proxy/allowlist.txt`.
- **Persistence:** SQLite lives on the host (`./data/gizbar.db`, `0600`), never inside the Docker image. Use `gizbar backup` + off-site sync (Google Drive/`rclone`/S3) or the Google Sheets mirror for disaster recovery.
- **Deduplication:** Deterministic `fingerprint` primary key; pending charges in the scraped window are replaced atomically on each sync so settled transactions never duplicate.

## Local Development (No Real Credentials)

```bash
uv sync --group dev
uv run pytest
uv run gizbar sync --mock
uv run gizbar query "SELECT provider, date, charged_amount, description FROM transactions ORDER BY date DESC"
```

## Production Deployment (Personal Runner Only)

1. Copy `.env.example` → `.env` (set `chmod 600 .env`) and fill credentials for your accounts.
2. Lock Node dependencies once on your personal runner:
   ```bash
   cd scraper && PUPPETEER_SKIP_DOWNLOAD=true npm install --package-lock-only --ignore-scripts
   ```
3. Run a sync:
   ```bash
   docker compose up -d egress-proxy
   docker compose run --rm gizbar sync
   ```
   Check `docker compose logs egress-proxy` if a bank introduces a new auth/CDN host (`DENY` lines show the exact host).
4. **Daily schedule:**
   - **Linux / Raspberry Pi / VM:** copy `deploy/gizbar.service` & `deploy/gizbar.timer` to `/etc/systemd/system/`, adjust `WorkingDirectory`, then `systemctl enable --now gizbar.timer`.
   - **Personal macOS:** edit paths in `deploy/com.gizbar.sync.plist`, copy to `~/Library/LaunchAgents/`, then `launchctl load ~/Library/LaunchAgents/com.gizbar.sync.plist`.

## Agent Querying & Backups

```bash
# Strictly read-only SQLite access (safe for LLM agents)
docker compose run --rm gizbar query "SELECT category, ROUND(SUM(charged_amount), 2) AS total FROM transactions WHERE charged_amount < 0 GROUP BY category ORDER BY total"

# WAL-safe online snapshot
docker compose run --rm gizbar backup /data/backup-latest.db
```
