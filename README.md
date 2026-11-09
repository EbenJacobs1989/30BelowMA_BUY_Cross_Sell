# 30BelowMA_BUY_Cross_Sell — Quantitative Trading & Backtesting System

A research-grade multi-asset algorithmic trading strategy and optimization engine designed for cryptocurrency markets.

---

## 📌 Strategy Overview

The strategy identifies extreme oversold pullbacks relative to a moving average, accumulating assets when price drops significantly below the trend baseline, and exiting strictly when price recovers and crosses back above the moving average.

### Core Trading Rules

1. **Indicator Selection**:
   - **Exponential Moving Average (`EMA`)**: Weighted toward recent price action ($\alpha = \frac{2}{N + 1}$).
   - **Smoothed Moving Average (`SMMA` / Wilder's RMA)**: Heavy smoothing filtering out flash wicks ($\alpha = \frac{1}{N}$).
   - Configurable period $N$.
2. **Buy Entry Condition**:
   $$\text{Price}_t \le MA_t \cdot (1 - \text{drop\_pct})$$
   *(Default: Price drops 20% below the moving average).*
3. **Sell Exit Condition**:
   $$\text{Price}_t > MA_t$$
   *(Once bought, an asset is **only** allowed to be sold when the price moves back above the moving average).*
4. **Position Sizing & Cash Management**:
   - `max_position_size`: Sets the maximum allocation per asset (e.g. 10% of portfolio equity).
   - Independent of the indicator optimization strategy to prevent curve-fitting capital sizing.

---

## 🗂️ Project Structure

```text
30BelowMA_BUY_Cross_Sell/
├── config.yaml                 # Master configuration (timeframe, defaults, parameters)
├── requirements.txt            # Python dependencies (ccxt, pandas, matplotlib, etc.)
├── README.md                   # Complete documentation
│
├── data/
│   ├── raw/                    # Local Parquet cache for Top 50 cryptos
│   └── top50_universe.json     # Metadata and volume ranking for the universe
│
├── src/
│   ├── indicators.py           # Vectorized EMA and SMMA implementations
│   ├── data_loader.py          # Auto-discovery & pagination of Binance OHLCV data
│   ├── strategy.py             # Signal generation & stateful trade tracking
│   ├── backtester.py           # Per-symbol & multi-asset portfolio simulation
│   ├── optimizer.py            # Grid search engine across MA type, period, and drop %
│   └── reporter.py             # ASCII performance tables & chart generation
│
├── results/
│   ├── per_symbol/             # Individual trade logs per crypto (<SYMBOL>_trades.csv)
│   ├── overall_performance.csv # Cross-asset benchmark table comparing all 50 cryptos
│   ├── optimization_grid.csv   # Complete parameter scan results
│   └── figures/                # Portfolio equity curves, drawdowns, and heatmaps
│
├── run_download.py             # CLI: Download / update top 50 historical data
├── run_backtest.py             # CLI: Run backtest with specified or default parameters
└── run_optimization.py         # CLI: Run grid search across parameters
```

---

## 🚀 Quickstart Guide

### 1. Environment Setup

Activate the project's virtual environment:

```bash
cd /Users/ebenjacobs/PycharmProjects/EA_Dev/30BelowMA_BUY_Cross_Sell
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Download Historical Data

Download the Top 50 USDT spot pairs from Binance (excluding stablecoins and leveraged tokens):

```bash
python run_download.py --limit 50 --timeframe 1d --lookback 730
```

### 3. Run a Single Backtest

Run the backtest with custom or default settings:

```bash
# Default (EMA-50, 20% drop, 10% max position size)
python run_backtest.py

# Custom parameters: SMMA-100, 25% drop, 15% max position size
python run_backtest.py --ma-type SMMA --ma-period 100 --drop-pct 0.25 --max-position-size 0.15
```

Outputs generated:
- Individual trade logs: `results/per_symbol/<symbol>_trades.csv`
- Universe performance table: `results/overall_performance.csv`
- Visualizations: `results/figures/portfolio_equity.png` and `results/figures/symbol_returns.png`

### 4. Run Parameter Optimization

Scan across MA types (`EMA`, `SMMA`), periods (`20, 30, 50, 100, 150, 200`), and drop thresholds (`10%, 15%, 20%, 25%, 30%`):

```bash
python run_optimization.py --metric sharpe_ratio
```

Outputs generated:
- Optimization matrix: `results/optimization_grid.csv`
- Parameter heatmap: `results/figures/optimization_heatmap.png`

---

## 📊 Performance Metrics Computed

- **Total Return (%)** & **Net Profit ($)**
- **Win Rate (%)** & **Profit Factor**
- **Maximum Drawdown (MDD %)** & **Underwater Curve**
- **Annualized Sharpe Ratio**
- **Average Trade Duration (Bars/Days)**

