FROM node:24-bookworm-slim AS node-runtime

FROM python:3.12-slim-bookworm

ARG INSTALL_SHEETS=false

COPY certs/ /tmp/extra-certs/

# Trust optional local CA certs in gitignored certs/*.crt before switching APT to HTTPS.
RUN set -eux; \
    mkdir -p /usr/local/share/ca-certificates /etc/ssl/certs; \
    i=0; \
    for f in /tmp/extra-certs/*.crt; do \
        [ -f "$f" ] || continue; \
        awk -v prefix="/usr/local/share/ca-certificates/extra-${i}-" ' \
            /-----BEGIN CERTIFICATE-----/ { n++; out=prefix n ".crt" } \
            out { print > out } \
            /-----END CERTIFICATE-----/ { close(out); out="" }' "$f"; \
        i=$((i + 1)); \
    done; \
    if ls /usr/local/share/ca-certificates/extra-*.crt >/dev/null 2>&1; then \
        if command -v update-ca-certificates >/dev/null 2>&1; then \
            update-ca-certificates; \
        else \
            cat /usr/local/share/ca-certificates/extra-*.crt >> /etc/ssl/certs/ca-certificates.crt; \
        fi; \
    fi; \
    sed -i 's|http://|https://|g' /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Retries=5 \
            -o Acquire::ForceIPv4=true \
            -o Acquire::http::Pipeline-Depth=0 \
            update; \
    apt-get -o Acquire::Retries=5 \
            -o Acquire::ForceIPv4=true \
            -o Acquire::http::Pipeline-Depth=0 \
            install -y --no-install-recommends \
        chromium \
        ca-certificates \
        fonts-dejavu-core \
        libgbm1 \
        libnss3 \
        libnss3-tools \
        tzdata; \
    update-ca-certificates; \
    rm -rf /var/lib/apt/lists/*

# Copy Node.js 24 runtime cleanly from official image (supports NODE_USE_ENV_PROXY=1).
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

# Create non-root user and import any custom CA certs into Chromium's NSS store.
RUN useradd --create-home --uid 1000 gizbar \
    && if ls /usr/local/share/ca-certificates/extra-*.crt >/dev/null 2>&1; then \
           mkdir -p /home/gizbar/.pki/nssdb; \
           certutil -d sql:/home/gizbar/.pki/nssdb -N --empty-password; \
           for crt in /usr/local/share/ca-certificates/extra-*.crt; do \
               certutil -d sql:/home/gizbar/.pki/nssdb -A -t "CT,C,C" -n "$(basename "$crt")" -i "$crt"; \
           done; \
           chown -R gizbar:gizbar /home/gizbar/.pki; \
       fi \
    && rm -rf /tmp/extra-certs

WORKDIR /app

ENV PUPPETEER_SKIP_DOWNLOAD=true \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    NODE_USE_ENV_PROXY=1 \
    NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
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
