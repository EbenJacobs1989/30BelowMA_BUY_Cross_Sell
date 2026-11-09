#!/usr/bin/env python3
"""
Generate separate PDF reports for each timeframe (1d, 4h, 1h, 15m).
Each report contains:
- Per‑symbol best‑parameter table (filtered by timeframe)
- Top‑10 symbols by total return (bar chart)
- Portfolio equity chart for that timeframe (optimized portfolio vs global vs BTC)
- Sharpe heat‑map (symbols vs Sharpe for the timeframe)
- Drawdown heat‑map (max drawdown per symbol for the timeframe)
- Return correlation matrix for the timeframe

All assets are saved under results/trader_report/ with filenames
report_<timeframe>.pdf (e.g., report_1d.pdf).
"""

import os
import glob
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

# Optional seaborn for nicer heatmaps
try:
    import seaborn as sns
    _SEABORN = True
except Exception:
    _SEABORN = False

PROJECT_ROOT = os.path.dirname(__file__)
RESULTS_DIR = os.path.join(PROJECT_ROOT, "results")
REPORT_DIR = os.path.join(RESULTS_DIR, "trader_report")
os.makedirs(REPORT_DIR, exist_ok=True)

# Configuration
TIMEFRAMES = ["1d", "4h", "1h", "15m"]
# The best‑parameter CSV is stored under the trader_report directory
BEST_PARAMS_CSV = os.path.join(REPORT_DIR, "per_symbol_best_parameters.csv")
GLOBAL_GRID_CSV = os.path.join(RESULTS_DIR, "optimization_grid.csv")
FIGURES_SUBDIR = os.path.join(RESULTS_DIR, "figures")
PER_SYMBOL_OPT_DIR = os.path.join(REPORT_DIR, "..", "per_symbol_opt")

# Helper to add a figure to the PDF with an optional title
def add_fig(pdf, fig, title=None):
    if title:
        fig.suptitle(title, fontsize=14, fontweight="bold")
    pdf.savefig(fig, bbox_inches="tight")
    plt.close(fig)

# Load configuration for portfolio simulation (same as run_portfolio_optimized.py)
import yaml, logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

config_path = os.path.join(os.path.dirname(__file__), "config.yaml")
with open(config_path, "r") as f:
    CONFIG = yaml.safe_load(f)

INITIAL_CAPITAL = CONFIG.get("backtest", {}).get("initial_capital", 100_000.0)
MAX_POSITION_SIZE = CONFIG.get("backtest", {}).get("max_position_size", 0.10)
MAX_POSITIONS = CONFIG.get("backtest", {}).get("max_positions", 10)
COMMISSION_BPS = CONFIG.get("backtest", {}).get("commission_bps", 7.5)
SLIPPAGE_BPS = CONFIG.get("backtest", {}).get("slippage_bps", 5.0)
CACHE_DIR = CONFIG.get("data", {}).get("cache_dir", os.path.join("data", "raw"))

# Import functions from the codebase
from src.portfolio_simulator import (
    run_multi_asset_portfolio,
    calculate_btc_benchmark,
    plot_optimized_portfolio_dashboard,
)
from src.data_loader import load_all_timeframes_data, load_cached_data

def generate_report_for_timeframe(tf: str):
    logger.info(f"Generating report for timeframe {tf}")
    pdf_path = os.path.join(REPORT_DIR, f"report_{tf}.pdf")

    with PdfPages(pdf_path) as pdf:
                # ------------------------------------------------------------
        # 1. Per‑symbol best‑parameter table (filtered)
        # ------------------------------------------------------------
        if os.path.exists(BEST_PARAMS_CSV):
            df = pd.read_csv(BEST_PARAMS_CSV)
        else:
            logger.warning("Best‑parameter CSV not found")
            df = pd.DataFrame()
        df_tf = df[df["timeframe"] == tf]
        if not df_tf.empty:
            display_cols = [
                "symbol",
                "timeframe",
                "ma_type",
                "ma_period",
                "drop_pct",
                "total_trades",
                "win_rate_pct",
                "profit_factor",
                "total_return_pct",
                "max_drawdown_pct",
                "sharpe_ratio",
            ]
            df_display = df_tf[display_cols].copy()
            fig, ax = plt.subplots(figsize=(12, max(2, len(df_display) * 0.2)))
            ax.axis("off")
            tbl = ax.table(
                cellText=df_display.values,
                colLabels=df_display.columns,
                cellLoc="center",
                loc="center",
            )
            tbl.auto_set_font_size(False)
            tbl.set_fontsize(8)
            tbl.scale(1, 1.5)
            add_fig(pdf, fig, title=f"Per‑Symbol Best Parameters – {tf}")
        else:
            logger.warning(f"No per‑symbol best‑parameter data for timeframe {tf}")

        # ------------------------------------------------------------
        # 2. Top‑10 symbols by total return (bar chart)
        # ------------------------------------------------------------
        if not df_tf.empty:
            top10 = df_tf.nlargest(10, "total_return_pct")
            fig, ax = plt.subplots(figsize=(10, 6))
            ax.barh(top10["symbol"], top10["total_return_pct"], color="skyblue")
            ax.set_xlabel("Total Return %")
            ax.set_title(f"Top‑10 Symbols – {tf}")
            ax.invert_yaxis()
            add_fig(pdf, fig)
        else:
            logger.warning(f"No data for top‑10 chart for timeframe {tf}")

        # ------------------------------------------------------------
        # 3. Portfolio equity chart for this timeframe
        # ------------------------------------------------------------
        # Load per‑symbol configs limited to this timeframe
        per_symbol_df = pd.read_csv(BEST_PARAMS_CSV)
        per_symbol_tf = per_symbol_df[per_symbol_df["timeframe"] == tf]
        if per_symbol_tf.empty:
            logger.warning(f"No per‑symbol configs for timeframe {tf}")
        else:
            # Build config dict
            per_symbol_configs = per_symbol_tf.set_index("symbol").to_dict("index")
            # Load required market data
            distinct_tfs = list({cfg.get("timeframe", tf) for cfg in per_symbol_configs.values()})
            all_tf_data = load_all_timeframes_data(cache_dir=CACHE_DIR, timeframes=distinct_tfs)
            # Assemble per‑symbol data matching each config's timeframe
            per_symbol_data = {}
            for sym, cfg in per_symbol_configs.items():
                cfg_tf = cfg.get("timeframe", tf)
                if cfg_tf in all_tf_data and sym in all_tf_data[cfg_tf]:
                    per_symbol_data[sym] = all_tf_data[cfg_tf][sym]
                elif "1d" in all_tf_data and sym in all_tf_data["1d"]:
                    per_symbol_data[sym] = all_tf_data["1d"][sym]
            # Global uniform config – use same logic as run_portfolio_optimized (pick best from grid)
            global_cfg = {"timeframe": tf, "ma_type": "EMA", "ma_period": 20, "drop_pct": 0.30}
            if os.path.exists(GLOBAL_GRID_CSV):
                grid_df = pd.read_csv(GLOBAL_GRID_CSV)
                if not grid_df.empty:
                    best_row = grid_df.sort_values(by="portfolio_return_pct", ascending=False).iloc[0]
                    global_cfg = {
                        "timeframe": str(best_row.get("timeframe", tf)),
                        "ma_type": str(best_row["ma_type"]),
                        "ma_period": int(best_row["ma_period"]),
                        "drop_pct": float(best_row["drop_pct"]),
                    }
            # Load global data for its timeframe
            global_data = load_cached_data(cache_dir=CACHE_DIR, timeframe=global_cfg["timeframe"])
            if not global_data:
                # fallback to 1d data if missing
                global_data = load_cached_data(cache_dir=CACHE_DIR, timeframe="1d")
            global_configs = {sym: global_cfg for sym in global_data.keys()}

            # Run simulations
            per_res = run_multi_asset_portfolio(
                data_dict=per_symbol_data,
                symbol_configs=per_symbol_configs,
                initial_capital=INITIAL_CAPITAL,
                max_position_size=MAX_POSITION_SIZE,
                max_positions=MAX_POSITIONS,
                commission_bps=COMMISSION_BPS,
                slippage_bps=SLIPPAGE_BPS,
            )
            global_res = run_multi_asset_portfolio(
                data_dict=global_data,
                symbol_configs=global_configs,
                initial_capital=INITIAL_CAPITAL,
                max_position_size=MAX_POSITION_SIZE,
                max_positions=MAX_POSITIONS,
                commission_bps=COMMISSION_BPS,
                slippage_bps=SLIPPAGE_BPS,
            )
            # Benchmark BTC – try to pull BTC from per‑symbol data first
            btc_df = per_symbol_data.get("BTC/USDT") or global_data.get("BTC/USDT")
            benchmark_df = None
            if btc_df is not None:
                benchmark_df = calculate_btc_benchmark(btc_df, initial_capital=INITIAL_CAPITAL)
            # Plot dashboard directly to PDF (no intermediate file)
            fig, ax = plt.subplots(figsize=(10, 6))
            # Plot dashboard directly to PDF (no intermediate file)
            fig, ax = plt.subplots(figsize=(10, 6))
            # Plot per‑symbol equity curve
            per_daily = per_res.get("daily_df")
            if per_daily is not None and not per_daily.empty:
                if "portfolio_equity" in per_daily.columns:
                    per_eq_series = per_daily["portfolio_equity"]
                else:
                    # fallback to first numeric column
                    per_eq_series = per_daily.select_dtypes(include=["number"]).iloc[:, 0]
                per_eq_series.plot(ax=ax, label="Per‑Symbol Optimized")
            # Plot global equity curve
            global_daily = global_res.get("daily_df")
            if global_daily is not None and not global_daily.empty:
                if "portfolio_equity" in global_daily.columns:
                    global_eq_series = global_daily["portfolio_equity"]
                else:
                    global_eq_series = global_daily.select_dtypes(include=["number"]).iloc[:, 0]
                global_eq_series.plot(ax=ax, label="Global Uniform")
            # Plot BTC benchmark if available
            if benchmark_df is not None:
                benchmark_df["btc_equity"].plot(ax=ax, label="BTC Buy & Hold")
            ax.set_title(f"Portfolio Equity Comparison – {tf}")
            ax.set_xlabel("Date")
            ax.set_ylabel("Equity (USDT)")
            ax.legend()
            add_fig(pdf, fig)

        # ------------------------------------------------------------
        # 4. Sharpe heat‑map (symbol vs Sharpe for this timeframe)
        # ------------------------------------------------------------
        if not df_tf.empty:
            sharpe_df = df_tf.pivot(index="symbol", columns="timeframe", values="sharpe_ratio")
            # After pivot, only one column (the timeframe) – we can plot a simple bar chart
            fig, ax = plt.subplots(figsize=(12, max(6, len(sharpe_df) * 0.25)))
            if _SEABORN:
                sns.barplot(x=sharpe_df.index, y=sharpe_df[tf].values, ax=ax, palette="viridis")
                ax.set_xticklabels(ax.get_xticklabels(), rotation=90)
            else:
                ax.bar(sharpe_df.index, sharpe_df[tf].values, color="orange")
                ax.set_xticks(range(len(sharpe_df)))
                ax.set_xticklabels(sharpe_df.index, rotation=90, ha="right")
            ax.set_ylabel("Sharpe Ratio")
            ax.set_title(f"Sharpe Ratio – {tf}")
            add_fig(pdf, fig)
        else:
            logger.warning(f"No Sharpe data for timeframe {tf}")

        # ------------------------------------------------------------
        # 5. Drawdown heat‑map (max drawdown per symbol for this timeframe)
        # ------------------------------------------------------------
        records = []
        grid_files = glob.glob(os.path.join(PER_SYMBOL_OPT_DIR, "*_grid.csv"))
        for path in grid_files:
            symbol = os.path.basename(path).replace("_grid.csv", "")
            try:
                df_grid = pd.read_csv(path)
            except Exception:
                continue
            if "timeframe" not in df_grid.columns or "max_drawdown_pct" not in df_grid.columns:
                continue
            df_tf_grid = df_grid[df_grid["timeframe"] == tf]
            if df_tf_grid.empty:
                continue
            best = df_tf_grid.loc[df_tf_grid["max_drawdown_pct"].idxmin()]
            records.append({"symbol": symbol, "max_drawdown_pct": best["max_drawdown_pct"]})
        if records:
            dd_df = pd.DataFrame.from_records(records)
            dd_df = dd_df.set_index("symbol")
            fig, ax = plt.subplots(figsize=(10, max(6, len(dd_df) * 0.25)))
            if _SEABORN:
                sns.heatmap(dd_df, cmap="YlOrRd", annot=True, fmt=".2f", linewidths=0.5, ax=ax)
            else:
                im = ax.imshow(dd_df, aspect="auto", cmap="YlOrRd", interpolation="nearest")
                plt.colorbar(im, ax=ax, label="Max Drawdown %")
                ax.set_yticks(range(len(dd_df)))
                ax.set_yticklabels(dd_df.index)
                ax.set_xticks([0])
                ax.set_xticklabels(["Drawdown %"])
                for i in range(dd_df.shape[0]):
                    val = dd_df.iloc[i, 0]
                    ax.text(0, i, f"{val:.2f}" if not pd.isna(val) else "-", ha="center", va="center", color="black")
            add_fig(pdf, fig, title=f"Max Drawdown % – {tf}")
        else:
            logger.warning(f"No drawdown records for timeframe {tf}")

        # ------------------------------------------------------------
        # 6. Return correlation matrix for this timeframe
        # ------------------------------------------------------------
        all_tf_data = load_all_timeframes_data(cache_dir=CACHE_DIR, timeframes=[tf])
        tf_data = all_tf_data.get(tf, {})
        returns = {}
        for sym, df_sym in tf_data.items():
            if "close" in df_sym.columns:
                df = df_sym.copy()
                if not isinstance(df.index, pd.DatetimeIndex):
                    df.index = pd.to_datetime(df["timestamp"], errors="coerce")
                df = df.sort_index()
                returns[sym] = df["close"].pct_change().dropna()
        if returns:
            ret_df = pd.DataFrame(returns)
            corr = ret_df.corr()
            fig, ax = plt.subplots(figsize=(12, 10))
            if _SEABORN:
                sns.heatmap(corr, cmap="coolwarm", annot=True, fmt=".2f", linewidths=0.5, ax=ax)
            else:
                im = ax.imshow(corr, cmap="coolwarm", interpolation="nearest")
                plt.colorbar(im, ax=ax, label="Correlation")
                ax.set_xticks(range(len(corr.columns)))
                ax.set_xticklabels(corr.columns, rotation=90)
                ax.set_yticks(range(len(corr.index)))
                ax.set_yticklabels(corr.index)
                for i in range(corr.shape[0]):
                    for j in range(corr.shape[1]):
                        val = corr.iloc[i, j]
                        ax.text(j, i, f"{val:.2f}", ha="center", va="center", color="black")
            add_fig(pdf, fig, title=f"Return Correlation Matrix – {tf}")
        else:
            logger.warning(f"No return data for correlation matrix for timeframe {tf}")

    logger.info(f"Generated PDF report: {pdf_path}")

def main():
    for tf in TIMEFRAMES:
        generate_report_for_timeframe(tf)

if __name__ == "__main__":
    main()
