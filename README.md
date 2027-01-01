# 30BelowMA_BUY_Cross_Sell

A cryptocurrency mean-reversion research laboratory, optimizer, portfolio simulator, and paper-trading backbone. The core hypothesis is straightforward: **buy a large pullback below a moving average (long-only) and exit once price closes back above that moving average.**

> [!NOTE]
> The repository name reflects an early idea (30% below MA). The actual drop threshold is fully configurable (default baseline: `20%`; optimization grid: `10%–30%`).

> [!WARNING]
> **Research & paper-only repository.** There is no live order-submission path in this repository, and the current portfolio simulator contains known **look-ahead and in-sample biases** documented in [Known Limitations & Biases](#known-limitations--biases). Do not treat backtest returns or paper fills as live performance forecasts.

---

## Table of Contents

1. [Repository Components & Architecture](#repository-components--architecture)
2. [Trading Algorithm Specification (Exact Code Behavior)](#trading-algorithm-specification-exact-code-behavior)
3. [Data Ingestion & Universe Selection](#data-ingestion--universe-selection)
4. [The Optimizer — Deep Dive](#the-optimizer--deep-dive)
   - [Per-Symbol Multi-Timeframe Optimizer](#1-per-symbol-multi-timeframe-optimizer)
   - [Global Uniform Optimizers](#2-global-uniform-optimizers)
   - [What Happens If Scheduled to Iterate on Every New Daily Bar](#what-happens-if-scheduled-to-iterate-on-every-new-daily-bar)
5. [The Decision Engine — Deep Dive](#the-decision-engine--deep-dive)
   - [Research Decision Engine: Shared-Capital Portfolio Simulator](#1-research-decision-engine-daily-portfolio-simulator)
   - [Legacy Research Decision Engine: Event-Driven Backtester](#2-legacy-research-decision-engine-event-driven-backtester)
   - [Live Paper Decision Engine: Trader Backbone](#3-live-paper-decision-engine-trader-backbone)
6. [Metric Definitions & Implementation Quirks](#metric-definitions--implementation-quirks)
7. [Known Limitations & Biases](#known-limitations--biases)
8. [Roadmap: Taking This to a Real-World Trading Algorithm](#roadmap-taking-this-to-a-real-world-trading-algorithm)
9. [Setup & Command Reference](#setup--command-reference)
10. [Configuration & Output Layout](#configuration--output-layout)

---

## Repository Components & Architecture

This repository contains three distinct workflows sharing the same pullback concept:

| Component | Entry Point | Purpose | Live Orders? |
| :--- | :--- | :--- | :--- |
| **Research & Optimization CLI** | `run_download.py`, `run_per_symbol_optimization.py`, `run_portfolio_optimized.py` | Downloads historical candles, runs parameter grid searches, simulates shared-capital portfolios, and saves CSV/PNG reports. | No |
| **Paper-Trading Backbone (`Trader/`)** | `Trader/run_dashboard.py` | Polls live public Binance Spot candles + CoinGecko top-50 market-cap rankings, applies closed-candle signals and paper risk gates, persists state to SQLite, and serves a local control dashboard (`127.0.0.1:8765`) with live timeframe switching (`15M`–`1D`). | No (Paper Only) |
| **Isolated Spot Runner (`SimpleTest/`)** | `SimpleTest/run_strategy.py` | Standalone backtest/paper runner using public Coinbase Exchange + CoinGecko feeds with HTML reports. | No (Paper Only) |

### End-to-End Architecture

```mermaid
flowchart TD
    subgraph Ingestion["1. Market Data & Universe"]
        B1["Binance Spot API (ccxt)"] --> DL["run_download.py / src/data_loader.py"]
        YF["Yahoo Finance fallback (USD)"] --> DL
        DL --> CACHE["data/raw/tf/*.parquet and .csv\n+ data/top50_universe.json"]
    end

    subgraph Research["2. Signal, Trade Extraction and Optimization"]
        CACHE --> IND["src/indicators.py\n(EMA / SMMA / SMA)"]
        IND --> SIG["src/strategy.py\ngenerate_signals() and extract_symbol_trades()"]
        SIG --> PSO["run_per_symbol_optimization.py\nsrc/per_symbol_optimizer.py"]
        SIG --> GOPT["run_optimization.py\nsrc/optimizer.py"]
        PSO --> PARAMS["results/per_symbol_best_parameters.csv\nresults/per_symbol_timeframe_best_parameters.csv"]
    end

    subgraph Decision["3. Research Portfolio Decision Engine"]
        PARAMS --> PORT["run_portfolio_optimized.py\nsrc/portfolio_simulator.py"]
        CACHE --> PORT
        PORT --> OUT["Equity Curves, Drawdowns,\nTrade Logs, Uniform Comparison"]
    end

    subgraph Paper["4. Separate Live Paper Decision Engine (Trader/)"]
        CG["CoinGecko Top-50 Rank"] --> SVC["TraderService"]
        B2["Binance Spot Closed Candles\n(raw_candles[:-1])"] --> SVC
        SVC --> RISK["RiskManager\n(Pause, Slots, Exposure, Daily Loss, Cash)"]
        RISK --> BROKER["PaperBroker + SQLite Ledger"]
        BROKER --> UI["Local Web Dashboard\nhttp://127.0.0.1:8765"]
    end
```

---

## Trading Algorithm Specification (Exact Code Behavior)

All core research logic lives in [src/indicators.py](src/indicators.py) and [src/strategy.py](src/strategy.py).

### 1. Moving Average Definitions

Moving average periods (`ma_period`) are measured in **bars**, not calendar days. `MA-50` means 50 daily bars on `1d`, 50 four-hour bars on `4h`, 50 hourly bars on `1h`, or 50 fifteen-minute bars on `15m`.

| `ma_type` | Smoothing Formula | Pandas Implementation (`src/indicators.py`) | Where Available |
| :--- | :--- | :--- | :--- |
| `EMA` | $\alpha = \dfrac{2}{N + 1}$ | `series.ewm(span=period, adjust=False).mean()` | Optimizer, portfolio, `Trader/`, `SimpleTest/` |
| `SMMA` (Wilder's RMA) | $\alpha = \dfrac{1}{N}$ | `series.ewm(alpha=1.0 / period, adjust=False).mean()` | Research optimizer, portfolio, `SimpleTest/` |
| `SMA` | Equal-weight rolling mean | `series.rolling(window=period, min_periods=1).mean()` | Single-backtest CLI (`run_backtest.py`) only |

Both `EMA` and `SMMA` use recursive initialization with `adjust=False`:

$$MA_0 = C_0, \qquad MA_t = \alpha C_t + (1 - \alpha) MA_{t-1}$$

### 2. Entry and Exit Conditions

For each bar $t$ with closing price $C_t$, moving average $MA_t$, and fractional drop threshold $d$ (`drop_pct`, e.g., `0.20` for 20%):

$$\text{Buy Threshold: } B_t = MA_t \cdot (1 - d)$$

$$\text{Distance to MA: } \Delta_t = \frac{C_t - MA_t}{MA_t}$$

$$\text{Enter Long (when flat): } C_t \le B_t \quad \text{(equivalently } \Delta_t \le -d\text{)}$$

$$\text{Exit Long (when holding): } C_t > MA_t$$

**Exact nuance of the rules:**
- **Entry is a level condition, not a crossover.** If price closes below $B_t$ and you are flat, it enters immediately—even if price was already below $B_{t-1}$ on the previous bar (for example, right after exiting or after warmup ends).
- **Exit is a level condition above the *current* MA.** Because $MA_t$ drifts downward during a prolonged drawdown, price can recover above $MA_t$ and trigger an exit at a **loss** (below entry price).
- **No secondary exits exist in the strategy.** There is no stop-loss, no take-profit target, no trailing stop, and no maximum holding period.

*Example:* With `ma_period = 50`, `drop_pct = 0.20`, and $MA_t = 100$, the buy threshold is $80.00$. A close at $79.50$ opens a long position. While held, the position stays open on every bar where $C_t \le MA_t$ and closes on the first bar where $C_t > MA_t$.

### 3. Stateful Single-Symbol Trade Extraction (`extract_symbol_trades`)

For each symbol DataFrame, [src/strategy.py](src/strategy.py#L56-L141) converts signals into completed trade proposals:

1. **Minimum history check:** If `len(df) < ma_period + 5`, immediately returns `[]` (no trades).
2. **Cost multiplier per side:**
   $$c = \frac{\text{commission\_bps} + \text{slippage\_bps}}{10000}$$
   With default `config.yaml` values (`commission_bps = 7.5`, `slippage_bps = 5.0`), $c = 0.00125$ (`0.125%` per side, roughly `0.25%` round-trip).
3. **Warmup offset:** The loop runs chronologically for `i` in `range(ma_period, len(closes))`. Bars `0 .. ma_period - 1` still warm up the recursive MA, but cannot trigger entries.
4. **Position state machine:** Long-only, strictly **one position per symbol**, zero pyramiding/averaging down:
   - When `in_position == False` and `buys[i]` is `True`:
     - `in_position = True`, `entry_idx = i`
     - `entry_price = closes[i] * (1.0 + c)`
   - When `in_position == True` and `sells[i]` is `True`:
     - `exit_price = closes[i] * (1.0 - c)`
     - `net_pnl_fraction = (exit_price - entry_price) / entry_price`
     - `bars_held = i - entry_idx`
     - Appends completed trade record and sets `in_position = False`.
5. **Same-close fill assumption:** Signals evaluated on bar `i`'s close are filled at bar `i`'s close (plus/minus `c`), not bar `i + 1`'s open.
6. **End-of-history behavior:** If `in_position == True` when the loop ends, that open trade is **silently discarded**—it is neither force-closed nor returned in the trade list.

---

## Data Ingestion & Universe Selection

Historical data is managed by [run_download.py](run_download.py) and [src/data_loader.py](src/data_loader.py).

- **Research universe ranking (`get_top_50_symbols`):** Fetches all Binance Spot markets via `ccxt`, keeps only `spot == True`, `active == True`, matching `quote_currency` (default `USDT`), then excludes:
  - Stablecoins/fiats: `USDC`, `FDUSD`, `TUSD`, `BUSD`, `DAI`, `EUR`, `GBP`, `TRY`, `USDP`, `USDD`, `AEUR`
  - Leveraged tokens ending in `UP`, `DOWN`, `BEAR`, or `BULL`
  - Sorts remaining pairs by **24-hour `quoteVolume`** descending and takes the top `top_n` (default `50`), saving the snapshot to `data/top50_universe.json`.
  - *(Note: The separate `Trader/` paper backbone uses a different universe source—**CoinGecko top-50 market-cap rank** mapped to active Binance Spot `USDT` pairs.)*
- **Pagination & caching:** Fetches `limit=1000` candles per request starting from `now - lookback_days` (default `730` days for `1d`, `4h`, `1h`, and `15m`), advancing `current_since = ohlcv[-1][0] + 1`.
- **Incremental merge behavior:** When a cache file already exists at `data/raw/<timeframe>/<SYMBOL>.parquet` (or `.csv`), the loader **concatenates old + new rows**, deduplicates by `timestamp` with `keep="last"`, sorts ascending, and writes **both** `.parquet` and `.csv`. Old candles older than `lookback_days` are **never pruned**.
- **Minimum write threshold:** Only datasets with `>= 30` candles are written.
- **Yahoo Finance fallback (`--provider auto`):** If Binance fails, falls back to Yahoo `BASE-USD` tickers in a **separate** cache under `data/raw/yfinance/<timeframe>/`. Yahoo enforces intraday limits (`59` days for `15m`, `729` days for `1h`/`4h`; `4h` is resampled from UTC `1h` bars requiring all 4 hourly observations). USD data is never merged with Binance USDT data.
- **Optimization reads Parquet only** via `load_all_timeframes_data()`, scanning **all `.parquet` files present** in each timeframe folder—not just the current `data/top50_universe.json`.

---

## The Optimizer — Deep Dive

There are **two distinct optimization engines** in this repository.

### 1. Per-Symbol Multi-Timeframe Optimizer

Implemented in [run_per_symbol_optimization.py](run_per_symbol_optimization.py) and [src/per_symbol_optimizer.py](src/per_symbol_optimizer.py).

- **Default search grid** ([config.yaml](config.yaml)):
  - `timeframes`: `["1d", "4h", "1h", "15m"]` (4)
  - `ma_types`: `["EMA", "SMMA"]` (2)
  - `ma_periods`: `[20, 30, 50, 100, 150, 200]` (6)
  - `drop_pcts`: `[0.10, 0.15, 0.20, 0.25, 0.30]` (5)
  - Total: **60 combinations per symbol per timeframe**, or **240 combinations per symbol** across all 4 timeframes.
- **Dataset eligibility gate:** For each `(symbol, timeframe)`, the DataFrame is included only if `len(df) >= min(ma_periods) + 10` (default `30` bars). Individual combinations inside the grid whose `ma_period + 5 > len(df)` simply return `0` trades.
- **Exhaustive brute-force sweep (`optimize_single_symbol`):**
  1. Computes the Cartesian product `itertools.product(target_tfs, ma_types, ma_periods, drop_pcts)`.
  2. For each tuple, runs `extract_symbol_trades(...)` from bar `ma_period` to the end of the cached history.
  3. Passes those completed trades into `calculate_trade_metrics(...)` to produce trade count, win rate, profit factor, compounded return, average trade return, max drawdown, pseudo-Sharpe, and average bars held.
- **Winner selection & tie-breaking:**
  - Filters to rows with `total_trades > 0` first (even if every active combination lost money).
  - If no combination produced any completed trade, returns `grid_df.iloc[0]` (the very first grid row).
  - Primary and secondary sort keys:
    | `ranking_metric` | Primary Sort | Tie-Breaker |
    | :--- | :--- | :--- |
    | `sharpe_ratio` *(default in `config.yaml`)* | `sharpe_ratio` desc | `total_return_pct` desc |
    | `profit_factor` | `profit_factor` desc | `total_return_pct` desc |
    | `total_return_pct` | `total_return_pct` desc | `sharpe_ratio` desc |
- **Two winner tables emitted:**
  1. `results/per_symbol_timeframe_best_parameters.csv`: **1 winner per `(symbol, timeframe)`** (used by `run_portfolio_optimized.py --by-timeframe`).
  2. `results/per_symbol_best_parameters.csv` & `.md`: **1 overall winner per `symbol`** across all evaluated timeframes (used by `run_portfolio_optimized.py` without `--by-timeframe`).
  - Note: Master CSV sorting places `total_return_pct` first if `ranking_metric == "total_return_pct"`, otherwise `sharpe_ratio`.

### 2. Global Uniform Optimizers

One single `(ma_type, ma_period, drop_pct)` applied uniformly across every symbol in a timeframe:

1. **Inside `run_portfolio_optimized.py --by-timeframe`:**
   - Evaluates `ma_types × ma_periods × drop_pcts` (`30` uniform configs per timeframe) via `run_multi_asset_portfolio()`.
   - Always picks the uniform benchmark winner strictly by **highest `total_return_pct`**, regardless of `optimization.target_metric` in `config.yaml`.
2. **Standalone `run_optimization.py` ([src/optimizer.py](src/optimizer.py)):**
   - Sweeps `timeframes × ma_types × ma_periods × drop_pcts` using the legacy `Backtester`.
   - For each combination, runs both pooled `run_per_symbol_backtest()` metrics and `Backtester.run_portfolio_simulation()` (event-based, cost-basis equity).
   - Writes `results/optimization_grid.csv` sorted by `trade_sharpe_ratio` (default), `portfolio_return_pct`, `profit_factor`, or `win_rate_pct`.

---

### What Happens If Scheduled to Iterate on Every New Daily Bar

Suppose you schedule the current research pipeline via `cron` / `launchd` / Task Scheduler to run shortly after each daily candle close (`00:00 UTC`):

```mermaid
sequenceDiagram
    autonumber
    participant Cron as Scheduler (00:00 UTC + buffer)
    participant DL as run_download.py
    participant Cache as data/raw/tf/*.parquet
    participant Opt as run_per_symbol_optimization.py
    participant Port as run_portfolio_optimized.py

    Cron->>DL: Fetch top 50 by 24h volume (730d lookback)
    DL->>Cache: Concat + dedup(timestamp, keep="last") (retains old bars and coins)
    Cron->>Opt: Full brute-force grid scan over ALL cached files
    Opt->>Cache: Read entire accumulated history (expanding window)
    Opt-->>Opt: Test 60 combos/symbol/tf (240 across 4 tfs), zero state/memory
    Opt->>Port: Overwrite per_symbol_*_best_parameters.csv in place
    Cron->>Port: Simulate full portfolio from day 1 with TODAY's winners
    Port-->>Port: Sort same-day entries by realized return_pct; overwrite outputs
```

Specifically, here is **exact step-by-step behavior** of the current code under daily scheduling—and the subtle traps you would hit:

1. **Expanding Window, Not Rolling Window:**
   - `run_download.py` fetches `lookback_days = 730` and merges it into the existing Parquet file without deleting candles older than 730 days. Day 1 evaluates 730 bars; Day 365 evaluates 1,095 bars. Unless you explicitly trim old rows, the optimizer's window expands indefinitely.
2. **Incomplete Final Candle Risk:**
   - Unlike `Trader/src/trader/service.py` (which explicitly strips the forming candle via `raw_candles[:-1]`), `run_download.py` saves **whatever Binance returns** including the currently forming candle. If the scheduled job runs at `00:00:05 UTC`, yesterday's bar is finalized, *plus* a 5-second-old `00:00 UTC` bar can already be written into the Parquet file and evaluated as a closing signal.
3. **Universe Drift & Orphaned Files:**
   - `top50_universe.json` is overwritten with today's top 50 by 24h volume, but coins that drop out of the top 50 remain as `.parquet` files inside `data/raw/<tf>/`. Both `run_per_symbol_optimization.py` and `run_portfolio_optimized.py` scan **every `.parquet` file in the directory**, so the evaluated universe grows monotonically over time rather than staying capped at the current top 50.
4. **Full Re-Optimization With Zero Memory / Hysteresis:**
   - The optimizer is **completely stateless**. It does not run incrementally or keep yesterday's selected parameters. Every single daily run re-runs all `N_symbols × N_tfs × 2 × 6 × 5` trade extractions from scratch.
   - **Parameter thrashing:** Because winners are ranked on unregularized `sharpe_ratio` (often over just a handful of trades), a single newly closed bar—or one trade finally closing after a long drawdown—can cause a symbol's winner to jump abruptly from, say, `EMA-20 / 10%` to `SMMA-200 / 30%`.
5. **No Open-Position Parameter Handoff:**
   - If a live execution layer read `per_symbol_best_parameters.csv` daily while holding a position opened under `EMA-50 / 20%`, and the next day's optimization flipped that symbol to `SMMA-20 / 10%`, there is no built-in parameter versioning to ensure the open position exits under its original rule (or explicitly migrates).
6. **In-Place Overwrites (No Audit Trail):**
   - Outputs in `results/` have no timestamped run IDs. Each scheduled iteration overwrites `per_symbol_best_parameters.csv`, `per_symbol_timeframe_best_parameters.csv`, grid CSVs, trade logs, and PNG dashboards, destroying the previous day's parameter snapshot unless you archive externally.
7. **Retrospective Portfolio Re-Simulation:**
   - `run_portfolio_optimized.py --by-timeframe` replays the **entire** history from day 1 using *today's* newly selected winners. That makes the daily equity dashboard a shifting hindsight curve rather than a true record of what the system would have earned day by day.

*(By contrast, a proper **walk-forward daily iteration** freezes parameters from `[t - W, t - 1]`, executes **only** bar `t` out-of-sample, appends bar `t`'s decision/fill to an immutable ledger, and only re-optimizes on a controlled cadence—such as weekly or monthly—with minimum improvement hurdles and no changes to already-open positions.)*

---

## The Decision Engine — Deep Dive

This repository contains **three separate decision engines** that determine whether a signal actually becomes a trade and how much capital it receives.

### 1. Research Decision Engine: Daily Portfolio Simulator

Implemented in [src/portfolio_simulator.py](src/portfolio_simulator.py) (`run_multi_asset_portfolio`), invoked by `run_portfolio_optimized.py`.

1. **Candidate generation:** Calls `extract_symbol_trades()` independently for every symbol using its configured `(ma_type, ma_period, drop_pct, timeframe)`. Only **completed** trades enter the candidate list.
2. **Calendar-date bucketing:** Extracts `date = pd.to_datetime(entry_date).date()` and groups all candidate entries into `trades_by_entry[date]`. Intraday timestamps (`4h`, `1h`, `15m`) are **collapsed to calendar dates**, losing intraday event order.
3. **Daily decision loop** (for every unique date `d` across all loaded symbols):
   - **Step A — Process exits first:** Any open position with `d >= exit_date` is closed to free slots and capital:
     ```python
     pnl = alloc * trade["net_pnl_fraction"]
     cash += alloc + pnl
     ```
   - **Step B — Prioritize & size new entries:**
     - **Candidate ranking (CRITICAL LIMITATION):** Same-day entries are sorted by:
       ```python
       day_entries = sorted(trades_by_entry[d], key=lambda t: t.get("return_pct", 0), reverse=True)
       ```
       This ranks competing entries by their **eventual realized return**, which is **unknowable at entry time** (look-ahead bias).
     - **Slot gate:** Requires `len(open_positions) < max_positions` (default `10`).
     - **Sizing formula (cost-basis equity, not MTM):**
       ```python
       current_est_equity = cash + sum(p["allocated_dollars"] for p in open_positions)
       target_alloc = current_est_equity * max_position_size   # default 10%
       alloc = min(target_alloc, cash)
       ```
     - **Minimum order gate:** Executes only if `alloc >= 50.0` USDT. No exchange lot-size or `minNotional` checks are performed.
     - **No duplicate-symbol guard beyond single-symbol extraction** (a symbol can technically re-enter on the same day if its previous position exited in Step A).
   - **Step C — Daily Mark-to-Market (MTM):**
     ```python
     curr_close = close_lookup.get(sym, {}).get(d, entry_p)
     invested_mkt_val += alloc * (curr_close / entry_p)
     total_daily_equity = cash + invested_mkt_val
     ```
     If a symbol lacks a close on date `d`, it silently falls back to `entry_p` (masking unrealized gain/loss).

### 2. Legacy Research Decision Engine: Event-Driven Backtester

Implemented in [src/backtester.py](src/backtester.py) (`Backtester.run_portfolio_simulation`), invoked by `run_backtest.py` and `run_optimization.py`.

| Behavior | `portfolio_simulator.py` (Dashboard) | `backtester.py` (Legacy) |
| :--- | :--- | :--- |
| Event ordering | Grouped by **calendar date** (destroys intraday order) | Sorted by exact **timestamp** (`EXIT_SIGNAL` before `ENTRY_SIGNAL` on ties) |
| Same-time entry tie-breaking | **Look-ahead sort** by eventual `return_pct` desc | Chronological insertion order (no return look-ahead) |
| Equity & drawdown accounting | Daily **mark-to-market** (`curr_close / entry_p`) | **Cost basis only** (`allocated_dollars`) — hides open unrealized drawdowns |
| Unclosed end-of-history trades | Omitted from candidate list | Omitted from candidate list |

Because these two engines differ in event order, tie-breaking, and valuation, do **not** expect identical returns or drawdowns between `run_backtest.py`/`run_optimization.py` and `run_portfolio_optimized.py`.

### 3. Live Paper Decision Engine: Trader Backbone

Implemented in [Trader/src/trader/](Trader/src/trader/) and launched via [Trader/run_dashboard.py](Trader/run_dashboard.py). This is a **strictly paper-only** engine using a single configured strategy (`EMA-50`, `20%` drop by default in [Trader/config/paper.yaml](Trader/config/paper.yaml)) with a live dashboard timeframe switcher (`15M`, `30M`, `1H`, `2H`, `4H`, `1D`).

Every `poll_seconds` (default `60s`), `TraderService._poll_once()` executes this exact causal decision pipeline:

1. **Universe Refresh (`universe.py`):** Every `900s` (retry `300s` on failure), fetches CoinGecko's **top-50 market-cap ranking** and maps symbols to active Binance Spot `USDT` pairs. Open positions that fall out of the top 50 stay monitored for exits, but cannot trigger new entries.
2. **Ticker & OHLCV Fetch:** Calls `fetch_tickers(symbols)` and `fetch_ohlcv(symbol, timeframe, limit=120)`.
3. **Forming-Candle Removal & Validation (`Trader/src/trader/strategy.py`):**
   - Drops the incomplete current candle: `closed_candles = raw_candles[:-1]`.
   - Requires `len(raw_candles) >= ma_period + 6` (so `>= ma_period + 5` closed candles).
   - Validates numeric, finite, positive closes; deduplicates and sorts timestamps.
   - Verifies strict bar spacing: `(timestamps.diff().dropna() != interval_ms).any()` → emits `DATA_GAP` and blocks signals.
4. **Idempotency & Gap Gate (`_process_new_close_locked`):**
   - First successful poll for a symbol records `last_candle:{symbol}` (`WARMUP_BASELINE`) and **never replays historical signals** into orders.
   - If `timestamp <= previous` → no-op (prevents duplicate decisions on the same bar).
   - If `timestamp - previous != interval_ms` → logs `CANDLE_GAP`, advances baseline, skips order.
5. **Signal Branching:**
   - **If holding a position:** If `close > moving_average`, calls `PaperBroker.sell()` immediately—**exits remain enabled even when paused or when the universe is stale.**
   - **If flat:** Requires `signal == "ENTRY"` (`close <= ma * (1 - drop_pct)`), **and** `ticker_available`, **and** `universe_status == "current"`, **and** `symbol in tradeable_symbols`, **and** `day_start_equity` initialized.
6. **Independent Risk Gate (`RiskManager.approve_entry` in [Trader/src/trader/risk.py](Trader/src/trader/risk.py)):** Checks fail-fast in this exact order:
   1. `paused` is `False`
   2. `price > 0`
   3. No existing open position for `symbol`
   4. `len(positions) < max_open_positions` *(default: `3`)*
   5. `daily_pnl > -max_daily_loss_quote` *(default: `100.0` USDT)*
   6. `gross_exposure + min(order_quote_amount, max_position_quote) <= max_gross_exposure_quote` *(default: `250.0` per trade, `750.0` gross)*
   7. `affordable_amount = cash / (1 + commission_bps / 10000)` → `quote_amount = min(quote_amount, affordable_amount) >= 10.0` USDT
7. **Simulated Execution (`PaperBroker` in [Trader/src/trader/execution.py](Trader/src/trader/execution.py)):**
   - **BUY:** `fill_price = ticker * (1 + slippage)`, `spend = min(quote_amount, cash / (1 + fee))`, `fee = spend * fee_frac`, `quantity = spend / fill_price`.
   - **SELL:** `fill_price = ticker * (1 - slippage)`, `gross = quantity * fill_price`, `fee = gross * fee_frac`, `realized_pnl = gross - fee - entry_notional - entry_fee`.
   - Persists all state, fills, positions, and audit events to `Trader/state/trader.sqlite3`.
8. **Live Timeframe Switching (`POST /api/control/timeframe`):**
   - Validates against `("15m", "30m", "1h", "2h", "4h", "1d")`, persists to SQLite, clears `last_candle:*` baselines, resets cards to `waiting`, increments `_timeframe_version` so in-flight polls from the prior timeframe are discarded safely, and wakes the worker immediately.

---

## Metric Definitions & Implementation Quirks

Implemented in `calculate_trade_metrics()` ([src/backtester.py](src/backtester.py#L15-L71)) and [src/portfolio_simulator.py](src/portfolio_simulator.py):

| Metric | Formula / Behavior in Code | Key Caveat |
| :--- | :--- | :--- |
| Symbol `total_return_pct` | $100 \left[\prod_i (1 + r_i) - 1\right]$ | Isolated 100%-compounded symbol return; ignores portfolio sizing and open positions. |
| Portfolio `total_return_pct` | $100 \left(E_{\text{final}} / E_{\text{initial}} - 1\right)$ | Cumulative, not annualized; varies with date range per timeframe. |
| `win_rate_pct` | $\frac{\#\{r_i > 0\}}{N} \times 100$ | Zero-return trades are not wins. Unreliable when `N` is small. |
| `profit_factor` | $\frac{\sum_{r_i > 0} r_i}{\left|\sum_{r_i < 0} r_i\right|}$ | Return-fraction weighted, not dollar-weighted. Uses sentinel **`99.0`** when there are wins and zero losses. |
| Symbol `max_drawdown_pct` | Peak-to-trough of $\prod_i (1 + r_i)$ | Completed trades only; omits intra-trade drawdowns and initial `1.0` point. Can show `0%` even when the plotted MTM curve dips. |
| Portfolio `max_drawdown_pct` | Peak-to-trough of daily MTM equity | Daily sampling misses larger intraday swings. |
| `sharpe_ratio` / `trade_sharpe_ratio` | $\dfrac{\mu_r}{\sigma_r} \sqrt{\max\!\left(1, \frac{365}{\text{avg\_bars\_held} + 10^{-4}}\right)}$ | **Trade-level pseudo-Sharpe**, not daily-return Sharpe. Uses population `np.std` and **assumes every bar is 1 day** even on `4h`, `1h`, and `15m`. Not comparable across timeframes. |

---

## Known Limitations & Biases

The current cached summary in [results/portfolio_timeframe_summary.csv](results/portfolio_timeframe_summary.csv) illustrates large positive in-sample figures (`+314.71%` on `1d`, `+184.39%` on `4h`, `+69.15%` on `1h`, `+29.06%` on `15m`). **Do not treat those figures as achievable returns.** They are inflated by several concrete bugs/biases in the research engine:

1. **Look-ahead entry sorting (`portfolio_simulator.py` line 93):** Same-day candidate entries are sorted by their **future realized `return_pct`**. When cash or slots are scarce, the simulator effectively cherry-picks the future winners.
2. **In-sample parameter selection:** Parameters are optimized and evaluated on the exact same dataset—with 60–240 combinations per symbol, noise fitting is severe.
3. **Survivorship & look-ahead universe bias:** Today's top-50 volume-ranked active pairs are applied retroactively over the past 2 years. Coins that crashed, rugged, or were delisted are absent.
4. **Omitted open positions:** Trades still open at the end of history never enter the candidate list—hiding capital tie-up and unrealized losses (especially severe on a strategy with **no stop-loss**).
5. **Same-close fills & simplified costs:** Instant fills at `close * (1 ± 0.125%)` ignore bid-ask spreads during flash crashes (precisely when `20%–30%` dips trigger!), market impact, partial fills, and exchange lot filters.
6. **Daily collapsing of intraday data:** `4h`, `1h`, and `15m` trades are grouped by calendar date in `portfolio_simulator.py`, distorting execution order and daily drawdowns.
7. **Distorted pseudo-Sharpe ranking:** `365 / avg_bars_held` mis-annualizes intraday timeframes and can produce extreme ratios when a config has 2–3 lucky winning trades with tiny variance.
8. **No protective stop or tail-risk cap:** A coin experiencing a structural collapse (hack, depeg, regulatory delisting) triggers a BUY on the way down and holds until it somehow closes back above the MA—which may never happen.
9. **Forming candle contamination:** `run_download.py` does not strip the last incomplete bar.

---

## Roadmap: Taking This to a Real-World Trading Algorithm

See also [docs/REAL_TIME_TRADING_PLAYBOOK.md](docs/REAL_TIME_TRADING_PLAYBOOK.md) for the operational go/no-go checklist. Below are concrete engineering and quantitative upgrades tailored directly to this codebase:

### Phase 1 — Make the Research Engine Honest & Causal
1. **Remove look-ahead sorting in [src/portfolio_simulator.py](src/portfolio_simulator.py):** Rank competing same-time entries strictly using information known at bar close—for example, deepest `%` below MA, highest trailing dollar volume, or lowest realized volatility (or use equal-weight slot reservation).
2. **Bar-by-bar chronological replay:** Replace daily date grouping with true timestamp-ordered simulation at the source timeframe (`15m`/`1h`/`4h`/`1d`), and strip incomplete forming candles in `run_download.py` (mirroring `Trader/`).
3. **Include open positions:** Return open positions from `extract_symbol_trades()` (or run a true bar-by-bar portfolio state machine) and mark them to market through the final bar with an explicit end-of-test valuation.
4. **Realistic execution & costs:** Enter on the **next bar's open** (or close + stress-tested slippage of `2×–5×` normal spread during high-volatility panic bars). Model actual Binance maker/taker tiers, `minNotional`, `stepSize`, and `tickSize`.
5. **Fix performance metrics:** Compute true **portfolio daily-return Sharpe/Sortino**, Calmar ratio, exposure-adjusted return, turnover, tail drawdown duration, and compare against **equal-weight universe buy-and-hold** and cash over identical date bounds.
6. **Point-in-time universe & walk-forward validation:**
   - Freeze rules on an expanding or rolling **train window** (e.g., 180–365d), evaluate **out-of-sample** on the next unseen window (e.g., 30d), and roll forward. Reserve an untouched final holdout period.
   - Require **parameter stability across neighbors** (pick the center of a broad profitable plateau in the heatmap, not a single isolated spike!).

### Phase 2 — Strengthen the Strategy & Risk Model
1. **Add a regime / "falling knife" filter:** Pullbacks mean-revert well in bull/sideways regimes, but deep drops during broad bear trends or asset-specific failures keep falling. Test filters such as:
   - Higher-timeframe market regime (e.g., `BTC > EMA-200`, or realized volatility regime cap).
   - Minimum asset liquidity & age (exclude newly listed coins with short MAs).
   - Abnormal-crash / news circuit breaker (e.g., reject entry if candle volume is an extreme outlier or price dropped > X% in 1 bar from a potential exploit/delisting).
2. **Add hard protective exits:** Test a combination of:
   - Hard stop-loss (fixed `%` or ATR multiple) or trailing stop once in profit.
   - **Time stop** (maximum bars held) so dead capital doesn't stay trapped for months.
   - Re-evaluate **all** metrics with those exits enabled—they fundamentally reshape win rate, expectancy, and tail loss.
3. **Address correlated portfolio risk:** During crypto market crashes, *dozens* of altcoins hit `-20%` below MA on the **same candle**. Flat `10% × 10 slots` becomes a single leveraged beta bet!
   - Use **volatility-adjusted / risk-based sizing**: `qty <= risk_budget / (entry_price - stop_price)`, then cap by notional, available cash, and max gross exposure.
   - Cap total portfolio exposure during high-correlation selloffs and optionally stage entries (e.g., 2–3 scaled tranches instead of 100% on the first dip).
4. **Prevent optimizer thrashing (if using periodic re-optimization):**
   - Prefer **one robust global or sector-tier parameter set** (or shrinkage toward the cross-sectional median) over 50 independently overfit parameter sets.
   - Re-optimize on a **slower cadence** than the trading timeframe (e.g., weekly or monthly on a fixed rolling window, not every daily bar).
   - Add **minimum trade-count gates** (e.g., `>= 15–30` trades), **hysteresis** (only replace current parameters if the new set beats the old by a clear OOS margin), and **strictly apply new parameters only when a symbol is flat**.

### Phase 3 — Production-Grade Live Execution
1. **Decouple Optimizer → Config Registry → Execution Engine:** The optimizer should output **versioned, immutable JSON/YAML parameter artifacts** (with hash, train window, metrics, and approval status) that the live trader loads safely—never overwriting active files blindly.
2. **Persistent, idempotent order state machine:** Per symbol, track `FLAT → ENTRY_PENDING → OPEN → EXIT_PENDING → RECONCILING → ERROR` with deterministic `clientOrderId = hash(strategy_version, symbol, timeframe, candle_ts)` so crashes/restarts never double-order.
3. **Use WebSockets + limit/post-only orders:** Replace REST polling with Binance WebSocket closed-kline streams (with REST gap-backfill fallback). Test post-only limit entries/exits with timeouts and fallback rules to cut taker fees and slippage.
4. **Exchange reconciliation & operational safety:**
   - Periodically compare local ledger positions/balances/open orders against Binance; auto-pause new entries on mismatch.
   - Place exchange-native stop-loss orders (or OCO) so protection still exists if your bot loses power/network.
   - Implement a hard global kill switch, API-key scoping (Spot trade only, **no withdrawals**, IP allowlist), secrets manager (never committed `.env`), and alerting (Telegram/Discord/email) on errors, fills, daily loss triggers, or missed bars.
5. **Staged deployment gate:** Causal backtest → **4–8+ weeks of live paper trading** in `Trader/` (logging observed bid/ask spread vs simulated fill) → micro-capital live pilot with hard dollar loss caps → scale only after documented statistical and operational review.

---

## Setup & Command Reference

Run all commands from the repository root using Python 3 and the project virtual environment.

### Environment Setup

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**Windows PowerShell:**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

*(Dependencies: `ccxt`, `yfinance`, `pandas`, `numpy`, `matplotlib`, `seaborn`, `pyyaml`, `python-dotenv`, `truststore`, `tqdm`, `tabulate`, `pyarrow`. `truststore` enables OS-trusted TLS certificates while keeping verification on.)*

### 1. Download Historical Market Data

```bash
# Default: Binance Spot top-50 USDT pairs across 1d, 4h, 1h, 15m (Yahoo fallback enabled)
python run_download.py --all-timeframes --limit 50

# Single timeframe or custom lookback
python run_download.py --timeframe 1d --lookback 730 --limit 50

# Force provider
python run_download.py --all-timeframes --provider binance
python run_download.py --all-timeframes --provider yfinance
```

### 2. Run Per-Symbol Multi-Timeframe Optimization

```bash
# Uses grid and ranking metric from config.yaml
python run_per_symbol_optimization.py --timeframes 1d 4h 1h 15m

# Custom metric and grid override
python run_per_symbol_optimization.py --timeframes 1d 4h --metric total_return_pct --ma-types EMA SMMA --ma-periods 20 50 100 --drop-pcts 0.15 0.20 0.25
```

### 3. Run Portfolio Simulation & Dashboards

```bash
# Recommended: one independent full-universe portfolio per timeframe + uniform comparison
python run_portfolio_optimized.py --by-timeframe --timeframes 1d 4h 1h 15m

# Override capital / per-position allocation cap
python run_portfolio_optimized.py --by-timeframe --timeframes 1d --initial-capital 25000 --max-position-size 0.05

# Mixed-timeframe portfolio using each symbol's single overall-winning timeframe
python run_portfolio_optimized.py
```

### 4. Legacy Single/Uniform Research Scripts

```bash
python run_backtest.py --timeframe 1d --ma-type SMMA --ma-period 100 --drop-pct 0.25
python run_optimization.py --timeframes 1d 4h --metric portfolio_return_pct
```

### 5. Live Paper-Trading Dashboard (`Trader/`)

```bash
source .venv/bin/activate
python Trader/run_dashboard.py
```

Open **<http://127.0.0.1:8765>**. Use the segmented control (`15M`, `30M`, `1H`, `2H`, `4H`, `1D`) to switch the live execution timeframe—the selection persists in `Trader/state/trader.sqlite3` and resets the candle warmup baseline cleanly. See [Trader/README.md](Trader/README.md) for details.

### 6. Unit Tests

```bash
# Root downloader tests
python -m unittest discover -s tests -p test_data_loader.py

# Paper-trader unit tests (offline)
cd Trader && python -m unittest discover -s tests -v
```

---

## Configuration & Output Layout

### Key `config.yaml` Sections

| Section | Parameters | Notes |
| :--- | :--- | :--- |
| `data` | `exchange`, `quote_currency`, `top_n`, `timeframe`, `lookback_days`, `cache_dir`, `universe_file`, `timeframe_lookbacks` | To analyze Yahoo fallback data, set `cache_dir: "data/raw/yfinance"` in a separate config. |
| `strategy` | `ma_type`, `ma_period`, `drop_pct` | Baseline defaults for `run_backtest.py` (not the optimization grid). |
| `backtest` | `initial_capital`, `max_position_size`, `max_positions`, `commission_bps`, `slippage_bps` | Shared across optimizers and portfolio simulations. |
| `optimization` | `timeframes`, `ma_types`, `ma_periods`, `drop_pcts`, `target_metric` | `target_metric` accepts `sharpe_ratio`, `total_return_pct`, or `profit_factor`. |
| `results` | `output_dir`, `per_symbol_dir`, `figures_dir` | Relative paths resolve from the current working directory. |

### Main Output Tree

```text
data/
  top50_universe.json                              # Latest 24h-volume Binance universe snapshot
  raw/<tf>/<SYMBOL>.parquet & .csv                 # Binance Spot caches (merged by timestamp)
  raw/yfinance/<tf>/<SYMBOL>.parquet & .csv        # Separate Yahoo USD fallback caches

results/
  per_symbol_timeframe_best_parameters.csv         # 1 winner per (symbol, timeframe)
  per_symbol_best_parameters.csv & .md             # 1 overall winner per symbol
  portfolio_timeframe_summary.csv                  # Full-universe portfolio summary per tf
  figures/
    top_10_symbols_pnl_comparison.png
    per_symbol/<SYMBOL>_pnl.png                    # Overall winning timeframe chart
    per_symbol/<tf>/<SYMBOL>_pnl.png               # Timeframe-specific chart
    per_symbol/<tf>/portfolio_equity_optimized.png # 3-panel portfolio dashboard
  per_symbol_opt/
    <SYMBOL>_grid.csv & _optimal_trades.csv
    <tf>/
      <SYMBOL>_grid.csv & _optimal_trades.csv
      portfolio_daily_equity.csv
      portfolio_uniform_daily_equity.csv
      portfolio_trades.csv
      portfolio_uniform_grid.csv
```

### Further Reading

- [CONTEXT.md](CONTEXT.md) — Concise domain definitions and operating constraints
- [docs/REAL_TIME_TRADING_PLAYBOOK.md](docs/REAL_TIME_TRADING_PLAYBOOK.md) — Staged go/no-go checklist for real-time operation
- [docs/lessons.md](docs/lessons.md) — Verified engineering lessons (SQLite locking, TLS `truststore`, etc.)
- [Trader/README.md](Trader/README.md) — Local paper-only dashboard documentation
- [SimpleTest/README.md](SimpleTest/README.md) — Standalone Coinbase/CoinGecko backtest & paper runner
