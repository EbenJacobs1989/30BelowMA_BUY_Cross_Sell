#!/usr/bin/env python3
"""
CLI Script: Run Backtest for 30BelowMA_BUY_Cross_Sell Strategy
Supports configurable timeframe: 1d, 4h, 1h, 15m.
"""

import os
import argparse
import yaml
import logging

from src.data_loader import load_cached_data, download_all_top_symbols, get_top_50_symbols, get_binance_exchange
from src.backtester import Backtester
from src.reporter import print_overall_summary, plot_portfolio_results, plot_per_symbol_returns

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Run 30BelowMA_BUY_Cross_Sell Backtest.")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--timeframe", type=str, default=None, choices=["1d", "4h", "1h", "15m"], help="OHLCV timeframe")
    parser.add_argument("--ma-type", type=str, default=None, choices=["EMA", "SMMA", "SMA"], help="MA type (EMA or SMMA)")
    parser.add_argument("--ma-period", type=int, default=None, help="MA lookback period (e.g. 50)")
    parser.add_argument("--drop-pct", type=float, default=None, help="Percentage drop below MA to trigger Buy (e.g. 0.20 for 20%)")
    parser.add_argument("--max-position-size", type=float, default=None, help="Max position size fraction (e.g. 0.10 for 10%)")
    parser.add_argument("--initial-capital", type=float, default=None, help="Initial portfolio capital in USDT")
    args = parser.parse_args()

    with open(args.config, "r") as f:
        config = yaml.safe_load(f)

    # Strategy parameters
    timeframe = args.timeframe or config["data"].get("timeframe", "1d")
    ma_type = args.ma_type or config["strategy"].get("ma_type", "EMA")
    ma_period = args.ma_period or config["strategy"].get("ma_period", 50)
    drop_pct = args.drop_pct if args.drop_pct is not None else config["strategy"].get("drop_pct", 0.20)

    # Backtest parameters
    initial_capital = args.initial_capital or config["backtest"].get("initial_capital", 100000.0)
    max_position_size = args.max_position_size if args.max_position_size is not None else config["backtest"].get("max_position_size", 0.10)
    max_positions = config["backtest"].get("max_positions", 10)
    commission_bps = config["backtest"].get("commission_bps", 7.5)
    slippage_bps = config["backtest"].get("slippage_bps", 5.0)

    # Directories
    cache_dir = config["data"].get("cache_dir", "data/raw")
    per_symbol_dir = config["results"].get("per_symbol_dir", "results/per_symbol")
    figures_dir = config["results"].get("figures_dir", "results/figures")
    output_dir = config["results"].get("output_dir", "results")

    os.makedirs(per_symbol_dir, exist_ok=True)
    os.makedirs(figures_dir, exist_ok=True)

    # Load cached data for selected timeframe
    logger.info(f"Loading cached market data for [{timeframe}] from '{cache_dir}'...")
    data_dict = load_cached_data(cache_dir=cache_dir, timeframe=timeframe)

    if not data_dict:
        logger.warning(f"No cached market data found for {timeframe}! Downloading top 50 pairs now...")
        exchange = get_binance_exchange()
        symbols = get_top_50_symbols(exchange, limit=config["data"].get("top_n", 50), universe_file=config["data"].get("universe_file"))
        data_dict = download_all_top_symbols(
            symbols,
            cache_dir=cache_dir,
            timeframe=timeframe
        )

    if not data_dict:
        logger.error("Could not obtain market data. Aborting.")
        return

    logger.info(f"Loaded {len(data_dict)} symbols for [{timeframe}] backtesting.")

    # Initialize Backtester
    backtester = Backtester(
        data_dict=data_dict,
        initial_capital=initial_capital,
        max_position_size=max_position_size,
        max_positions=max_positions,
        commission_bps=commission_bps,
        slippage_bps=slippage_bps
    )

    # 1. Run per-symbol backtests
    logger.info(f"Running individual backtests (TF: {timeframe}, MA: {ma_type}-{ma_period}, Drop: {drop_pct*100:.1f}%)...")
    per_symbol_res = backtester.run_per_symbol_backtest(
        ma_type=ma_type,
        ma_period=ma_period,
        drop_pct=drop_pct,
        timeframe=timeframe,
        save_dir=per_symbol_dir
    )
    summary_df = per_symbol_res["summary_df"]

    overall_summary_path = os.path.join(output_dir, "overall_performance.csv")
    summary_df.to_csv(overall_summary_path, index=False)

    # 2. Run portfolio simulation
    logger.info(f"Running multi-asset portfolio simulation (Max Position Size: {max_position_size*100:.1f}%)...")
    portfolio_res = backtester.run_portfolio_simulation(
        ma_type=ma_type,
        ma_period=ma_period,
        drop_pct=drop_pct,
        timeframe=timeframe
    )

    # 3. Print overall summary
    print_overall_summary(
        portfolio_res=portfolio_res,
        symbol_summary_df=summary_df,
        ma_type=f"{ma_type} [{timeframe}]",
        ma_period=ma_period,
        drop_pct=drop_pct
    )

    # 4. Generate & save plots
    equity_plot_path = os.path.join(figures_dir, "portfolio_equity.png")
    symbol_plot_path = os.path.join(figures_dir, "symbol_returns.png")

    plot_portfolio_results(portfolio_res, summary_df, save_path=equity_plot_path)
    plot_per_symbol_returns(summary_df, save_path=symbol_plot_path)

    logger.info(f"Saved portfolio equity chart to '{equity_plot_path}'")
    logger.info(f"Saved per-symbol performance chart to '{symbol_plot_path}'")


if __name__ == "__main__":
    main()
