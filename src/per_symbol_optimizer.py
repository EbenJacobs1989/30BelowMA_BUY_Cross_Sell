"""
Per-Symbol Optimizer and PnL Plotter Module
Performs grid search on every individual cryptocurrency to find its optimal
timeframe, Moving Average type, lookback period, and drop percentage threshold.
Generates per-symbol trade charts with Buy/Sell markers and cumulative PnL curves.
"""

import os
import itertools
from typing import Dict, List, Any, Optional, Tuple, Union
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from src.strategy import extract_symbol_trades, generate_signals
from src.backtester import calculate_trade_metrics


def optimize_single_symbol(
    df_or_dfs: Union[pd.DataFrame, Dict[str, pd.DataFrame]],
    symbol: str,
    ma_types: List[str],
    ma_periods: List[int],
    drop_pcts: List[float],
    timeframes: Optional[List[str]] = None,
    commission_bps: float = 7.5,
    slippage_bps: float = 5.0,
    ranking_metric: str = "total_return_pct"
) -> Tuple[Dict[str, Any], pd.DataFrame]:
    """
    Optimizes timeframe and MA parameters for a single symbol.
    
    Args:
        df_or_dfs: Single DataFrame (defaults to '1d') OR dict of DataFrames by timeframe: {'1d': df, '4h': df, ...}
        symbol: Ticker symbol (e.g. 'BTC/USDT')
        ma_types: List of MA types, e.g. ['EMA', 'SMMA']
        ma_periods: Lookback periods, e.g. [20, 30, 50, 100, 150, 200]
        drop_pcts: Drop percentages below MA, e.g. [0.10, 0.15, 0.20, 0.25, 0.30]
        timeframes: Optional list of timeframes to evaluate
        commission_bps: Fee in basis points
        slippage_bps: Slippage buffer in basis points
        ranking_metric: Metric to rank configurations ('total_return_pct', 'sharpe_ratio', 'profit_factor')
        
    Returns:
        (best_params_dict, all_combinations_df)
    """
    if isinstance(df_or_dfs, pd.DataFrame):
        dfs_by_tf = {"1d": df_or_dfs}
    else:
        dfs_by_tf = df_or_dfs

    if timeframes is None:
        target_tfs = list(dfs_by_tf.keys())
    else:
        target_tfs = [tf for tf in timeframes if tf in dfs_by_tf]

    if not target_tfs:
        target_tfs = list(dfs_by_tf.keys())

    param_combos = list(itertools.product(target_tfs, ma_types, ma_periods, drop_pcts))
    records = []

    for tf, ma_type, ma_period, drop_pct in param_combos:
        df = dfs_by_tf[tf]
        trades = extract_symbol_trades(
            df=df,
            symbol=symbol,
            ma_type=ma_type,
            ma_period=ma_period,
            drop_pct=drop_pct,
            timeframe=tf,
            commission_bps=commission_bps,
            slippage_bps=slippage_bps
        )

        metrics = calculate_trade_metrics(trades)
        records.append({
            "symbol": symbol,
            "timeframe": tf,
            "ma_type": ma_type,
            "ma_period": ma_period,
            "drop_pct": drop_pct,
            "drop_pct_label": f"{int(drop_pct * 100)}%",
            "total_trades": metrics["total_trades"],
            "win_rate_pct": metrics["win_rate_pct"],
            "profit_factor": metrics["profit_factor"],
            "total_return_pct": metrics["total_return_pct"],
            "avg_trade_return_pct": metrics["avg_trade_return_pct"],
            "max_drawdown_pct": metrics["max_drawdown_pct"],
            "sharpe_ratio": metrics["sharpe_ratio"],
            "avg_bars_held": metrics["avg_bars_held"]
        })

    grid_df = pd.DataFrame(records)

    # Filtering & Ranking:
    # Prefer parameter sets with at least 1 trade; if none had trades, return first
    with_trades = grid_df[grid_df["total_trades"] > 0].copy()
    if not with_trades.empty:
        # Score prioritizing return while penalizing severe drawdowns
        if ranking_metric == "sharpe_ratio":
            with_trades.sort_values(by=["sharpe_ratio", "total_return_pct"], ascending=[False, False], inplace=True)
        elif ranking_metric == "profit_factor":
            with_trades.sort_values(by=["profit_factor", "total_return_pct"], ascending=[False, False], inplace=True)
        else:  # default total_return_pct
            with_trades.sort_values(by=["total_return_pct", "sharpe_ratio"], ascending=[False, False], inplace=True)

        best_row = with_trades.iloc[0].to_dict()
    else:
        best_row = grid_df.iloc[0].to_dict()

    return best_row, grid_df


def plot_single_symbol_pnl(
    df: pd.DataFrame,
    trades: List[Dict[str, Any]],
    symbol: str,
    ma_type: str,
    ma_period: int,
    drop_pct: float,
    metrics: Dict[str, Any],
    save_path: str,
    timeframe: str = "1d"
) -> None:
    """
    Renders a 2-panel chart:
    - Panel 1: Price action with MA line, drop threshold band, and exact Buy (▲) & Sell (▼) markers.
    - Panel 2: Cumulative Strategy Equity / PnL Curve vs. Buy & Hold Benchmark.
    """
    os.makedirs(os.path.dirname(save_path), exist_ok=True)

    sig_df = generate_signals(df, ma_type=ma_type, ma_period=ma_period, drop_pct=drop_pct)

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(13, 8), sharex=True,
        gridspec_kw={"height_ratios": [2.5, 1.2]}
    )

    clean_sym = symbol.replace(":", "/")

    # 1. Price & MA Panel
    ax1.plot(sig_df["datetime"], sig_df["close"], label=f"{clean_sym} Close", color="#37474F", linewidth=1.2, alpha=0.9)
    ax1.plot(sig_df["datetime"], sig_df["ma"], label=f"{ma_type}-{ma_period}", color="#1E88E5", linewidth=1.6)
    ax1.plot(sig_df["datetime"], sig_df["buy_threshold"], label=f"Buy Level (-{int(drop_pct*100)}%)", color="#FFA000", linestyle="--", linewidth=1.2, alpha=0.8)

    # Plot Trade Entry and Exit markers
    if trades:
        entry_dates = [pd.to_datetime(t["entry_date"]) for t in trades]
        entry_prices = [t["entry_price"] for t in trades]
        exit_dates = [pd.to_datetime(t["exit_date"]) for t in trades]
        exit_prices = [t["exit_price"] for t in trades]

        ax1.scatter(entry_dates, entry_prices, marker="^", color="#2E7D32", s=90, zorder=5, label="BUY Signal (Price <= Threshold)")
        ax1.scatter(exit_dates, exit_prices, marker="v", color="#C62828", s=90, zorder=5, label="SELL Signal (Price > MA)")

    ax1.set_ylabel("Price (USDT)", fontsize=10, fontweight="bold")
    title_str = (
        f"{clean_sym} [{timeframe}] — Optimal Configuration: {ma_type}-{ma_period} (Drop: {int(drop_pct*100)}%)\n"
        f"Return: {metrics['total_return_pct']:+.1f}% | Win Rate: {metrics['win_rate_pct']:.1f}% | "
        f"Trades: {metrics['total_trades']} | Profit Factor: {metrics['profit_factor']:.2f} | Max DD: {metrics['max_drawdown_pct']:.1f}%"
    )
    ax1.set_title(title_str, fontsize=11, fontweight="bold", pad=10)
    ax1.grid(True, linestyle="--", alpha=0.4)
    ax1.legend(loc="upper left", fontsize=8.5, framealpha=0.9)

    # 2. Cumulative PnL Curve Panel
    # Construct continuous equity timeline for the symbol
    dates_all = sig_df["datetime"].values
    cum_equity = np.ones(len(sig_df))

    # Calculate equity trajectory bar-by-bar
    if trades:
        eq_val = 1.0
        trade_idx = 0
        in_pos = False
        cur_trade = None

        for i, dt in enumerate(sig_df["datetime"]):
            dt_ts = pd.to_datetime(dt)
            if dt_ts.tzinfo is not None:
                dt_ts = dt_ts.tz_localize(None)

            if trade_idx < len(trades):
                tr = trades[trade_idx]
                t_entry = pd.to_datetime(tr["entry_date"])
                if t_entry.tzinfo is not None:
                    t_entry = t_entry.tz_localize(None)
                t_exit = pd.to_datetime(tr["exit_date"])
                if t_exit.tzinfo is not None:
                    t_exit = t_exit.tz_localize(None)

                if not in_pos and dt_ts >= t_entry:
                    in_pos = True
                    cur_trade = tr

                if in_pos:
                    # Mark-to-market
                    curr_close = sig_df["close"].iloc[i]
                    unrealized_ret = (curr_close - cur_trade["entry_price"]) / cur_trade["entry_price"]
                    cum_equity[i] = eq_val * (1.0 + unrealized_ret)

                    if dt_ts >= t_exit:
                        # Lock in realized return
                        eq_val = eq_val * (1.0 + cur_trade["net_pnl_fraction"])
                        cum_equity[i] = eq_val
                        in_pos = False
                        cur_trade = None
                        trade_idx += 1
                else:
                    cum_equity[i] = eq_val
            else:
                cum_equity[i] = eq_val

    # Buy & Hold benchmark
    bnh_equity = sig_df["close"] / sig_df["close"].iloc[0]

    ax2.plot(sig_df["datetime"], (cum_equity - 1.0) * 100.0, label="Strategy Cumulative PnL (%)", color="#2E7D32", linewidth=2.0)
    ax2.plot(sig_df["datetime"], (bnh_equity - 1.0) * 100.0, label="Buy & Hold Benchmark (%)", color="#9E9E9E", linestyle=":", linewidth=1.3)
    ax2.axhline(0, color="black", linestyle="-", linewidth=0.8, alpha=0.6)

    # Fill profit area
    ax2.fill_between(sig_df["datetime"], (cum_equity - 1.0) * 100.0, 0, where=((cum_equity - 1.0) >= 0), color="#2E7D32", alpha=0.15)
    ax2.fill_between(sig_df["datetime"], (cum_equity - 1.0) * 100.0, 0, where=((cum_equity - 1.0) < 0), color="#C62828", alpha=0.15)

    ax2.set_ylabel("Cumulative PnL (%)", fontsize=10, fontweight="bold")
    ax2.set_xlabel("Date", fontsize=10, fontweight="bold")
    ax2.grid(True, linestyle="--", alpha=0.4)
    ax2.legend(loc="upper left", fontsize=8.5, framealpha=0.9)

    plt.tight_layout()
    fig.savefig(save_path, dpi=180, bbox_inches="tight")
    plt.close(fig)
