set dotenv-load

default: help

help:
    @just --list

# Install all deps (JS + Python)
install:
    uv sync
    pnpm install

# Collides with the background agent on :5000 if `just install-agents` is in use; `just svc stop fava` first.
# Run Fava on the ledger in the foreground. Set LEDGER_DIR to override the default ./data location.
fava:
    uv run fava ${LEDGER_DIR:-./data}/journal/journal.beancount

# Extraction flow
extract:
    uv run extract
    just format

# Download bank statement CSVs into statements/ (config: $LEDGER_DIR/config/fetch.yaml)
fetch *args:
    uv run fetch {{args}}

# Re-align all .bean files in LEDGER_DIR (matches .vscode beancountFormatter prefixWidth=45).
# Excludes auto-generated directories (tickers/ written by update-stock-price).
format:
    @find "${LEDGER_DIR:-./data}" -type d -name tickers -prune -o -name '*.bean' -print | xargs uv run bean-format-compat -i -w 45

# Rewrite merchant payees to the canonical names in $LEDGER_DIR/config/merchants.yaml
# (header strings + a raw: line only). Flags: --dry-run, --month YYYY-MM, --file PATH.
normalize-payees *args:
    uv run normalize-payees {{args}}

# Write the mobile snapshot (phone app data) to $LEDGER_DIR/mobile/snapshot.json.
# Personal inputs: $LEDGER_DIR/config/mobile.yaml. Flags: --asof YYYY-MM-DD, --out PATH.
# Merchant logo URLs use the web app's publishable logo token (apps/web/.env.local).
mobile-snapshot *args:
    uv run mobile-snapshot --web-env apps/web/.env.local {{args}}

# Read-only check of planned cash moves: overdue ones, a plan and a forecast
# that both count, and planned amounts copied into docs. Flags: --asof, --docs GLOB, --strict.
plan-check *args:
    uv run plan-check {{args}}

# Stock price updater
prices:
    uv run update-stock-price

# Backfill historical prices so every held commodity has one price per ISO week
backfill-prices *args:
    uv run backfill-prices {{args}}

# Forecast generation
forecast *args:
    uv run generate-forecast {{args}}
    just format

# Regenerate the demo ledger's transactions/ tree (deterministic).
# Default points at a sibling checkout of mars-universe-beancount-demo.
regen-demo *args:
    uv run python scripts/generate-demo-ledger.py --out ../mars-universe-beancount-demo {{args}}

# Build the Chrome browser extension (output: packages/card-balance-browser-extension/build/)
build-extension:
    pnpm --filter card-balance-browser-extension build

# Run the Next.js viewer (apps/web) in production mode — http://localhost:3000
web *args:
    pnpm --filter web exec next start {{args}}

web-dev *args:
    pnpm --filter web dev {{args}}

web-build:
    pnpm --filter web build

# --- macOS background services (launchd agents + SwiftBar menu). See deploy/macos/README.md ---

# Render + load the Fava and web agents from .env, link the SwiftBar plugin. Builds a web release if none exists.
install-agents:
    deploy/macos/install.sh

uninstall-agents:
    deploy/macos/install.sh --uninstall

# Build the web viewer and promote it to the running service (about a one-second blip)
release-web:
    deploy/macos/release-web.sh

# uv sync + restart the Fava service (after a fork bump or extension change)
restart-fava:
    deploy/macos/restart-fava.sh

# start|stop|restart|status [fava|web|all]
svc *args:
    deploy/macos/ctl.sh {{args}}

# Python tests for beancount-tooling (args go to pytest, e.g. `just test -k merchant`).
# LEDGER_DIR comes from .env; the suite installs synthetic configs and never reads it.
test *args:
    cd packages/beancount-tooling && uv run pytest -q {{args}}

# Python tests for ledger-data-api (synthetic ledgers in temp dirs only).
test-api *args:
    cd packages/ledger-data-api && uv run pytest -q {{args}}

# Web engine unit tests (node --test on the TypeScript source, no extra deps).
# Private prototype parity runs only when RUNWAY_PARITY_FIXTURE points at a JSON
# fixture, e.g. RUNWAY_PARITY_FIXTURE=$LEDGER_DIR/<private>/runway-parity.json just test-web
test-web *args:
    cd apps/web && node --import ./lib/runway/test/resolve-ts.mjs --test 'lib/runway/**/*.test.ts' 'lib/plan/**/*.test.ts' 'lib/dashboard/**/*.test.ts' {{args}}

# --- Agent-written dashboard (spec + archive in $LEDGER_DIR/config/dashboard/) ---

# Data comes from Fava's dashboard endpoint, else `uv run mobile-snapshot`.
# Prints instructions + catalog, the live data path index (with [nullable]
# marks), the last 3 issues, 30 days of changelog with active pins and
# rejections, and feedback since the last issue. Flag: --data PATH.
# Print the daily agent's dashboard prompt
dashboard-prompt *args:
    node --import ./apps/web/lib/runway/test/resolve-ts.mjs apps/web/scripts/dashboard-prompt.ts {{args}}

# On pass writes spec.lkg.json + issues/<issueDate>.json; on failure exits 1.
# Writing needs meta.issueDate == today. Prints lead, hero and top-level order;
# warns (non-blocking) when they repeat one of the last 3 issues.
# Flags: --spec PATH (check only, never writes), --data PATH, --no-write.
# Run the render gate on the dashboard spec against live data
dashboard-check *args:
    node --import ./apps/web/lib/runway/test/resolve-ts.mjs apps/web/scripts/dashboard-check.ts {{args}}

# Capture the live Today issue (wide, wide-dark, mid, phone) and measure it.
# PNGs + report.json go to $LEDGER_DIR/build/dashboard-look/<today>.
dashboard-look *args:
    node --import ./apps/web/lib/runway/test/resolve-ts.mjs apps/web/scripts/dashboard-look.ts {{args}}

# Restore spec.json from the last spec that passed the check.
dashboard-revert:
    #!/usr/bin/env bash
    set -euo pipefail
    dir="${LEDGER_DIR:?LEDGER_DIR is not set}/config/dashboard"
    if [ ! -f "$dir/spec.lkg.json" ]; then echo "No spec.lkg.json in $dir" >&2; exit 1; fi
    cp "$dir/spec.lkg.json" "$dir/spec.json"
    echo "Restored $dir/spec.json from spec.lkg.json"

# Lint / format everything (Python + JS/TS)
lint: lint-py lint-js
fmt: fmt-py fmt-js

# Python (ruff fetched on-demand via uvx)
fmt-py:
    uvx ruff format packages/beancount-tooling packages/ledger-data-api

lint-py:
    uvx ruff check packages/beancount-tooling packages/ledger-data-api

# JS/TS via Biome (apps/web + browser extension), configured in biome.json
fmt-js:
    pnpm format

lint-js:
    pnpm lint

# Auto-fix Biome lint issues when safe
lint-js-fix:
    pnpm lint:fix
