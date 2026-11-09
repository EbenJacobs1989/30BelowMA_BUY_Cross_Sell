#!/usr/bin/env python3
"""
CLI Script: Run Parameter Optimization for 30BelowMA_BUY_Cross_Sell Strategy
Scans combinations of Timeframe, MA Type (EMA, SMMA), MA Period, and Drop % Threshold.
"""

import os
import argparse
import yaml
import logging
from tabulate import tabulate

from src.data_loader import (
    load_cached_data,
    load_all_timeframes_data,
    download_all_top_symbols,
    get_top_50_symbols,
    get_binance_exchange,
    SUPPORTED_TIMEFRAMES
)
from src.backtester import Backtester
from src.optimizer import run_grid_search
from src.reporter import plot_optimization_heatmap

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Run Parameter Optimization.")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--timeframes", nargs="+", default=None, help="Timeframes to scan, e.g. 1d 4h 1h 15m")
    parser.add_argument("--ma-types", nargs="+", default=None, help="MA types to test, e.g. EMA SMMA")
    parser.add_argument("--ma-periods", nargs="+", type=int, default=None, help="Periods to test, e.g. 20 50 100 200")
    parser.add_argument("--drop-pcts", nargs="+", type=float, default=None, help="Drop percentages, e.g. 0.10 0.15 0.20 0.25")
    parser.add_argument("--max-position-size", type=float, default=None, help="Max position size fraction for portfolio sizing")
    parser.add_argument("--metric", type=str, default=None, help="Target ranking metric (sharpe_ratio, portfolio_return_pct, profit_factor)")
    args = parser.parse_args()

    with open(args.config, "r") as f:
        config = yaml.safe_load(f)

    # Optimization parameter grid
    timeframes = args.timeframes or config["optimization"].get("timeframes", ["1d", "4h"])
    ma_types = args.ma_types or config["optimization"].get("ma_types", ["EMA", "SMMA"])
    ma_periods = args.ma_periods or config["optimization"].get("ma_periods", [20, 50, 100, 200])
    drop_pcts = args.drop_pcts or config["optimization"].get("drop_pcts", [0.10, 0.15, 0.20, 0.25, 0.30])
    target_metric = args.metric or config["optimization"].get("target_metric", "sharpe_ratio")

    # Portfolio sizing parameter (not part of the grid search)
    max_position_size = args.max_position_size if args.max_position_size is not None else config["backtest"].get("max_position_size", 0.10)
    initial_capital = config["backtest"].get("initial_capital", 100000.0)
    max_positions = config["backtest"].get("max_positions", 10)
    commission_bps = config["backtest"].get("commission_bps", 7.5)
    slippage_bps = config["backtest"].get("slippage_bps", 5.0)

    cache_dir = config["data"].get("cache_dir", "data/raw")
    output_dir = config["results"].get("output_dir", "results")
    figures_dir = config["results"].get("figures_dir", "results/figures")

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(figures_dir, exist_ok=True)

    # Load market data across requested timeframes
    logger.info(f"Loading market data from '{cache_dir}' for timeframes: {timeframes}...")
    all_tf_data = load_all_timeframes_data(cache_dir=cache_dir, timeframes=timeframes)

    if not all_tf_data:
        # Fallback to root cache
        d1 = load_cached_data(cache_dir=cache_dir, timeframe="1d")
        if d1:
            all_tf_data = {"1d": d1}

    if not all_tf_data:
        logger.error("Could not obtain market data. Aborting.")
        return

    bt_map = {}
    for tf, data_map in all_tf_data.items():
        bt_map[tf] = Backtester(
            data_dict=data_map,
            initial_capital=initial_capital,
            max_position_size=max_position_size,
            max_positions=max_positions,
            commission_bps=commission_bps,
            slippage_bps=slippage_bps
        )

    logger.info(f"Initialized backtester instances for timeframes: {list(bt_map.keys())}")
    logger.info(f"Grid Space: {len(bt_map)} timeframes x {len(ma_types)} MA types x {len(ma_periods)} periods x {len(drop_pcts)} drop thresholds = {len(bt_map)*len(ma_types)*len(ma_periods)*len(drop_pcts)} combinations.")

    # Run Grid Search
    grid_df = run_grid_search(
        backtester_or_map=bt_map,
        ma_types=ma_types,
        ma_periods=ma_periods,
        drop_pcts=drop_pcts,
        timeframes=list(bt_map.keys()),
        target_metric=target_metric
    )

    # Save results
    opt_csv_path = os.path.join(output_dir, "optimization_grid.csv")
    grid_df.to_csv(opt_csv_path, index=False)
    logger.info(f"Saved complete optimization matrix to '{opt_csv_path}'")

    # Generate Heatmap (if single timeframe or for primary)
    try:
        heatmap_path = os.path.join(figures_dir, "optimization_heatmap.png")
        plot_optimization_heatmap(grid_df, save_path=heatmap_path)
        logger.info(f"Saved optimization heatmap to '{heatmap_path}'")
    except Exception as e:
        logger.warning(f"Could not generate heatmap: {e}")

    # Display Top 15 Parameter Sets
    print("\n" + "=" * 105)
    print(f"TOP 15 PARAMETER CONFIGURATIONS (Ranked by {target_metric}):")
    print("=" * 105)
    display_cols = [
        "timeframe", "ma_type", "ma_period", "drop_pct_label", "total_trades",
        "win_rate_pct", "profit_factor", "trade_sharpe_ratio",
        "portfolio_return_pct", "portfolio_max_drawdown_pct"
    ]
    cols_to_show = [c for c in display_cols if c in grid_df.columns]
    print(tabulate(grid_df.head(15)[cols_to_show], headers="keys", tablefmt="fancy_grid", showindex=False))
    print("=" * 105 + "\n")


if __name__ == "__main__":
    main()
