# arb-bot

Cross-platform prediction market arbitrage bot for Polymarket and Kalshi.

## Phase 1 Verification

Run from the project root:

```bash
source .venv/bin/activate
python -m py_compile src/arb_bot/enums.py src/arb_bot/exceptions.py src/arb_bot/config.py src/arb_bot/db/base.py src/arb_bot/db/models.py src/arb_bot/db/engine.py src/arb_bot/db/repository.py
python -m pytest
```

## Phase 2 Live Smoke

The API smoke script is read-only. It fetches normalized market and quote samples by default and never places orders or calls execution endpoints.

```bash
source .venv/bin/activate
python scripts/smoke_test_apis.py --venue polymarket --limit 5
python scripts/smoke_test_apis.py --venue kalshi --limit 5
```

Polymarket public market data can be smoked without credentials:

```bash
python scripts/smoke_test_apis.py --venue polymarket --limit 5
```

Kalshi live reads require RSA API credentials:

```bash
export KALSHI_API_KEY_ID="..."
export KALSHI_PRIVATE_KEY_PATH="/absolute/path/to/kalshi-private-key.pem"
```

or:

```bash
export KALSHI_API_KEY_ID="..."
export KALSHI_PRIVATE_KEY_PEM="..."
```

To initialize SQLite and persist accepted normalized markets and quotes:

```bash
DB_PATH="./local_smoke.db" python scripts/smoke_test_apis.py --venue both --limit 5 --persist
```

## Phase 3 Match Review

Generate local candidate matches from persisted markets:

```bash
DB_PATH="./local_smoke.db" python scripts/review_matches.py --generate --limit 25
```

List candidate matches and manually review them:

```bash
DB_PATH="./local_smoke.db" python scripts/review_matches.py --list
```

Confirm or reject a reviewed match:

```bash
DB_PATH="./local_smoke.db" python scripts/review_matches.py --confirm 1
DB_PATH="./local_smoke.db" python scripts/review_matches.py --reject 2 --notes "Different settlement criteria"
```

## Phase 4 Opportunity Scan

Scan confirmed matches using the latest persisted quotes only:

```bash
DB_PATH="./local_smoke.db" python scripts/scan_opportunities.py --scan
```

List detected opportunities:

```bash
DB_PATH="./local_smoke.db" python scripts/scan_opportunities.py --list
```

The scanner does not call live APIs, size positions, or place orders. It persists `DETECTED` opportunities only.

## Phase 5 Sizing And Risk

Evaluate detected opportunities against depth, exposure, open-position, and daily-loss limits:

```bash
DB_PATH="./local_smoke.db" python scripts/size_opportunities.py --evaluate
```

List opportunities that remain detected after risk evaluation:

```bash
DB_PATH="./local_smoke.db" python scripts/size_opportunities.py --list
```

List rejected opportunities and their rejection reasons:

```bash
DB_PATH="./local_smoke.db" python scripts/size_opportunities.py --list --status rejected
```

The sizing step writes `recommended_size` for approved detected opportunities or marks failed ones `REJECTED`. It still does not submit orders.

## Phase 6 Paper Execution

Paper execute sized detected opportunities:

```bash
DB_PATH="./local_smoke.db" python scripts/paper_execute.py --execute
```

Paper execution writes simulated execution batches, filled orders, fills, open positions, and position legs. It does not call Polymarket or Kalshi execution APIs.

## Phase 7 Operations

Print a compact database-backed status snapshot:

```bash
DB_PATH="./local_smoke.db" python scripts/bot_status.py
```

Write a heartbeat row:

```bash
DB_PATH="./local_smoke.db" python scripts/bot_status.py --heartbeat --service scanner --status ok --message "alive"
```

## Always-On Runtime

Run the single-process bot locally:

```bash
source .venv/bin/activate
DB_PATH="./local_smoke.db" LIVE_TRADING=false python -m arb_bot.main
```

The process starts the continuous trade loop and FastAPI control API together. Paper mode is the default and the only executable mode in this codebase. Setting `LIVE_TRADING=true` intentionally fails startup until a live executor is implemented.

By default, each cycle samples broad market pages. For consistent local testing, restrict the loop to known market IDs:

```bash
DB_PATH="./local_smoke.db" \
LIVE_TRADING=false \
TRADE_LOOP_SCOPE_MODE=fixed \
POLYMARKET_MARKET_IDS="0xabc,0xdef" \
KALSHI_MARKET_IDS="KXEXAMPLE-YES,KXOTHER-YES" \
python -m arb_bot.main
```

`POLYMARKET_MARKET_IDS` are Polymarket condition IDs. `KALSHI_MARKET_IDS` are Kalshi tickers. Fixed mode may target only one venue for ingestion testing, but it requires at least one configured list.

Control endpoints:

```bash
curl http://localhost:8080/health
curl http://localhost:8080/status
curl http://localhost:8080/pnl
curl -X POST http://localhost:8080/pause
curl -X POST http://localhost:8080/resume
curl http://localhost:8080/metrics
```

`POST /resume` only clears the manual pause flag. It does not clear a tripped circuit breaker. To reset the breaker, send an explicit confirmation:

```bash
curl -X POST http://localhost:8080/breaker/reset \
  -H "content-type: application/json" \
  -d '{"confirm": true}'
```

## Fly.io Deployment

Create a volume before the first deploy:

```bash
fly volumes create arb_bot_data --size 1 --region iad
```

Set secrets:

```bash
fly secrets set LIVE_TRADING=false
fly secrets set KALSHI_API_KEY_ID="..."
fly secrets set KALSHI_PRIVATE_KEY_PEM="..."
```

Deploy:

```bash
fly deploy
```

GitHub Actions runs tests on pushes to `main`; deployment is blocked unless the `test` job succeeds.
