#!/usr/bin/env python3
"""
CLI Script: Per-Symbol Strategy Optimization & PnL Visualizer
Optimizes parameters independently for each crypto in the universe,
including timeframe (1d, 4h, 1h, 15m), MA type, period, and drop percentage.
Generates individual PnL charts with entry/exit execution markers and compiles a master comparison table.
"""

import os
import argparse
import yaml
import logging
import numpy as np
import pandas as pd
from tqdm import tqdm
try:
    from tabulate import tabulate
except ImportError:
    def tabulate(data, headers='keys', tablefmt='simple', showindex=False):
        # Simple fallback: produce a basic string table
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            rows = [list(data.values())]
        else:
            rows = list(data)
        # Use pandas for pretty printing if available
        try:
            import pandas as pd
            df = pd.DataFrame(rows)
            if isinstance(headers, list):
                df.columns = headers
            return df.to_string(index=showindex)
        except Exception:
            return str(rows)

import matplotlib.pyplot as plt

from src.data_loader import (
    load_cached_data,
    load_all_timeframes_data,
    download_all_top_symbols,
    get_top_50_symbols,
    get_binance_exchange,
    SUPPORTED_TIMEFRAMES
)
from src.strategy import extract_symbol_trades
from src.per_symbol_optimizer import optimize_single_symbol, plot_single_symbol_pnl

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Run Per-Symbol Optimization across timeframes and generate PnL charts.")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--timeframes", nargs="+", default=None, help="Timeframes to scan (e.g. 1d 4h 1h 15m)")
    parser.add_argument("--ma-types", nargs="+", default=None, help="MA types to test (EMA, SMMA)")
    parser.add_argument("--ma-periods", nargs="+", type=int, default=None, help="Lookback periods")
    parser.add_argument("--drop-pcts", nargs="+", type=float, default=None, help="Drop thresholds")
    parser.add_argument("--metric", type=str, default=None, choices=["total_return_pct", "sharpe_ratio", "profit_factor"], help="Ranking metric")
    args = parser.parse_args()

    with open(args.config, "r") as f:
        config = yaml.safe_load(f)

    timeframes = args.timeframes or config.get("optimization", {}).get("timeframes", ["1d", "4h"])
    ma_types = args.ma_types or config.get("optimization", {}).get("ma_types", ["EMA", "SMMA"])
    ma_periods = args.ma_periods or config.get("optimization", {}).get("ma_periods", [20, 30, 50, 100, 150, 200])
    drop_pcts = args.drop_pcts or config.get("optimization", {}).get("drop_pcts", [0.10, 0.15, 0.20, 0.25, 0.30])
    ranking_metric = args.metric or config.get("optimization", {}).get("target_metric", "total_return_pct")

    cache_dir = config["data"].get("cache_dir", "data/raw")
    output_dir = config["results"].get("output_dir", "results")
    figures_per_symbol_dir = os.path.join(output_dir, "figures", "per_symbol")
    opt_per_symbol_dir = os.path.join(output_dir, "per_symbol_opt")

    os.makedirs(figures_per_symbol_dir, exist_ok=True)
    os.makedirs(opt_per_symbol_dir, exist_ok=True)

    # 1. Load multi-timeframe cached market data
    logger.info(f"Loading market data from '{cache_dir}' for timeframes: {timeframes}...")
    all_tf_data = load_all_timeframes_data(cache_dir=cache_dir, timeframes=timeframes)

    # Fallback to single '1d' if folder structure is flat
    if not all_tf_data:
        logger.info(f"No partitioned timeframe directories found. Checking root '{cache_dir}'...")
        d1 = load_cached_data(cache_dir=cache_dir, timeframe="1d")
        if d1:
            all_tf_data = {"1d": d1}

    if not all_tf_data:
        logger.error("No market data available in cache. Run data download first.")
        return

    # Find common set of symbols across available timeframes
    available_symbols = set()
    for tf, sym_dict in all_tf_data.items():
        available_symbols.update(sym_dict.keys())

    available_symbols = sorted(list(available_symbols))
    logger.info(f"Loaded datasets across {len(all_tf_data)} timeframes for {len(available_symbols)} symbols.")
    logger.info(f"Scan Space: {len(all_tf_data)} timeframes x {len(ma_types)} MA types x {len(ma_periods)} periods x {len(drop_pcts)} drop levels = {len(all_tf_data)*len(ma_types)*len(ma_periods)*len(drop_pcts)} combinations per coin.")

    best_results = []
    timeframe_results = []
    commission_bps = config["backtest"].get("commission_bps", 7.5)
    slippage_bps = config["backtest"].get("slippage_bps", 5.0)

    # 2. Iterate through each symbol and optimize
    for symbol in tqdm(available_symbols, desc="Optimizing each symbol across timeframes"):
        # Assemble dfs for this symbol across available timeframes
        dfs_for_sym = {}
        for tf, sym_map in all_tf_data.items():
            if symbol in sym_map:
                df_curr = sym_map[symbol]
                if len(df_curr) >= min(ma_periods) + 10:
                    dfs_for_sym[tf] = df_curr

        if not dfs_for_sym:
            continue

        clean_sym = symbol.replace("/", "_").replace(":", "_")

        best_row, grid_df = optimize_single_symbol(
            df_or_dfs=dfs_for_sym,
            symbol=symbol,
            ma_types=ma_types,
            ma_periods=ma_periods,
            drop_pcts=drop_pcts,
            timeframes=list(dfs_for_sym.keys()),
            commission_bps=commission_bps,
            slippage_bps=slippage_bps,
            ranking_metric=ranking_metric
        )

        # Save symbol grid results
        sym_grid_path = os.path.join(opt_per_symbol_dir, f"{clean_sym}_grid.csv")
        grid_df.to_csv(sym_grid_path, index=False)

        for timeframe, timeframe_grid in grid_df.groupby("timeframe", sort=False):
            candidates = timeframe_grid[timeframe_grid["total_trades"] > 0]
            if candidates.empty:
                timeframe_best = timeframe_grid.iloc[0].to_dict()
            else:
                secondary_metric = "sharpe_ratio" if ranking_metric == "total_return_pct" else "total_return_pct"
                timeframe_best = candidates.sort_values(
                    by=[ranking_metric, secondary_metric], ascending=False
                ).iloc[0].to_dict()

            timeframe_results.append(timeframe_best)
            timeframe_opt_dir = os.path.join(opt_per_symbol_dir, timeframe)
            os.makedirs(timeframe_opt_dir, exist_ok=True)
            timeframe_grid.to_csv(
                os.path.join(timeframe_opt_dir, f"{clean_sym}_grid.csv"), index=False
            )
            timeframe_trades = extract_symbol_trades(
                df=dfs_for_sym[timeframe],
                symbol=symbol,
                ma_type=timeframe_best["ma_type"],
                ma_period=int(timeframe_best["ma_period"]),
                drop_pct=float(timeframe_best["drop_pct"]),
                timeframe=timeframe,
                commission_bps=commission_bps,
                slippage_bps=slippage_bps
            )
            pd.DataFrame(timeframe_trades).to_csv(
                os.path.join(timeframe_opt_dir, f"{clean_sym}_optimal_trades.csv"), index=False
            )
            plot_single_symbol_pnl(
                df=dfs_for_sym[timeframe],
                trades=timeframe_trades,
                symbol=symbol,
                ma_type=timeframe_best["ma_type"],
                ma_period=int(timeframe_best["ma_period"]),
                drop_pct=float(timeframe_best["drop_pct"]),
                metrics=timeframe_best,
                save_path=os.path.join(figures_per_symbol_dir, timeframe, f"{clean_sym}_pnl.png"),
                timeframe=timeframe
            )

        best_tf = best_row.get("timeframe", "1d")
        best_df = dfs_for_sym[best_tf]

        # Extract trades with optimal parameters on winning timeframe
        opt_trades = extract_symbol_trades(
            df=best_df,
            symbol=symbol,
            ma_type=best_row["ma_type"],
            ma_period=int(best_row["ma_period"]),
            drop_pct=float(best_row["drop_pct"]),
            timeframe=best_tf,
            commission_bps=commission_bps,
            slippage_bps=slippage_bps
        )

        # Save optimal trade log
        opt_trades_path = os.path.join(opt_per_symbol_dir, f"{clean_sym}_optimal_trades.csv")
        pd.DataFrame(opt_trades).to_csv(opt_trades_path, index=False)

        # Generate & save per-symbol PnL and execution chart
        plot_path = os.path.join(figures_per_symbol_dir, f"{clean_sym}_pnl.png")
        plot_single_symbol_pnl(
            df=best_df,
            trades=opt_trades,
            symbol=symbol,
            ma_type=best_row["ma_type"],
            ma_period=int(best_row["ma_period"]),
            drop_pct=float(best_row["drop_pct"]),
            metrics=best_row,
            save_path=plot_path,
            timeframe=best_tf
        )

        best_results.append(best_row)

    # 3. Compile Master Table
    master_df = pd.DataFrame(best_results)
    if master_df.empty:
        logger.error("No valid optimization results generated.")
        return

    # Sort descending by return or sharpe
    sort_col = "total_return_pct" if ranking_metric == "total_return_pct" else "sharpe_ratio"
    master_df.sort_values(by=sort_col, ascending=False, inplace=True)
    master_df.reset_index(drop=True, inplace=True)

    timeframe_df = pd.DataFrame(timeframe_results)
    timeframe_df.sort_values(
        by=["timeframe", ranking_metric], ascending=[True, False], inplace=True
    )
    timeframe_df.to_csv(
        os.path.join(output_dir, "per_symbol_timeframe_best_parameters.csv"), index=False
    )

    # Save to CSV and Markdown
    master_csv_path = os.path.join(output_dir, "per_symbol_best_parameters.csv")
    master_df.to_csv(master_csv_path, index=False)

    master_md_path = os.path.join(output_dir, "per_symbol_best_parameters.md")
    with open(master_md_path, "w") as f:
        f.write("# Per-Symbol Strategy Optimization Results (Multi-Timeframe)\n\n")
        f.write(f"Optimization metric: **{ranking_metric}** | Total symbols evaluated: **{len(master_df)}** | Timeframes evaluated: **{timeframes}**\n\n")
        f.write(tabulate(master_df, headers='keys', tablefmt='github', showindex=False))

    logger.info(f"Saved master per-symbol optimization table to '{master_csv_path}' and '{master_md_path}'")

    # 4. Generate Top 10 Comparison Chart
    top10_symbols = master_df.head(10)["symbol"].tolist()
    plt.figure(figsize=(12, 6))
    for sym in top10_symbols:
        clean_s = sym.replace("/", "_").replace(":", "_")
        trades_file = os.path.join(opt_per_symbol_dir, f"{clean_s}_optimal_trades.csv")
        if os.path.exists(trades_file):
            try:
                t_df = pd.read_csv(trades_file)
            except pd.errors.EmptyDataError:
                continue
            if not t_df.empty:
                t_df["exit_date"] = pd.to_datetime(t_df["exit_date"])
                t_df.sort_values("exit_date", inplace=True)
                cum_ret = (np.cumprod(1.0 + t_df["net_pnl_fraction"].values) - 1.0) * 100.0
                sym_tf = master_df[master_df['symbol']==sym]['timeframe'].iloc[0]
                sym_ret = master_df[master_df['symbol']==sym]['total_return_pct'].iloc[0]
                plt.plot(t_df["exit_date"], cum_ret, marker="o", label=f"{sym} [{sym_tf}] ({sym_ret:+.1f}%)")

    plt.title("Top 10 Performing Cryptos — Cumulative Realized Trade Returns (%)", fontsize=12, fontweight="bold")
    plt.ylabel("Cumulative Return (%)", fontsize=10, fontweight="bold")
    plt.xlabel("Date", fontsize=10, fontweight="bold")
    plt.grid(True, linestyle="--", alpha=0.5)
    plt.legend(loc="upper left", fontsize=8.5)
    plt.tight_layout()
    comparison_chart_path = os.path.join(output_dir, "figures", "top_10_symbols_pnl_comparison.png")
    plt.savefig(comparison_chart_path, dpi=200)
    plt.close()
    logger.info(f"Saved Top 10 PnL comparison chart to '{comparison_chart_path}'")

    # 5. Display Formatted Table to stdout
    print("\n" + "=" * 120)
    print(f"PER-SYMBOL OPTIMIZATION MASTER TABLE (Ranked by {sort_col}):")
    print("=" * 120)

    display_df = master_df[[
        "symbol", "timeframe", "ma_type", "ma_period", "drop_pct_label", "total_trades",
        "win_rate_pct", "profit_factor", "total_return_pct", "max_drawdown_pct", "sharpe_ratio"
    ]].copy()

    display_df.columns = [
        "Symbol", "Best TF", "Best MA", "Period", "Drop %", "Trades",
        "Win Rate %", "Profit Factor", "Total Return %", "Max DD %", "Sharpe"
    ]

    print(tabulate(display_df, headers="keys", tablefmt="fancy_grid", showindex=True))
    print("=" * 120 + "\n")
    print(f"✅ Generated {len(master_df)} individual PnL charts in: {figures_per_symbol_dir}")
    print(f"Generated {len(timeframe_df)} timeframe-specific PnL charts in subfolders of: {figures_per_symbol_dir}")
    print(f"✅ Saved Master CSV table in: {master_csv_path}")
    print(f"✅ Saved Markdown table in: {master_md_path}\n")


if __name__ == "__main__":
    main()
