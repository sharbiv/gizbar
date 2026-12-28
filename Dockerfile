FROM node:22-bookworm-slim AS node-runtime

FROM python:3.12-slim-bookworm

ARG INSTALL_SHEETS=false

# Install audited Debian Chromium (instead of downloading Puppeteer binaries).
RUN apt-get update && apt-get install -y --no-install-recommends \
        chromium \
        ca-certificates \
        fonts-dejavu-core \
        libgbm1 \
        libnss3 \
    && rm -rf /var/lib/apt/lists/*

# Copy Node.js runtime cleanly from official image (no curl|bash).
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

RUN useradd --create-home --uid 1000 gizbar
WORKDIR /app

# Install Node scraper dependency without executing third-party postinstall scripts.
ENV PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    GIZBAR_IN_CONTAINER=true \
    GIZBAR_DB_PATH=/data/gizbar.db \
    GIZBAR_BROWSER_PROFILE_DIR=/browser-profile \
    GIZBAR_SCRAPER_SCRIPT=/app/scraper/run.mjs

COPY scraper/package*.json ./scraper/
RUN cd /app/scraper \
    && if [ -f package-lock.json ]; then \
           npm ci --omit=dev --ignore-scripts; \
       else \
           npm install --omit=dev --ignore-scripts; \
       fi

COPY pyproject.toml README.md ./
COPY src ./src
COPY scraper/run.mjs ./scraper/run.mjs

RUN if [ "$INSTALL_SHEETS" = "true" ]; then \
        pip install --no-cache-dir ".[sheets]"; \
    else \
        pip install --no-cache-dir "."; \
    fi

RUN mkdir -p /data /browser-profile && chown -R gizbar:gizbar /app /data /browser-profile

USER gizbar
ENTRYPOINT ["gizbar"]
CMD ["sync"]
