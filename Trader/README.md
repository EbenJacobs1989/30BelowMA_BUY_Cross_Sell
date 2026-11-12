# Trader Backbone

This application polls public Binance Spot candles, calculates the project EMA pullback signal,
applies paper risk checks, and records simulated fills and positions in SQLite. The dashboard
binds to `127.0.0.1`. The application has no authenticated exchange client and no live order
submission path.

The monitored universe comes from CoinGecko's market-cap ranking. The worker refreshes the top
50 every 15 minutes, then maps assets to active Binance Spot pairs quoted in USDT. The dashboard
shows every ranked asset, its mapped pair status, and unmatched assets. New paper entries require
a successful current ranking and a fresh Binance ticker. If a held pair leaves the top 50, the
worker continues to fetch it and display it until its paper position closes.

Paper fills use a public ticker price with configured fee and slippage estimates. They are not
exchange fills. The default strategy has no stop-loss. Treat the displayed positions and
performance as software-development output, not as evidence of strategy performance.

## Run

From this directory, install the parent project's requirements if needed, then start the app:

```powershell
python -m pip install -r ..\requirements.txt
python run_dashboard.py
```

Open <http://127.0.0.1:8765>. The dashboard stays available if Binance is unreachable; market
data then shows a connection error until the next successful poll.

Edit [config/paper.yaml](config/paper.yaml) to change the quote currency, ranking refresh rate,
timeframe, strategy, or paper limits. The initial paper quote balance is applied only when the
local SQLite database is first created. Runtime data is stored in `state/trader.sqlite3` and is
excluded from version control.

Local credentials belong in `.env`, which is ignored by Git. `.env.example` lists supported
variable names. The current public-data workflow does not use Binance credentials. A CoinGecko
demo API key can be set as `COINGECKO_API_KEY` to raise market-data API limits. Do not commit
`.env` or paste secret values into logs or issue reports.

The first successful poll loads indicator history and establishes a baseline. It does not replay
old signals into paper orders. The worker processes a newly closed candle once. If it detects a
candle gap, it advances its baseline without placing a stale paper order.

## Current Flow

`Public Binance candles -> validation -> finalized candle -> EMA signal -> paper risk gate -> paper broker -> SQLite ledger -> dashboard`

The dashboard pause control blocks new paper entries. Signal exits remain enabled. The risk layer
also checks paper cash, maximum position count, maximum gross exposure, and the daily loss limit.
These are development defaults, not recommended live account limits.

## Tests

Run the isolated unit tests without network access:

```powershell
python -m unittest discover -s tests -v
```

There is no live-trading mode. Any future order adapter requires a separate design, approval, and
validation process. Do not add Binance credentials to this folder or enable funded order calls.