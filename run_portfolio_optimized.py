#!/usr/bin/env python3
"""
CLI Script: Run Portfolio Simulation Using Best Multi-Timeframe Optimization Results
Simulates multi-asset portfolio where each symbol trades on its optimal timeframe & parameters,
generates the master portfolio dashboard, and compiles performance statistics.
"""

import os
import argparse
import itertools
import yaml
import logging
import pandas as pd
try:
    from tabulate import tabulate
except ImportError:
    def tabulate(data, headers=None, tablefmt=None, **kwargs):
        # Simple fallback using pandas DataFrame if possible
        try:
            import pandas as pd
            df = pd.DataFrame(data, columns=headers) if headers else pd.DataFrame(data)
            return df.to_string(index=False)
        except Exception:
            # Fallback to plain string conversion
            return str(data)

from src.data_loader import (
    load_cached_data,
    load_all_timeframes_data,
    SUPPORTED_TIMEFRAMES
)
from src.portfolio_simulator import (
    run_multi_asset_portfolio,
    calculate_btc_benchmark,
    plot_optimized_portfolio_dashboard
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def run_timeframe_portfolios(config, args, simulation_options):
    output_dir = config["results"].get("output_dir", "results")
    parameters_path = os.path.join(output_dir, "per_symbol_timeframe_best_parameters.csv")
    parameters = pd.read_csv(parameters_path)
    timeframes = args.timeframes or parameters["timeframe"].drop_duplicates().tolist()
    all_data = load_all_timeframes_data(
        cache_dir=config["data"].get("cache_dir", "data/raw"), timeframes=timeframes
    )
    optimization = config["optimization"]
    summaries = []

    for timeframe in timeframes:
        data = all_data.get(timeframe)
        if not data:
            raise ValueError(f"No cached data for timeframe {timeframe}")
        selected = parameters[parameters["timeframe"] == timeframe]
        symbol_configs = selected.set_index("symbol").to_dict("index")
        missing = set(data) - set(symbol_configs)
        if missing:
            raise ValueError(f"Missing optimized parameters for {timeframe}: {sorted(missing)}")

        logger.info(f"Simulating {timeframe} portfolio across all {len(data)} symbols...")
        optimized = run_multi_asset_portfolio(
            data_dict=data, symbol_configs=symbol_configs, **simulation_options
        )
        optimized["timeframe"] = timeframe
        optimized["max_positions"] = simulation_options["max_positions"]

        uniform_best = None
        uniform_grid = []
        combinations = list(itertools.product(
            optimization["ma_types"], optimization["ma_periods"], optimization["drop_pcts"]
        ))
        for index, (ma_type, ma_period, drop_pct) in enumerate(combinations, start=1):
            uniform_config = {
                "timeframe": timeframe, "ma_type": ma_type,
                "ma_period": ma_period, "drop_pct": drop_pct
            }
            result = run_multi_asset_portfolio(
                data_dict=data,
                symbol_configs={symbol: uniform_config for symbol in data},
                **simulation_options
            )
            uniform_grid.append({
                **uniform_config,
                "total_return_pct": result["total_return_pct"],
                "max_drawdown_pct": result["max_drawdown_pct"],
                "portfolio_trades_count": result["portfolio_trades_count"]
            })
            if uniform_best is None or result["total_return_pct"] > uniform_best["total_return_pct"]:
                uniform_best = result
                uniform_best["configuration"] = uniform_config
            if index % 10 == 0:
                logger.info(f"{timeframe}: evaluated {index}/{len(combinations)} uniform configurations")

        benchmark = None
        if "BTC/USDT" in data:
            benchmark = calculate_btc_benchmark(
                data["BTC/USDT"], initial_capital=simulation_options["initial_capital"]
            )
        chart_path = os.path.join(
            output_dir, "figures", "per_symbol", timeframe, "portfolio_equity_optimized.png"
        )
        plot_optimized_portfolio_dashboard(optimized, uniform_best, benchmark, chart_path)

        detail_dir = os.path.join(output_dir, "per_symbol_opt", timeframe)
        os.makedirs(detail_dir, exist_ok=True)
        optimized["daily_df"].to_csv(os.path.join(detail_dir, "portfolio_daily_equity.csv"), index=False)
        uniform_best["daily_df"].to_csv(os.path.join(detail_dir, "portfolio_uniform_daily_equity.csv"), index=False)
        pd.DataFrame(optimized["completed_trades"]).to_csv(os.path.join(detail_dir, "portfolio_trades.csv"), index=False)
        pd.DataFrame(uniform_grid).to_csv(os.path.join(detail_dir, "portfolio_uniform_grid.csv"), index=False)
        summaries.append({
            "timeframe": timeframe, "symbols": len(data),
            "initial_capital": optimized["initial_capital"],
            "final_equity": optimized["final_equity"],
            "total_return_pct": optimized["total_return_pct"],
            "max_drawdown_pct": optimized["max_drawdown_pct"],
            "portfolio_trades_count": optimized["portfolio_trades_count"],
            "uniform_return_pct": uniform_best["total_return_pct"],
            "chart_path": chart_path
        })
        logger.info(f"Saved {timeframe} portfolio dashboard to '{chart_path}'")

    summary = pd.DataFrame(summaries)
    summary.to_csv(os.path.join(output_dir, "portfolio_timeframe_summary.csv"), index=False)
    print(summary.to_string(index=False))


def main():
    parser = argparse.ArgumentParser(description="Run Portfolio Simulation with Multi-Timeframe Best Optimization Results.")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--per-symbol-csv", type=str, default="results/per_symbol_best_parameters.csv", help="Per-symbol best parameters CSV")
    parser.add_argument("--global-grid-csv", type=str, default="results/optimization_grid.csv", help="Global optimization grid CSV")
    parser.add_argument("--max-position-size", type=float, default=None, help="Max position size fraction (default: 0.10)")
    parser.add_argument("--initial-capital", type=float, default=None, help="Initial capital in USDT (default: 100,000)")
    parser.add_argument("--by-timeframe", action="store_true", help="Generate one full-universe portfolio dashboard per timeframe")
    parser.add_argument("--timeframes", nargs="+", default=None, help="Timeframes for --by-timeframe (default: all optimized timeframes)")
    args = parser.parse_args()

    with open(args.config, "r") as f:
        config = yaml.safe_load(f)

    initial_capital = args.initial_capital or config["backtest"].get("initial_capital", 100000.0)
    max_position_size = args.max_position_size if args.max_position_size is not None else config["backtest"].get("max_position_size", 0.10)
    max_positions = config["backtest"].get("max_positions", 10)
    commission_bps = config["backtest"].get("commission_bps", 7.5)
    slippage_bps = config["backtest"].get("slippage_bps", 5.0)

    cache_dir = config["data"].get("cache_dir", "data/raw")
    figures_dir = config["results"].get("figures_dir", "results/figures")
    output_dir = config["results"].get("output_dir", "results")

    os.makedirs(figures_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    if args.by_timeframe:
        run_timeframe_portfolios(config, args, {
            "initial_capital": initial_capital,
            "max_position_size": max_position_size,
            "max_positions": max_positions,
            "commission_bps": commission_bps,
            "slippage_bps": slippage_bps
        })
        return

    # 1. Load Per-Symbol Optimization Configs
    if not os.path.exists(args.per_symbol_csv):
        logger.error(f"Per-symbol optimization CSV not found at '{args.per_symbol_csv}'. Run per-symbol optimization first.")
        return

    per_symbol_df = pd.read_csv(args.per_symbol_csv)
    active_per_symbol_df = per_symbol_df[per_symbol_df["total_trades"] > 0]
    per_symbol_configs = active_per_symbol_df.set_index("symbol").to_dict("index")
    logger.info(f"Loaded best parameters for {len(per_symbol_configs)} active coins.")

    # 2. Identify required timeframes and load cached data
    distinct_tfs = list(set(cfg.get("timeframe", "1d") for cfg in per_symbol_configs.values()))
    logger.info(f"Required timeframes for per-symbol active coins: {distinct_tfs}")
    all_tf_data = load_all_timeframes_data(cache_dir=cache_dir, timeframes=distinct_tfs)

    # Fallback to root cache if needed
    if not all_tf_data:
        d1 = load_cached_data(cache_dir=cache_dir, timeframe="1d")
        if d1:
            all_tf_data = {"1d": d1}

    # Assemble each symbol's market data matching its winning timeframe
    per_symbol_data = {}
    for sym, cfg in per_symbol_configs.items():
        tf = cfg.get("timeframe", "1d")
        if tf in all_tf_data and sym in all_tf_data[tf]:
            per_symbol_data[sym] = all_tf_data[tf][sym]
        elif "1d" in all_tf_data and sym in all_tf_data["1d"]:
            per_symbol_data[sym] = all_tf_data["1d"][sym]

    logger.info(f"Assembled multi-timeframe datasets for {len(per_symbol_data)} symbols.")

    # 3. Build Global Best Optimization Configs (Uniform Parameters)
    global_cfg = {"timeframe": "1d", "ma_type": "EMA", "ma_period": 20, "drop_pct": 0.30}
    if os.path.exists(args.global_grid_csv):
        grid_df = pd.read_csv(args.global_grid_csv)
        if not grid_df.empty:
            best_global_row = grid_df.sort_values(by="portfolio_return_pct", ascending=False).iloc[0]
            global_cfg = {
                "timeframe": str(best_global_row.get("timeframe", "1d")),
                "ma_type": str(best_global_row["ma_type"]),
                "ma_period": int(best_global_row["ma_period"]),
                "drop_pct": float(best_global_row["drop_pct"])
            }

    global_tf = global_cfg.get("timeframe", "1d")
    logger.info(f"Global Best Uniform Configuration: [{global_tf}] {global_cfg['ma_type']}-{global_cfg['ma_period']} with {global_cfg['drop_pct']*100:.0f}% dip.")

    global_data = load_cached_data(cache_dir=cache_dir, timeframe=global_tf)
    if not global_data and "1d" in all_tf_data:
        global_data = all_tf_data["1d"]

    global_configs = {sym: global_cfg for sym in global_data.keys()}

    # 4. Simulate Per-Symbol Optimized Portfolio
    logger.info("Simulating Per-Symbol Multi-Timeframe Optimized Portfolio with daily Mark-to-Market...")
    per_symbol_res = run_multi_asset_portfolio(
        data_dict=per_symbol_data,
        symbol_configs=per_symbol_configs,
        initial_capital=initial_capital,
        max_position_size=max_position_size,
        max_positions=max_positions,
        commission_bps=commission_bps,
        slippage_bps=slippage_bps
    )

    # 5. Simulate Global Best Portfolio
    logger.info(f"Simulating Global Best [{global_tf}] Uniform Portfolio with daily Mark-to-Market...")
    global_res = run_multi_asset_portfolio(
        data_dict=global_data,
        symbol_configs=global_configs,
        initial_capital=initial_capital,
        max_position_size=max_position_size,
        max_positions=max_positions,
        commission_bps=commission_bps,
        slippage_bps=slippage_bps
    )

    # 6. Calculate Benchmark (BTC Buy & Hold)
    benchmark_df = None
    btc_df = None
    if "BTC/USDT" in per_symbol_data:
        btc_df = per_symbol_data["BTC/USDT"]
    elif "BTC/USDT" in global_data:
        btc_df = global_data["BTC/USDT"]
    else:
        btc_fallback = load_cached_data(cache_dir=cache_dir, timeframe="1d", symbols=["BTC/USDT"])
        if btc_fallback:
            btc_df = btc_fallback["BTC/USDT"]

    if btc_df is not None:
        benchmark_df = calculate_btc_benchmark(btc_df, initial_capital=initial_capital)

    # 7. Generate Master Dashboard Chart
    dashboard_path = os.path.join(figures_dir, "portfolio_equity_optimized.png")
    logger.info(f"Generating optimized portfolio dashboard at '{dashboard_path}'...")
    plot_optimized_portfolio_dashboard(
        per_symbol_res=per_symbol_res,
        global_res=global_res,
        benchmark_df=benchmark_df,
        save_path=dashboard_path
    )

    # 8. Save Detailed Time-Series Data & Completed Trade Logs
    daily_equity_csv = os.path.join(output_dir, "portfolio_optimized_daily_equity.csv")
    per_symbol_res["daily_df"].to_csv(daily_equity_csv, index=False)

    portfolio_trades_csv = os.path.join(output_dir, "portfolio_optimized_trades.csv")
    pd.DataFrame(per_symbol_res["completed_trades"]).to_csv(portfolio_trades_csv, index=False)

    logger.info(f"Saved daily equity timeseries to '{daily_equity_csv}'")
    logger.info(f"Saved portfolio executed trades log to '{portfolio_trades_csv}'")

    # 9. Print Formatted Comparison Summary Table
    btc_final = benchmark_df["btc_equity"].iloc[-1] if benchmark_df is not None else initial_capital
    btc_return = ((btc_final - initial_capital) / initial_capital) * 100.0
    btc_dd = abs(float(benchmark_df["btc_drawdown_pct"].min())) if benchmark_df is not None else 0.0

    summary_table = [
        ["Initial Capital", f"${initial_capital:,.2f}", f"${initial_capital:,.2f}", f"${initial_capital:,.2f}"],
        ["Final Portfolio Value", f"${per_symbol_res['final_equity']:,.2f}", f"${global_res['final_equity']:,.2f}", f"${btc_final:,.2f}"],
        ["Total Net Profit", f"${per_symbol_res['total_pnl_dollars']:,.2f}", f"${global_res['total_pnl_dollars']:,.2f}", f"${btc_final - initial_capital:,.2f}"],
        ["Total Return %", f"{per_symbol_res['total_return_pct']:+.2f}%", f"{global_res['total_return_pct']:+.2f}%", f"{btc_return:+.2f}%"],
        ["Max Underwater Drawdown %", f"{per_symbol_res['max_drawdown_pct']:.2f}%", f"{global_res['max_drawdown_pct']:.2f}%", f"{btc_dd:.2f}%"],
        ["Total Portfolio Trades", f"{per_symbol_res['portfolio_trades_count']}", f"{global_res['portfolio_trades_count']}", "1 (Buy & Hold)"],
        ["Win Rate %", f"{per_symbol_res['win_rate_pct']:.2f}%", f"{global_res['win_rate_pct']:.2f}%", "N/A"],
        ["Profit Factor", f"{per_symbol_res['profit_factor']:.2f}", f"{global_res['profit_factor']:.2f}", "N/A"],
        ["Strategy Sharpe Ratio", f"{per_symbol_res['sharpe_ratio']:.2f}", f"{global_res['sharpe_ratio']:.2f}", "N/A"],
        ["Max Allowed Concurrent Slots", f"{max_positions}", f"{max_positions}", "1"],
        ["Max Position Size Cap", f"{max_position_size*100:.1f}%", f"{max_position_size*100:.1f}%", "100.0%"]
    ]

    headers = ["Metric", "Per-Symbol Optimized (Multi-TF)", f"Global Best ([{global_tf}] {global_cfg['ma_type']}-{global_cfg['ma_period']})", "BTC Benchmark"]

    print("\n" + "=" * 110)
    print("PORTFOLIO BACKTEST SUMMARY: MULTI-TIMEFRAME OPTIMIZATION RESULTS")
    print("=" * 110)
    print(tabulate(summary_table, headers=headers, tablefmt="fancy_grid"))
    print("=" * 110)
    print(f"\n Master Portfolio PnL Chart generated: {dashboard_path}\n")


if __name__ == "__main__":
    main()
