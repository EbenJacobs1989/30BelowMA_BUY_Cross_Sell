# Project Context

## Purpose and Scope

This project researches cryptocurrency moving-average pullback strategies.
It downloads and caches market data, searches strategy parameters, and generates
symbol and portfolio backtest reports. It does not execute live orders.

## Domain Definitions

| Term | Definition |
| --- | --- |
| Timeframe | The duration of one market-data bar. The configured values are 1d, 4h, 1h, and 15m. |
| Drop threshold | The fractional price reduction below the moving average that permits entry. |
| Per-symbol optimum | The highest-ranked tested parameter set for one symbol. Timeframe-specific outputs select this set independently for each timeframe. |
| Uniform optimum | One parameter set applied to every symbol in a timeframe. The timeframe dashboard selects the set with the highest simulated portfolio return. |
| Portfolio equity | Cash plus the market value of allocated positions in one shared-capital simulation. |

## Domain Rules and Relationships

Entry requires price at or below MA multiplied by one minus the drop threshold.
Exit requires price above MA. Trade extraction includes commission and slippage.
Only completed candidate trades enter the portfolio simulator.
The per-symbol search prefers configurations with completed trades.
If no configuration has trades, it selects the first configuration.
A dataset must contain at least the shortest configured MA period plus 10 bars
to enter the per-symbol search. Trade extraction separately checks each period.

Each timeframe portfolio includes all symbols cached for that timeframe.
It uses one capital balance and enforces position-size and concurrent-position limits.
Symbols with no trades remain part of the universe. A no-trade portfolio stays in cash.
The dashboard requires optimized parameters for every cached symbol in its timeframe.

## Architecture

[The data loader](src/data_loader.py) writes timeframe-partitioned CSV and Parquet caches.
Research commands read the Parquet caches. Downloads request 730 days for each supported
timeframe by default. Configuration and CLI options can change this history length.
Each download fetches the requested history and merges it with cached candles by timestamp.
Downloaded values replace overlapping candles. Older cached candles remain.
The download CLI tries Yahoo Finance when Binance is unavailable. Saved symbols
provide the universe if Binance ranking retrieval fails. Yahoo fallback uses USD
crypto tickers and writes separate caches under the configured cache root's
`yfinance` directory. It does not convert USD prices to USDT or merge providers.
Yahoo rows identify their source, ticker, and quote currency. Research commands
use Yahoo only when their configured cache directory points to that separate cache.
[The strategy](src/strategy.py) generates signals and completed candidate trades.
[The per-symbol optimizer](src/per_symbol_optimizer.py) ranks parameter combinations.
[The symbol CLI](run_per_symbol_optimization.py) saves overall and timeframe-specific results.
[The portfolio CLI](run_portfolio_optimized.py) assembles portfolio runs and uniform searches.
[The portfolio simulator](src/portfolio_simulator.py) applies shared-capital accounting
and renders equity, drawdown, allocation, and position-count panels.

The separate [Trader application](Trader/README.md) polls public Binance Spot market data,
generates closed-candle signals, applies paper risk checks, and records simulated fills in
SQLite. It refreshes a CoinGecko top-50 market-cap ranking, maps assets to active Binance Spot
pairs in the configured quote currency, and keeps any open-position pair monitored after it leaves
the ranking. Its local dashboard displays market data, ranking coverage, and paper account state.
It has no live order execution path. Local API values belong in the ignored `Trader/.env` file.

## Operating Constraints

Optimization and dashboard generation use local cached data. Downloads are a separate step.
The download CLI uses operating-system trusted certificates for verified HTTPS requests.
Downloads require network access to the public Binance API.
Yahoo fallback requires network access to Yahoo Finance. Its intraday limits prevent
two-year fifteen-minute backfills. The fallback requests at most 59 days for 15m
and 729 days for 1h and 4h. Four-hour candles require four hourly observations in
each UTC group. Missing observations are not filled. Saved symbols are not a fresh
volume ranking, and Yahoo may not cover every selected Binance asset.
The symbol universe and history length can differ between timeframes.
Parameters are selected and evaluated on the same history. There is no holdout evaluation
in these commands.

The existing portfolio simulator groups entries and exits by calendar date, including
intraday data. It processes existing exits before new entries and values positions daily.
It does not preserve intraday execution order. It sorts same-day candidate entries by
their realized trade return. This uses future outcome information when capital is limited.
The reported performance is not an unbiased estimate of live trading returns.

The Trader application binds its dashboard to localhost and uses public market-data calls only.
It is a development backbone. Paper fills are estimates and do not establish executable prices
or trading performance. Do not use it to submit funded orders.

## References

- [Usage and output paths](README.md)
- [Configuration](config.yaml)
- [Engineering lessons](docs/lessons.md)