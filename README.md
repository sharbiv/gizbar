<p align="center">
  <img src="assets/banner.svg" alt="gizbar — Automated Israeli personal finance sync" width="100%" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12%2B-0D1B28?style=flat-square&logo=python&logoColor=E1BD63" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/Docker-Egress%20Isolated-0D1B28?style=flat-square&logo=docker&logoColor=E1BD63" alt="Docker Egress Isolated" />
  <img src="https://img.shields.io/badge/Storage-SQLite%20%2B%20Sheets-0D1B28?style=flat-square&logo=sqlite&logoColor=E1BD63" alt="SQLite and Google Sheets" />
  <img src="https://img.shields.io/badge/Lint-Ruff-0D1B28?style=flat-square&logo=ruff&logoColor=E1BD63" alt="Ruff" />
</p>

---

Automated Israeli personal finance sync backed by `israeli-bank-scrapers`. Pulls transactions into a local SQLite database (`./data/gizbar.db`) and an optional Google Sheet, running in a Docker container whose outbound traffic is restricted to `proxy/allowlist.txt`.

**Supported institutions** (`--providers` IDs):
- **Banks:** `hapoalim`, `leumi`, `discount`, `mercantile`, `mizrahi`, `beinleumi`, `otsarHahayal`, `massad`, `pagi`, `yahav`, `union`, `oneZero`
- **Credit cards & clubs:** `max`, `isracard`, `amex`, `visaCal`, `behatsdaa`, `beyahadBishvilha`

## 1. Setup

**Requirements:** Docker with Docker Compose.

```bash
mkdir -p data browser-profile secrets && chmod 700 data browser-profile secrets
cp .env.example .env && chmod 600 .env
```

Edit `.env` and fill in credentials for the institutions you use (leave unused ones blank).

### Optional: Google Sheets mirror
1. Save your Google service account JSON key to `secrets/google-sa.json`.
2. Share your target Google Sheet (as **Editor**) with the service account email.
3. Set `GIZBAR_SHEET_ID` in `.env`.
4. Build with Sheets support enabled:
   ```bash
   GIZBAR_INSTALL_SHEETS=true docker compose build gizbar
   ```

> [!TIP]
> Skip `GIZBAR_INSTALL_SHEETS=true` if you only want local SQLite (`docker compose build gizbar`). Behind a custom/corporate TLS proxy? Drop its root `.crt` in `certs/` before building.

Start the egress proxy (stays running in the background):
```bash
docker compose up -d egress-proxy
```

## 2. Running a Sync

**First-time SMS OTP login** (e.g. Bank Hapoalim, to trust the browser profile):
```bash
docker compose run --rm -it gizbar sync --providers hapoalim --interactive-otp
```

**Regular sync:**
```bash
# Sync all configured providers
docker compose run --rm gizbar sync

# Sync specific providers or override lookback days
docker compose run --rm gizbar sync --providers max,isracard,visaCal --days 30
```

> [!NOTE]
> **Unattended SMS OTP:** When Google Sheets is enabled and an unattended run hits an SMS prompt, Gizbar waits for you to paste the code into cell `OTP!B1` of your sheet. Set `GIZBAR_NOTIFY_URL` (e.g. an [ntfy.sh](https://ntfy.sh) topic URL) for a push alert on your phone.

## 3. Useful Commands

| Task | Command |
| :--- | :--- |
| **Query SQLite** *(read-only, agent-safe)* | `docker compose run --rm gizbar query "SELECT category, ROUND(SUM(charged_amount), 2) AS total FROM transactions WHERE charged_amount < 0 GROUP BY category ORDER BY total"` |
| **Rebuild Sheet from SQLite** | `docker compose run --rm gizbar sync-sheets` |
| **Online SQLite backup** | `docker compose run --rm gizbar backup /data/backup-latest.db` |
| **Inspect proxy allow/deny logs** | `docker compose logs --tail=50 egress-proxy` |

## 4. Daily Automation

- **macOS (`launchd`):** Update the paths in `deploy/com.gizbar.sync.plist`, copy it to `~/Library/LaunchAgents/`, and run `launchctl load ~/Library/LaunchAgents/com.gizbar.sync.plist`.
- **Linux / Raspberry Pi (`systemd`):** Copy `deploy/gizbar.service` and `deploy/gizbar.timer` to `/etc/systemd/system/`, update `WorkingDirectory`, and run `sudo systemctl enable --now gizbar.timer`.

## 5. Local Dev & Tests

```bash
uv sync --group dev
uv run pytest
uv run gizbar sync --mock
```
