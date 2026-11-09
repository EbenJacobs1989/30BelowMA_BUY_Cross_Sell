"""
Grid Search Optimization Module
Optimizes Timeframe, Moving Average Type (EMA vs SMMA), Moving Average Period, and Drop Percentage
across the cryptocurrency universe.
"""

import os
import itertools
from typing import Dict, List, Any, Optional, Union
import pandas as pd
from tqdm import tqdm

from src.backtester import Backtester, calculate_trade_metrics


def run_grid_search(
    backtester_or_map: Union[Backtester, Dict[str, Backtester]],
    ma_types: List[str],
    ma_periods: List[int],
    drop_pcts: List[float],
    timeframes: Optional[List[str]] = None,
    target_metric: str = "sharpe_ratio"
) -> pd.DataFrame:
    """
    Executes parameter sweep across combinations of timeframe, ma_type, ma_period, and drop_pct.
    
    Args:
        backtester_or_map: Either a single Backtester (assumes '1d') OR a dict of {timeframe: Backtester}
        ma_types: List of MA types, e.g. ['EMA', 'SMMA']
        ma_periods: List of lookback periods, e.g. [20, 50, 100, 200]
        drop_pcts: List of percentage drops below MA, e.g. [0.10, 0.15, 0.20, 0.25, 0.30]
        timeframes: Optional list of timeframes to scan
        target_metric: Metric used to rank the results
        
    Returns:
        DataFrame ranking all parameter combinations.
    """
    if isinstance(backtester_or_map, Backtester):
        bt_map = {"1d": backtester_or_map}
    else:
        bt_map = backtester_or_map

    if timeframes is None:
        target_tfs = list(bt_map.keys())
    else:
        target_tfs = [tf for tf in timeframes if tf in bt_map]

    if not target_tfs:
        target_tfs = list(bt_map.keys())

    param_combinations = list(itertools.product(target_tfs, ma_types, ma_periods, drop_pcts))
    results = []

    for tf, ma_type, ma_period, drop_pct in tqdm(param_combinations, desc="Optimizing parameters across timeframes"):
        bt = bt_map[tf]

        # Run across all symbols in universe for this timeframe
        run_res = bt.run_per_symbol_backtest(
            ma_type=ma_type,
            ma_period=ma_period,
            drop_pct=drop_pct,
            timeframe=tf,
            save_dir=None
        )

        all_trades = run_res["all_trades"]
        metrics = calculate_trade_metrics(all_trades)

        # Portfolio simulation to see realistic capital growth
        port_res = bt.run_portfolio_simulation(
            ma_type=ma_type,
            ma_period=ma_period,
            drop_pct=drop_pct,
            timeframe=tf
        )

        results.append({
            "timeframe": tf,
            "ma_type": ma_type,
            "ma_period": ma_period,
            "drop_pct": drop_pct,
            "drop_pct_label": f"{int(drop_pct * 100)}%",
            "total_trades": metrics["total_trades"],
            "win_rate_pct": metrics["win_rate_pct"],
            "profit_factor": metrics["profit_factor"],
            "avg_trade_return_pct": metrics["avg_trade_return_pct"],
            "trade_sharpe_ratio": metrics["sharpe_ratio"],
            "portfolio_return_pct": port_res["total_return_pct"],
            "portfolio_max_drawdown_pct": port_res["max_drawdown_pct"],
            "portfolio_trades_count": port_res["portfolio_trades_count"]
        })

    grid_df = pd.DataFrame(results)

    # Sort descending by requested target metric
    sort_col = "trade_sharpe_ratio"
    if target_metric in ["total_return_pct", "portfolio_return_pct"]:
        sort_col = "portfolio_return_pct"
    elif target_metric == "profit_factor":
        sort_col = "profit_factor"
    elif target_metric == "win_rate_pct":
        sort_col = "win_rate_pct"

    if sort_col in grid_df.columns:
        grid_df.sort_values(by=sort_col, ascending=False, inplace=True)
        grid_df.reset_index(drop=True, inplace=True)

    return grid_df
