# SimpleTest: Spot Moving-Average Pullback

This runner has historical backtest and continuous paper modes. It cannot place
exchange orders. See [CONTEXT.md](CONTEXT.md) for the strategy rules.

## Run

Open PowerShell in this folder. The examples use the parent project's Python
environment. The runner also works with Python 3.10 or later on its own. If the
environment has `truststore`, the runner uses the operating system's trust store.
It always verifies HTTPS certificates.

```powershell
# Offline tests
& ..\.venv\Scripts\python.exe -m unittest -v

# Historical backtest (exclusive UTC end date)
& ..\.venv\Scripts\python.exe run_strategy.py backtest --start 2026-09-01 --end 2026-11-01 --interval 1h --ma EMA --period 50 --drop-pct 20

# One paper poll to check data access and write a status report
& ..\.venv\Scripts\python.exe run_strategy.py paper --once

# Continuous paper simulation; stop with Ctrl+C
& ..\.venv\Scripts\python.exe run_strategy.py paper --interval 1h --ma EMA --period 50 --drop-pct 20
```

The public feeds require network access to Coinbase Exchange and CoinGecko.
Set the optional `COINGECKO_API_KEY` environment variable to a CoinGecko demo API
key if needed for rate limits. No Coinbase credentials are used.

Use `backtest --help` or `paper --help` for all options. `--drop-pct 20` means
20% below the MA, not a 20% fall from the previous price. Position size, maximum
positions, starting cash, fees, and slippage are configurable. The fees and
slippage are test assumptions, not exchange rates. Run one paper process for each
state database. Use a new `--db` and `--out` when testing different paper settings.

## Results

Open `results\backtest\index.html` or `results\paper\index.html`. Use `--out`
to keep separate reports. The paper runner saves each completed poll in
`state\paper.sqlite3` and exports reports about every five minutes. Run `paper --once`
with the same settings after you stop the continuous runner to poll once and
export the latest results.

| Output | Contents |
| --- | --- |
| `summary.json`, `index.html` | Run settings, equity and drawdown charts, returns, win rate, profit factor, holding time, fees, and simulated slippage. |
| `equity.csv`, `monthly.csv` | Cash, marked portfolio equity, exposure, drawdown, and calendar-month returns. |
| `trades.csv`, `open_positions.csv` | Completed trades, exit reasons, cost estimates, and marks for positions still open. |
| `per_symbol.csv`, `events.csv` | Per-symbol results, signals, skipped entries, and ranking changes. |
| `coverage.csv`, `universe.json` | Data coverage, feed errors, ranking snapshot, and current exit-only pairs. |

**Backtests use today's eligible universe for the whole test.** They can omit assets
that were eligible in the past and include newer assets with little or no history
in the test window. Results are survivorship-biased. A missing price is not proof
that the market did not trade. Check the coverage report before comparing runs.
Paper checks are polled; a price can move above and back below the MA between polls.
