# gizbar

Automated Israeli personal finance sync for **Bank Hapoalim, Max, Isracard, and Amex**. Pulls transactions into a local SQLite database (`./data/gizbar.db`) and an optional Google Sheet, running in a Docker container whose outbound traffic is restricted to `proxy/allowlist.txt`.

## 1. Setup

**Requirements:** Docker with Docker Compose.

```bash
mkdir -p data browser-profile secrets && chmod 700 data browser-profile secrets
cp .env.example .env && chmod 600 .env
```

Edit `.env` and fill in credentials for the providers you want to sync (leave unused ones blank).

### Optional: Google Sheets mirror
1. Save your Google service account JSON key to `secrets/google-sa.json`.
2. Share your target Google Sheet (as **Editor**) with the service account email.
3. Set `GIZBAR_SHEET_ID` in `.env`.
4. Build with Sheets support enabled:
   ```bash
   GIZBAR_INSTALL_SHEETS=true docker compose build gizbar
   ```

*(If you don't need Google Sheets, just run `docker compose build gizbar`. If you're behind a custom/corporate TLS proxy, place its root `.crt` in `certs/` before building.)*

Start the egress proxy (stays running in the background):
```bash
docker compose up -d egress-proxy
```

## 2. Running a Sync

**First-time Bank Hapoalim run** (interactive SMS OTP to trust the browser profile):
```bash
docker compose run --rm -it gizbar sync --providers hapoalim --interactive-otp
```

**Regular sync:**
```bash
# Sync all configured providers
docker compose run --rm gizbar sync

# Sync specific providers or override lookback days
docker compose run --rm gizbar sync --providers max,isracard --days 30
```

**Unattended SMS OTP (optional):** When Google Sheets is enabled and an unattended run hits an SMS prompt, Gizbar waits for you to paste the code into cell `OTP!B1` of your sheet. Set `GIZBAR_NOTIFY_URL` (e.g. an [ntfy.sh](https://ntfy.sh) topic URL) to get a push alert on your phone when a code is needed.

## 3. Useful Commands

```bash
# Query your database (read-only, safe for AI agents)
docker compose run --rm gizbar query "SELECT category, ROUND(SUM(charged_amount), 2) AS total FROM transactions WHERE charged_amount < 0 GROUP BY category ORDER BY total"

# Rebuild Google Sheets cleanly from SQLite (after editing categories/rows in SQLite)
docker compose run --rm gizbar sync-sheets

# Create a safe online SQLite backup
docker compose run --rm gizbar backup /data/backup-latest.db

# Inspect outbound proxy logs (useful if a bank changes domains)
docker compose logs --tail=50 egress-proxy
```

## 4. Daily Automation

- **macOS (`launchd`):** Update the paths in `deploy/com.gizbar.sync.plist`, copy it to `~/Library/LaunchAgents/`, and run `launchctl load ~/Library/LaunchAgents/com.gizbar.sync.plist`.
- **Linux / Raspberry Pi (`systemd`):** Copy `deploy/gizbar.service` and `deploy/gizbar.timer` to `/etc/systemd/system/`, update `WorkingDirectory`, and run `sudo systemctl enable --now gizbar.timer`.

## 5. Local Dev & Tests (No Real Credentials)

```bash
uv sync --group dev
uv run pytest
uv run gizbar sync --mock
```
