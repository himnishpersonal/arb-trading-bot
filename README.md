# arb-bot

Cross-venue prediction-market arbitrage bot for Polymarket and Kalshi.

The project ingests live market data, normalizes both venues into one schema, matches equivalent binary markets, detects cross-venue arbitrage, applies conservative risk checks, and paper-executes simulated trades. Live trading is intentionally disabled in this codebase; all execution paths are paper/simulated.

## Why This Exists

Prediction markets often list economically equivalent contracts with different wording, liquidity, fees, and prices. For a binary event, buying one venue's `YES` and the other venue's equivalent `NO` can lock in a payout if the combined entry cost is less than `$1.00` after fees and slippage.

Example:

```text
Polymarket YES ask: 0.42
Kalshi NO ask:      0.50
Gross cost:         0.92
Gross spread:       0.08
Estimated costs:    0.02
Net edge:           0.06 per contract
```

If both markets resolve against the same underlying event, one leg should pay `$1.00`. The bot looks for this locked-in edge, sizes it conservatively, and records a paper execution.

## Current Status

The useful local database is:

```bash
arb_bot.db
```

`local_smoke.db` may contain smoke-test data, but it can be single-venue only and is not necessarily useful for backtesting cross-venue PnL.

The bot can be run locally in paper mode:

```bash
DB_PATH=./arb_bot.db LIVE_TRADING=false python -m arb_bot.main
```

Setting `LIVE_TRADING=true` intentionally fails startup until a live executor is implemented.

## System Architecture

The runtime is a single async process with two main pieces:

- A continuous trade loop that ingests data, detects opportunities, sizes them, and paper-executes them.
- A FastAPI control API for health, status, PnL, pause/resume, circuit-breaker reset, and Prometheus metrics.

Core code map:

```text
src/arb_bot/
  clients/        Venue clients and signing code for Polymarket/Kalshi
  schemas/        Venue-neutral normalized market and quote models
  ingestion/      Market filters, polling, and persistence
  matching/       Cross-venue market matching and semantic hard filters
  detection/      Arbitrage opportunity detection
  risk/           Position sizing and risk checks
  execution/      Paper execution records
  db/             SQLAlchemy models, engine, repository helpers
  runtime/        Continuous loop, circuit breaker, shared state
  api/            FastAPI routes and Prometheus metrics
  ops/            Database-backed operational status snapshots
  backtest.py     Historical quote replay and simulated paper PnL report
```

CLI scripts:

```text
scripts/smoke_test_apis.py       Fetch or persist normalized live samples
scripts/review_matches.py        Generate, list, confirm, reject market matches
scripts/scan_opportunities.py    Detect opportunities from latest quotes
scripts/size_opportunities.py    Apply risk sizing to detected opportunities
scripts/paper_execute.py         Paper-execute sized opportunities
scripts/backtest_opportunities.py Replay quote history and report paper PnL
scripts/bot_status.py            Print database-backed status
```

## Data Model

SQLite is used locally. The major tables are:

```text
venues              Static venue metadata
markets             Normalized market metadata
market_quotes       Point-in-time top-of-book quote snapshots
market_matches      Candidate/confirmed/rejected Polymarket-Kalshi pairs
opportunities       Detected arbitrage opportunities
execution_batches   Paired paper execution attempts
orders              Simulated venue order records
fills               Simulated fill records
positions           Paper paired positions
position_legs       Per-venue legs for a paper position
balances            Latest venue balances, when available
pnl_snapshots       Portfolio PnL snapshots
bot_heartbeats      Runtime health records
bot_cycle_logs      Per-cycle runtime counters
```

Database setup is handled automatically by `init_db()` before scripts/runtime use the DB.

## End-To-End Pipeline

Each runtime cycle does the following:

1. Poll venue APIs for markets and top-of-book quotes.
2. Normalize raw venue payloads into `NormalizedMarket` and `NormalizedQuote`.
3. Filter out markets that are closed, malformed, or not ingestable.
4. Upsert markets and insert quote snapshots into SQLite.
5. Generate candidate cross-venue matches from open Polymarket/Kalshi markets.
6. Confirm configured known-good pairs, if `CONFIRMED_MATCH_PAIRS` is set.
7. Scan confirmed matches for two binary arbitrage directions:
   - buy Polymarket `YES` and Kalshi `NO`
   - buy Polymarket `NO` and Kalshi `YES`
8. Persist opportunities that clear gross and net edge thresholds.
9. Apply depth, exposure, open-position, and daily-loss risk checks.
10. Paper-execute approved opportunities into simulated orders, fills, and positions.
11. Write heartbeat, cycle log, API metrics, and shared runtime state.

## Matching Logic

Market matching is deliberately conservative because bad matches make arbitrage PnL meaningless.

Matching combines:

- title similarity
- token-based semantic similarity
- rules overlap
- category match
- rejected-pair exclusion

It also applies hard semantic filters:

- close-date mismatch
- numeric threshold mismatch
- entity/team mismatch
- settlement wording mismatch

Generate candidates:

```bash
DB_PATH=./arb_bot.db python scripts/review_matches.py --generate --limit 100
```

List candidates for review:

```bash
DB_PATH=./arb_bot.db python scripts/review_matches.py --list
```

Confirm or reject a candidate:

```bash
DB_PATH=./arb_bot.db python scripts/review_matches.py --confirm 1
DB_PATH=./arb_bot.db python scripts/review_matches.py --reject 2 --notes "Different settlement criteria"
```

Auto-confirm only high-confidence semantic matches:

```bash
DB_PATH=./arb_bot.db python scripts/review_matches.py \
  --generate \
  --limit 100 \
  --auto-confirm-min-similarity 0.97
```

Only `confirmed` matches feed detection and backtest PnL.

## Arbitrage Detection Logic

For each confirmed match, the detector checks both directions:

```text
Direction A:
  Polymarket YES ask + Kalshi NO ask

Direction B:
  Polymarket NO ask + Kalshi YES ask
```

For each direction:

```text
gross_cost   = leg_1_ask + leg_2_ask
gross_spread = 1.00 - gross_cost
net_edge     = gross_spread - estimated_fees - estimated_slippage
```

The candidate is persisted only if:

```text
gross_spread >= MIN_GROSS_SPREAD_CENTS
net_edge     >= MIN_NET_EDGE_CENTS
```

Defaults from `src/arb_bot/config.py`:

```text
MIN_GROSS_SPREAD_CENTS = 6.5
MIN_NET_EDGE_CENTS = 2.0
ESTIMATED_FEE_CENTS = 0.0
MAX_LEG_SLIPPAGE_CENTS = 1.0
```

## Risk And Paper Execution

Risk sizing uses:

- maximum per-position notional
- maximum total exposure
- daily loss limit
- maximum concurrent positions
- minimum orderbook depth

Important defaults:

```text
MAX_POSITION_NOTIONAL_CENTS = 2500
MAX_TOTAL_EXPOSURE_CENTS = 20000
MAX_CONCURRENT_POSITIONS = 8
MIN_ORDERBOOK_DEPTH_CONTRACTS = 25
DAILY_LOSS_LIMIT_CENTS = 5000
```

Paper execution writes records that look like an execution lifecycle:

```text
Opportunity -> ExecutionBatch -> Orders -> Fills -> Position -> PositionLegs
```

It does not call Polymarket or Kalshi order placement APIs.

## Backtesting And Resume Metrics

The historical backtest replays persisted quote snapshots for confirmed matches. It pairs quotes by timestamp tolerance, detects arbitrage, and then simulates paper trades with conservative execution constraints.

Generate a report:

```bash
DB_PATH=./arb_bot.db python scripts/backtest_opportunities.py > backtest_report.json
```

The report includes:

- quote snapshots processed
- confirmed matched markets
- paired quote snapshots
- opportunities detected
- paper trades executed
- simulated net PnL
- deployed capital
- ROI on deployed capital
- capital utilization
- average/median/max net edge
- rejection counts
- quote window start/end

Conservative simulator defaults:

```text
max_position_notional = 25.0
min_depth_contracts = 25
cooldown_minutes = 10.0
quote_pair_tolerance_sec = 5.0
```

Resume-safe wording:

```text
Built a prediction-market arbitrage backtester that processed X paired quote snapshots across Y confirmed matched markets and simulated $Z paper PnL under conservative fill, fee, slippage, depth, and cooldown assumptions.
```

Do not claim real trading profit unless real capital was used.

## Running Locally

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Kalshi reads require API credentials:

```bash
export KALSHI_API_KEY_ID="..."
export KALSHI_PRIVATE_KEY_PATH="/absolute/path/to/kalshi-private-key.pem"
```

or:

```bash
export KALSHI_API_KEY_ID="..."
export KALSHI_PRIVATE_KEY_PEM="..."
```

Polymarket public market-data reads can run without private trading credentials.

Run a read-only smoke test:

```bash
python scripts/smoke_test_apis.py --venue polymarket --limit 5
python scripts/smoke_test_apis.py --venue kalshi --limit 5
```

Persist live samples:

```bash
DB_PATH=./arb_bot.db python scripts/smoke_test_apis.py --venue both --limit 25 --persist
```

Run the always-on paper bot:

```bash
DB_PATH=./arb_bot.db \
LIVE_TRADING=false \
TRADE_LOOP_SCOPE_MODE=sampling \
TRADE_LOOP_MARKET_LIMIT=100 \
TRADE_LOOP_INTERVAL_MS=30000 \
python -m arb_bot.main
```

Run fixed-scope collection for known matched IDs:

```bash
DB_PATH=./arb_bot.db \
LIVE_TRADING=false \
TRADE_LOOP_SCOPE_MODE=fixed \
POLYMARKET_MARKET_IDS="0xabc,0xdef" \
KALSHI_MARKET_IDS="KXEXAMPLE-YES,KXOTHER-YES" \
TRADE_LOOP_INTERVAL_MS=30000 \
python -m arb_bot.main
```

`POLYMARKET_MARKET_IDS` are Polymarket condition IDs. `KALSHI_MARKET_IDS` are Kalshi tickers.

## Operating The Bot

Status snapshot:

```bash
DB_PATH=./arb_bot.db python scripts/bot_status.py
```

Control API:

```bash
curl http://localhost:8080/health
curl http://localhost:8080/status
curl http://localhost:8080/pnl
curl http://localhost:8080/metrics
curl -X POST http://localhost:8080/pause
curl -X POST http://localhost:8080/resume
```

Reset a tripped circuit breaker:

```bash
curl -X POST http://localhost:8080/breaker/reset \
  -H "content-type: application/json" \
  -d '{"confirm": true}'
```

Run in a detached `screen` session:

```bash
screen -dmS arb_bot_fixed zsh -lc '
  cd /path/to/arb_bot &&
  env PYTHONUNBUFFERED=1 DB_PATH=./arb_bot.db LIVE_TRADING=false python -m arb_bot.main >> bot_runtime.log 2>&1
'
```

Inspect or stop it:

```bash
screen -ls
tail -f bot_runtime.log
screen -S arb_bot_fixed -X quit
```

## Development And Tests

Run the full test suite:

```bash
source .venv/bin/activate
python -m pytest
```

Run focused tests:

```bash
python -m pytest tests/test_matching.py
python -m pytest tests/test_backtest.py
python -m pytest tests/test_runtime_loop.py
```

Compile core modules:

```bash
python -m py_compile \
  src/arb_bot/enums.py \
  src/arb_bot/exceptions.py \
  src/arb_bot/config.py \
  src/arb_bot/db/base.py \
  src/arb_bot/db/models.py \
  src/arb_bot/db/engine.py \
  src/arb_bot/db/repository.py
```

## Configuration Reference

Settings are loaded from environment variables and `.env` via `pydantic-settings`.

Common variables:

```text
DB_PATH
LIVE_TRADING
TRADE_LOOP_INTERVAL_MS
TRADE_LOOP_MARKET_LIMIT
TRADE_LOOP_SCOPE_MODE
POLYMARKET_MARKET_IDS
KALSHI_MARKET_IDS
CONFIRMED_MATCH_PAIRS
MATCH_MIN_SIMILARITY
MIN_GROSS_SPREAD_CENTS
MIN_NET_EDGE_CENTS
ESTIMATED_FEE_CENTS
MAX_LEG_SLIPPAGE_CENTS
MAX_POSITION_NOTIONAL_CENTS
MAX_TOTAL_EXPOSURE_CENTS
MAX_CONCURRENT_POSITIONS
MIN_ORDERBOOK_DEPTH_CONTRACTS
DAILY_LOSS_LIMIT_CENTS
API_HOST
API_PORT
```

`CONFIRMED_MATCH_PAIRS` format:

```text
polymarket_condition_id=kalshi_ticker,another_poly_id=another_kalshi_ticker
```

## Deployment

Fly.io deployment files are included.

Create a volume:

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

GitHub Actions runs tests on pushes to `main`; deployment is blocked unless the test job succeeds.

## Safety Notes

- This repository currently supports paper execution only.
- `LIVE_TRADING=true` is blocked at startup.
- Backtest PnL is simulated paper PnL, not realized profit.
- Matching quality matters more than raw opportunity count.
- Do not use backtest metrics for a resume claim until there is enough data: ideally 7 days of quote history and 20+ confirmed matched markets.
