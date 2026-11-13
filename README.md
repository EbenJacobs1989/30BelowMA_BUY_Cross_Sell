# 30BelowMA_BUY_Cross_Sell

Cryptocurrency strategy research: buy a large pullback below a moving average,
sell after price recovers above that average, and compare the historical results
across symbols, parameters, and timeframes.

This is a Python command-line research project, not a live trading bot. It downloads
Binance spot candles, searches a parameter grid, and produces CSV tables and PNG charts.
The name does not impose a 30% drop rule. Entry thresholds are configurable.

> Results are in-sample backtests, not forecasts or verified trading performance.
> The portfolio simulator has known execution and look-ahead limitations.
> Read [Limitations](#limitations) before interpreting a high return or win rate.

## What The Project Answers

- Which tested MA type, period, and drop threshold rank highest for each symbol and timeframe?
- When would those settings have produced completed trades on the cached history?
- What happens when those trades compete for one portfolio's cash and position slots?
- How does that portfolio compare with one uniform parameter set and BTC buy-and-hold?

It does not establish that the selected settings will work on unseen data.
There is no walk-forward evaluation, live execution, or automatic risk-management service.
For a staged, risk-first translation of this research into a live system, see the
[real-time trading playbook](docs/REAL_TIME_TRADING_PLAYBOOK.md).
The separate [Trader backbone](Trader/README.md) provides a local dashboard and paper-only
market-data-to-signal workflow. It does not submit Binance orders.

## Strategy And Execution Rules

For closing price $C_t$, moving average $MA_t$, and drop fraction $d$:

$$\text{Enter when flat: } C_t \le MA_t(1-d)$$

$$\text{Exit when holding: } C_t > MA_t$$

For example, with MA = 100 and `drop_pct = 0.20`, entry requires a close at or below 80.
A subsequent close above the then-current MA permits exit. The MA changes on each bar.
Exit does not require a separate crossover event or a profitable trade.

| Component | Current behavior |
| --- | --- |
| Moving averages | EMA uses $\alpha=2/(N+1)$; SMMA uses $\alpha=1/N$. Both use pandas exponential smoothing with `adjust=False`. The single-backtest CLI also supports SMA. |
| Period | Measured in bars, not days. MA-200 means 200 hourly bars on `1h`, or 200 daily bars on `1d`. |
| Trade direction | Long-only. The individual-symbol extractor holds at most one position at a time; it does not add to an existing position. |
| Warmup | Trade scanning starts after the configured MA period. The extractor requires at least period + 5 bars. |
| Fill assumption | Signals use the current bar close and execute at that close with a cost adjustment, not at the next bar open. |
| Trading costs | Entry price is close multiplied by $(1+c)$; exit price is close multiplied by $(1-c)$, where $c=(\text{commission bps}+\text{slippage bps})/10000$. |
| Exit controls | No stop-loss, take-profit, or maximum holding period. A losing position can remain open until an MA exit occurs. |
| End of data | Trades without an MA exit before the history ends are omitted, not liquidated at the last close. |

The default 7.5 commission bps plus 5 slippage bps apply to each side of a trade.
One basis point is 0.01%.

## Setup After Cloning

Open a terminal in the cloned repository root, which contains
[config.yaml](config.yaml) and [requirements.txt](requirements.txt).
Use Python 3 with `venv` and `pip`. The main workflow has been run locally with
Python 3.14; the repository does not declare a tested Python-version range.

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of
`python` in subsequent commands. You do not need to change the execution policy.

The dependencies include CCXT, yfinance, pandas, NumPy, Matplotlib, PyArrow, and PyYAML.
Public market-data downloads require internet access and access to Binance from
your location. The downloader does not require an API key. Optimization and chart
generation use the local cache and do not refresh it automatically.
The downloader uses `truststore` to include operating-system trusted certificates
and keeps HTTPS certificate verification enabled. If your network returns an
`Access Denied` page, ask your network administrator to approve Binance API access.

Run all commands below from the repository root. Relative paths in configuration
resolve from the working directory, not from the configuration file's directory.

## Main Workflow

### 1. Prepare The Market Data

```bash
python run_download.py --all-timeframes --limit 50
```

The downloader selects active spot pairs with the configured quote currency,
ranked by current 24-hour quote volume. It excludes a fixed list of stable/fiat
bases and bases ending in `UP`, `DOWN`, `BEAR`, or `BULL`. These filters do not
guarantee that every selected instrument is a conventional cryptocurrency.

The current configuration requests:

| Timeframe | Candle duration | Requested history |
| --- | --- | --- |
| `1d` | 1 day | 730 days |
| `4h` | 4 hours | 730 days |
| `1h` | 1 hour | 730 days |
| `15m` | 15 minutes | 730 days |

Downloads save CSV and Parquet files under `data/raw/<timeframe>/`, with names such as
`BTC_USDT.csv` and `BTC_USDT.parquet`. Each run fetches the full requested history
and merges it with the existing cache by candle timestamp. New values replace
overlapping candles. Older cached candles remain. Optimizers still read Parquet files.
The universe snapshot is saved under `data/top50_universe.json`.
The downloader writes datasets with at least 30 candles. Failed downloads, newer
listings, and unavailable history can reduce the symbol count or date coverage.

#### Yahoo Finance Backup

The default `--provider auto` tries Binance first. If Binance symbol discovery fails,
the downloader uses the saved universe JSON, or symbol names from existing Binance
CSV or Parquet caches. It does not obtain a new top-50 volume ranking from Yahoo.
If Binance candle fetching fails or returns insufficient data, the downloader tries
Yahoo for that symbol. A Binance network error switches the remaining symbols in
that timeframe to Yahoo. Missing Yahoo tickers are skipped with a warning.

To use Yahoo directly or disable fallback:

```bash
python run_download.py --all-timeframes --provider yfinance
python run_download.py --all-timeframes --provider binance
```

Yahoo fallback maps pairs such as `BTC/USDT` to `BTC-USD`. It supports input pairs
quoted in USD or USDT. Not every Binance asset has a matching Yahoo ticker.
Yahoo prices and volume are not Binance Spot data. No USD-to-USDT conversion occurs.
The fallback saves `BTC_USD.csv` and `BTC_USD.parquet` under
`data/raw/yfinance/<timeframe>/`. Each row records the provider, Yahoo ticker,
and USD quote currency. Yahoo updates merge only with this separate cache.
Existing Binance files remain unchanged when fallback runs.

| Yahoo timeframe | Requested fallback history | Method |
| --- | --- | --- |
| `1d` | Up to 730 days by default | Daily candles |
| `1h` | Up to 729 days | Hourly candles |
| `4h` | Up to 729 days | Four-hour UTC groups of four hourly candles |
| `15m` | Up to 59 days | Fifteen-minute candles |

The hourly and fifteen-minute requests include a one-day margin inside Yahoo's
730-day and 60-day intraday limits. Incomplete four-hour groups are omitted.
Yahoo cannot backfill two years of fifteen-minute candles. Later updates retain
older cached Yahoo candles, so regular downloads can accumulate more history.

To analyze Yahoo data, set `data.cache_dir` in your configuration to
`data/raw/yfinance`. Research commands do not switch providers automatically.
Keep the downloader's cache root at `data/raw`; otherwise it writes another
`yfinance` subdirectory under the configured root. Use separate configurations
for downloading and Yahoo-based research. Do not compare USD-based Yahoo results
as if they used the same venue and quote currency as Binance USDT results.

Run the downloader regression tests from the repository root:

```bash
python -m unittest discover -s tests -p test_data_loader.py
```

For a single timeframe or a common requested lookback:

```bash
python run_download.py --timeframe 1h --lookback 90 --limit 50
python run_download.py --all-timeframes --lookback 90 --limit 50
```

Existing cached files are not removed when the selected universe changes.
The optimization commands scan cached files, not just the latest universe JSON.
Inspect the cache if the evaluated universe is larger than expected.

### 2. Optimize Each Symbol And Timeframe

```bash
python run_per_symbol_optimization.py --timeframes 1d 4h 1h 15m
```

With the current configuration, each available symbol/timeframe pair tests
2 MA types (`EMA`, `SMMA`), 6 periods (`20, 30, 50, 100, 150, 200`), and
5 drop fractions (`0.10, 0.15, 0.20, 0.25, 0.30`): 60 combinations per pair.

The search selects one winner independently for each timeframe. It also selects
one overall winner across timeframes for each symbol. The configured ranking
metric is currently `sharpe_ratio`; you can override it:

```bash
python run_per_symbol_optimization.py --timeframes 1h --metric total_return_pct
python run_per_symbol_optimization.py --timeframes 1h --ma-types EMA SMMA --ma-periods 20 50 --drop-pcts 0.10 0.20
```

Valid ranking metrics are `total_return_pct`, `sharpe_ratio`, and `profit_factor`.
Return ranking breaks ties with Sharpe; the other rankings break ties with return.
The search prefers configurations with at least one completed trade, even if all
such configurations lose money. If none has trades, it selects the first grid row.
A zero-trade winner is not evidence that the configuration is effective.

A dataset must contain at least the shortest configured period + 10 bars to enter
the search. Within the grid, periods with insufficient history yield no trades.
Review skipped datasets before running the full-universe portfolio step.

### 3. Build A Portfolio For Each Timeframe

```bash
python run_portfolio_optimized.py --by-timeframe --timeframes 1d 4h 1h 15m
```

This command requires the timeframe-specific parameter table from step 2.
It builds an independent portfolio for each timeframe across every symbol cached
for that timeframe. It stops if any cached symbol lacks optimized parameters.
Symbols with no trades remain in the universe, but do not use capital.

Each portfolio starts with its own configured capital. There is no capital sharing
between the four timeframe runs. Candidate trades compete for cash and position
slots; the portfolio is not a sum or average of the individual-symbol returns.

The command also tests the configured uniform grid on the same timeframe and
symbol universe. It selects the uniform configuration with the highest portfolio
return, regardless of the metric used in step 2. BTC buy-and-hold uses BTC data
from that timeframe when available.

The default sizing is 100,000 USDT, a 10% allocation target per new position, and
10 concurrent position slots. Entry sizing uses cash plus existing allocations
at cost, not full mark-to-market equity. Available cash can reduce an allocation.
The minimum allocation is 50 USDT. The position cap applies at entry; positions
are not continuously rebalanced to stay at 10%.

You can override capital and entry allocation:

```bash
python run_portfolio_optimized.py --by-timeframe --timeframes 1h --initial-capital 25000 --max-position-size 0.05
```

Change `backtest.max_positions` in [config.yaml](config.yaml) to change the slot limit.
The dashboard still uses daily portfolio accounting for intraday strategies.

## Where To Find Results

With the default output directory, the main workflow writes:

```text
results/
  per_symbol_timeframe_best_parameters.csv   # One winner per symbol/timeframe
  per_symbol_best_parameters.csv             # One overall winner per symbol
  per_symbol_best_parameters.md              # Overall-winner table
  portfolio_timeframe_summary.csv            # One portfolio summary per timeframe
  figures/
    per_symbol/
      BTC_USDT_pnl.png                       # Overall-winning timeframe
      <timeframe>/                          # 1d, 4h, 1h, or 15m
        BTC_USDT_pnl.png                     # Winner within this timeframe
        portfolio_equity_optimized.png        # Full-universe portfolio dashboard
    top_10_symbols_pnl_comparison.png         # Overall winners; realized returns
  per_symbol_opt/
    BTC_USDT_grid.csv                        # All tested timeframes for this symbol
    BTC_USDT_optimal_trades.csv               # Overall-winning trade log
    <timeframe>/
      BTC_USDT_grid.csv                      # This symbol/timeframe's grid
      BTC_USDT_optimal_trades.csv             # This timeframe's winning trade log
      portfolio_daily_equity.csv             # Optimized portfolio's daily values
      portfolio_uniform_daily_equity.csv     # Uniform winner's daily values
      portfolio_trades.csv                   # Executed optimized-portfolio trades
      portfolio_uniform_grid.csv             # Uniform configurations and metrics
```

The timeframe is part of the folder name. Symbol names replace `/` with `_`.
Rerunning commands overwrites matching outputs. Runs do not have unique IDs;
old files for symbols no longer evaluated can remain. Archive results separately
with the configuration, parameter table, and exact cached data when reproducibility matters.

## How To Read The Charts

### Individual-Symbol Chart

The upper panel shows closing prices, the selected MA, the discounted buy
threshold, and entry/exit markers for completed trades. Execution-marker prices
include costs, so they can differ slightly from the plotted close.

The lower panel shows the strategy's compounded equity against buy-and-hold.
It includes mark-to-market movement during completed trades and is flat between
them. It models one isolated symbol, not that symbol's contribution to a
capital-constrained portfolio. Unclosed end-of-history trades are absent.

The title's return and drawdown come from completed-trade metrics. They are not
calculated from the entire lower-panel mark-to-market curve. Therefore, a title
can show 0% maximum drawdown even when the green curve has visible declines.

### Timeframe Portfolio Dashboard

| Panel or line | Interpretation |
| --- | --- |
| Upper panel, green | Shared-capital portfolio using each symbol's selected settings for this timeframe. |
| Upper panel, blue dashed | The highest-return tested uniform configuration applied to the same symbol universe. Its settings appear in the legend. |
| Upper panel, orange dotted | BTC buy-and-hold with the same initial capital. It is not a benchmark of the entire crypto universe. |
| Upper-panel annotation | Final equity, cumulative return, win rate, and executed portfolio trade count. Return is not annualized. |
| Middle panel | Each series' percentage decline from its own running peak. Portfolio drawdown uses daily equity; BTC drawdown uses its source candles. |
| Lower panel, stacked areas | Cash reserve plus current market value of active allocated positions. Their sum is portfolio equity. |
| Lower panel, position line | Active position slots, not the size of the symbol universe or an allocation percentage. |

The number of executed portfolio trades can be lower than the sum of symbol
trades because cash or slots can prevent entries. Daily event processing can
also delay an intraday trade's portfolio exit to the next processed date.

Do not rank timeframes solely by their displayed total returns. The default runs
cover different history lengths and market regimes. Check actual start/end dates,
symbol coverage, trade count, costs, and sizing before making comparisons.

## Metric Definitions And Caveats

Definitions are implemented in [src/backtester.py](src/backtester.py) and
[src/portfolio_simulator.py](src/portfolio_simulator.py).

| Metric | What the code reports |
| --- | --- |
| Symbol `total_return_pct` | Compounded completed-trade returns: $100[\prod_i(1+r_i)-1]$. It assumes the isolated account compounds through each trade; it does not apply portfolio position sizing. |
| Portfolio `total_return_pct` | $100(E_{final}/E_{initial}-1)$ from simulated portfolio equity. It is a cumulative return over the available dates. |
| `win_rate_pct` | Percentage of completed trades with positive net return. Zero-return trades are not wins. A high percentage on two trades is weak evidence. |
| `profit_factor` | Sum of positive trade-return fractions divided by the absolute sum of negative fractions. It is not dollar-weighted portfolio profit factor. With wins and no losses, the code reports the sentinel `99.0`, not a measured ratio of 99 or infinity. |
| Symbol `max_drawdown_pct` | Drawdown of the compounded completed-trade equity sequence. It omits intra-trade losses and does not insert an initial equity point before the first trade. |
| Portfolio `max_drawdown_pct` | Maximum decline from the running peak of daily mark-to-market equity. Intraday drawdowns can be larger. |
| `sharpe_ratio` / `trade_sharpe_ratio` | Trade-level pseudo-Sharpe: mean net trade return divided by population standard deviation, scaled by $\sqrt{\max(1,365/(\text{average bars held}+0.0001))}$. It is not a conventional daily-return Sharpe. The scaling treats bars as days even on intraday timeframes; cross-timeframe values are not consistently annualized. |
| `avg_bars_held` | Mean completed-trade duration in source bars. Multiply by candle duration to interpret elapsed time. |

Sharpe is zero when there is only one trade or no return variation. Very small
variation across a few winning trades can produce extremely large values.
Do not treat a large pseudo-Sharpe, 100% win rate, or `99.0` profit factor as proof
of robustness. Inspect the trade log and full parameter grid, not just the winner.

## Limitations

These are existing model limitations, not behaviors corrected by generating the charts.

- **In-sample selection:** the same history selects and evaluates parameters. More tested combinations increase the opportunity to fit noise. No holdout or walk-forward performance is reported.
- **Look-ahead in portfolio entry priority:** the daily simulator sorts same-day candidate entries by their eventual realized return. That outcome is unknown at entry time and can inflate results when cash or slots are limited.
- **Completed-trade-only proposals:** positions still open at the end of history never enter the candidate list. Their cash usage and unrealized gains or losses are omitted from the backtest.
- **Daily intraday accounting:** the dashboard simulator groups trades by calendar date, processes existing exits before new entries, and values positions once per date. It does not preserve intraday event order, including same-day entry/exit timing.
- **Universe selection bias:** today's volume-ranked active markets are applied retrospectively. The project does not reconstruct the tradable universe at each historical date or account fully for delistings.
- **Simplified execution:** same-close fills and fixed costs do not model spreads, order-book liquidity, partial fills, market impact, or exchange order restrictions. The last downloaded candle can still be incomplete.
- **Data quality and alignment:** history can differ by symbol. Download errors can leave partial or stale data. Missing daily valuation prices fall back to a position's entry price in the portfolio simulator.
- **Benchmark differences:** BTC starts at its first available candle; portfolio dates span the loaded symbol data. These ranges can differ. The BTC curve has no equivalent transaction-cost deduction, and its drawdown sampling can be finer than the portfolio's.
- **No automatic loss limit:** the exit rule can leave capital exposed to a prolonged decline. A low reported completed-trade drawdown does not establish low risk.

Before using this research to support a trading decision, validate data coverage,
remove future-information dependencies, handle all open positions, use chronological
execution at the source timeframe, and evaluate fixed rules on unseen history.

## Other Entry Points

The following tools remain available, but are separate from the main timeframe workflow.

| Script | Purpose and distinction |
| --- | --- |
| [run_backtest.py](run_backtest.py) | Tests one fixed parameter set. Uses the older event-based `Backtester`; open allocations stay valued at cost in its portfolio equity checkpoints. Can download data if its cache is empty. |
| [run_optimization.py](run_optimization.py) | Searches uniform configurations using the older `Backtester`. Writes a global optimization grid and heatmap. Its portfolio drawdowns are not the daily mark-to-market dashboard drawdowns. |
| [run_portfolio_optimized.py](run_portfolio_optimized.py), without `--by-timeframe` | Combines each symbol's overall-winning timeframe in one mixed-timeframe portfolio. Uses the saved global grid, or a fallback configuration, for comparison. This is not a separate full-universe portfolio per timeframe. |
| [generate_full_report.py](generate_full_report.py), [generate_timeframe_report.py](generate_timeframe_report.py), [generate_timeframe_specific_reports.py](generate_timeframe_specific_reports.py) | Supplementary report-generation scripts with their own file/path assumptions. They are not required for the CSV and PNG workflow above. |

Examples:

```bash
python run_backtest.py --timeframe 1d --ma-type SMMA --ma-period 100 --drop-pct 0.25
python run_optimization.py --timeframes 1d 4h --metric portfolio_return_pct
```

Do not expect the older portfolio engine and the daily dashboard engine to produce
identical returns or drawdowns. Their accounting and trade-processing rules differ.

## Configuration And Source Guide

Edit [config.yaml](config.yaml) before a run. CLI overrides apply to that command
only; they do not update the saved configuration.

| Configuration section | Controls |
| --- | --- |
| `data` | Quote currency, universe size, cache paths, default timeframe, and per-timeframe download lookbacks. The current downloader constructs a Binance spot exchange. |
| `strategy` | Fixed defaults for the single-backtest command, not the optimization grid. |
| `optimization` | MA types, periods, drop fractions, requested timeframes, and ranking metric. The timeframe portfolio's uniform search always selects by portfolio return. |
| `backtest` | Capital, entry allocation fraction, maximum position slots, commission, and slippage. |
| `results` | Output paths. The main timeframe workflow builds chart paths under `results.output_dir/figures/per_symbol`. |

Use `--config path/to/config.yaml` to select another configuration. Keep working-directory
path resolution in mind. Use each CLI's `--help` to see its supported overrides.

| Source | Responsibility |
| --- | --- |
| [src/data_loader.py](src/data_loader.py) | Universe discovery, candle downloads, and Parquet cache loading. |
| [src/indicators.py](src/indicators.py) | Moving-average calculations. |
| [src/strategy.py](src/strategy.py) | Signals and stateful completed-trade extraction. |
| [src/per_symbol_optimizer.py](src/per_symbol_optimizer.py) | Per-symbol grid ranking and two-panel charts. |
| [src/portfolio_simulator.py](src/portfolio_simulator.py) | Daily shared-capital portfolio accounting and three-panel dashboards. |
| [src/backtester.py](src/backtester.py), [src/optimizer.py](src/optimizer.py), [src/reporter.py](src/reporter.py) | Trade metrics and the older fixed/uniform backtest and reporting workflow. |

See [CONTEXT.md](CONTEXT.md) for the current domain and architecture summary,
and [docs/lessons.md](docs/lessons.md) for verified engineering lessons.

## Troubleshooting And Result Checks

- **Imports or Parquet support fail:** confirm the active interpreter is the virtual environment and reinstall [requirements.txt](requirements.txt) with that interpreter's `python -m pip`.
- **No market data:** confirm the requested timeframe folders contain readable Parquet files. Rerun the explicit download step and inspect warnings; a cached file does not establish that its contents are current or complete.
- **Missing optimized parameters:** run symbol optimization for the same timeframes and unchanged cache before building portfolios. Short-history datasets can need a smaller minimum MA period, for example `--ma-periods 20 30`.
- **Unexpected or missing symbol charts:** compare cached symbols with the timeframe-specific parameter table and folder contents. A prior run's PNG can remain after a symbol is skipped on a later run.
- **Blank trade CSV or flat curve:** no completed trades is a valid outcome. Some zero-trade CSVs contain no columns. Use the parameter table's trade count to distinguish this from a failed run.
- **Different results after a rerun:** check changed data, universe membership, parameters, ranking metric, costs, capital, and history dates. No fixed return or symbol count is guaranteed.

For each completed portfolio run, check the symbol count against the cache, final
equity against the last daily-equity CSV row, and position counts against the configured
slot limit. Review drawdown and trade logs together. Generating a PNG successfully
does not validate the trading model.

