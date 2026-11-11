"""
Portfolio Simulation and Optimization Visualization Module.
Simulates multi-asset portfolios using per-symbol and global optimized parameters,
with daily mark-to-market accounting, position sizing constraints, and rich visual output.
"""

import os
from typing import Dict, List, Any, Optional, Tuple
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from src.strategy import extract_symbol_trades
from src.backtester import calculate_trade_metrics


def run_multi_asset_portfolio(
    data_dict: Dict[str, pd.DataFrame],
    symbol_configs: Dict[str, Dict[str, Any]],
    initial_capital: float = 100000.0,
    max_position_size: float = 0.10,
    max_positions: int = 10,
    commission_bps: float = 7.5,
    slippage_bps: float = 5.0
) -> Dict[str, Any]:
    """
    Simulates a multi-asset portfolio where each symbol can have custom parameters.
    Performs true daily Mark-to-Market (MTM) portfolio accounting.
    """
    # 1. Extract candidate trades for each configured symbol
    all_trades = []
    for symbol, df in data_dict.items():
        if symbol in symbol_configs:
            cfg = symbol_configs[symbol]
            trades = extract_symbol_trades(
                df=df,
                symbol=symbol,
                ma_type=cfg["ma_type"],
                ma_period=int(cfg["ma_period"]),
                drop_pct=float(cfg["drop_pct"]),
                timeframe=cfg.get("timeframe", "1d"),
                commission_bps=commission_bps,
                slippage_bps=slippage_bps
            )
            all_trades.extend(trades)

    # 2. Build daily close price matrix for MTM valuation
    all_dates = set()
    close_lookup = {}
    for symbol, df in data_dict.items():
        df_temp = df[["datetime", "close"]].copy()
        df_temp["date"] = pd.to_datetime(df_temp["datetime"]).dt.date
        close_lookup[symbol] = dict(zip(df_temp["date"], df_temp["close"]))
        all_dates.update(df_temp["date"])

    sorted_dates = sorted(list(all_dates))

    # Map trades by entry and exit date
    trades_by_entry = {}
    for tr in all_trades:
        ed = pd.to_datetime(tr["entry_date"]).date()
        trades_by_entry.setdefault(ed, []).append(tr)

    cash = initial_capital
    open_positions = []
    completed_trades = []
    daily_records = []

    for d in sorted_dates:
        # Step A: Process exits scheduled for today or earlier
        still_open = []
        for pos in open_positions:
            exit_d = pd.to_datetime(pos["trade"]["exit_date"]).date()
            if d >= exit_d:
                alloc = pos["allocated_dollars"]
                ret_frac = pos["trade"]["net_pnl_fraction"]
                pnl = alloc * ret_frac
                cash += (alloc + pnl)
                completed_trades.append({
                    **pos["trade"],
                    "allocated_dollars": round(alloc, 2),
                    "pnl_dollars": round(pnl, 2),
                    "exit_date_actual": d
                })
            else:
                still_open.append(pos)
        open_positions = still_open

        # Step B: Process entries scheduled for today
        if d in trades_by_entry:
            # Sort candidate entries on the same day by historical return or symbol stability
            day_entries = sorted(trades_by_entry[d], key=lambda t: t.get("return_pct", 0), reverse=True)
            for tr in day_entries:
                if len(open_positions) < max_positions:
                    # Current estimate of total portfolio value
                    current_est_equity = cash + sum(p["allocated_dollars"] for p in open_positions)
                    target_alloc = current_est_equity * max_position_size
                    alloc = min(target_alloc, cash)

                    if alloc >= 50.0:  # Minimum trade allocation
                        cash -= alloc
                        open_positions.append({
                            "trade": tr,
                            "allocated_dollars": alloc,
                            "entry_price": tr["entry_price"]
                        })

        # Step C: Daily Mark-to-Market
        invested_mkt_val = 0.0
        for pos in open_positions:
            sym = pos["trade"]["symbol"]
            entry_p = pos["entry_price"]
            curr_close = close_lookup.get(sym, {}).get(d, entry_p)
            invested_mkt_val += pos["allocated_dollars"] * (curr_close / entry_p)

        total_daily_equity = cash + invested_mkt_val

        daily_records.append({
            "date": pd.to_datetime(d),
            "cash": cash,
            "invested_value": invested_mkt_val,
            "portfolio_equity": total_daily_equity,
            "open_positions": len(open_positions)
        })

    daily_df = pd.DataFrame(daily_records)
    if not daily_df.empty:
        peak = daily_df["portfolio_equity"].cummax()
        daily_df["drawdown_pct"] = (daily_df["portfolio_equity"] - peak) / peak * 100.0
        max_dd = abs(float(daily_df["drawdown_pct"].min()))
        final_equity = float(daily_df["portfolio_equity"].iloc[-1])
    else:
        max_dd = 0.0
        final_equity = initial_capital

    total_return_pct = ((final_equity - initial_capital) / initial_capital) * 100.0
    trade_metrics = calculate_trade_metrics(completed_trades)

    return {
        "initial_capital": initial_capital,
        "final_equity": round(final_equity, 2),
        "total_pnl_dollars": round(final_equity - initial_capital, 2),
        "total_return_pct": round(total_return_pct, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "portfolio_trades_count": len(completed_trades),
        "win_rate_pct": trade_metrics.get("win_rate_pct", 0.0),
        "profit_factor": trade_metrics.get("profit_factor", 0.0),
        "sharpe_ratio": trade_metrics.get("sharpe_ratio", 0.0),
        "daily_df": daily_df,
        "completed_trades": completed_trades,
        "trade_metrics": trade_metrics
    }


def calculate_btc_benchmark(
    btc_df: pd.DataFrame,
    initial_capital: float = 100000.0
) -> pd.DataFrame:
    """
    Generates Bitcoin Buy & Hold benchmark equity curve over identical date span.
    """
    df = btc_df[["datetime", "close"]].copy()
    df["date"] = pd.to_datetime(df["datetime"])
    df.sort_values("date", inplace=True)
    first_close = df["close"].iloc[0]
    df["btc_equity"] = (df["close"] / first_close) * initial_capital
    peak = df["btc_equity"].cummax()
    df["btc_drawdown_pct"] = (df["btc_equity"] - peak) / peak * 100.0
    return df[["date", "btc_equity", "btc_drawdown_pct"]]


def plot_optimized_portfolio_dashboard(
    per_symbol_res: Dict[str, Any],
    global_res: Dict[str, Any],
    benchmark_df: Optional[pd.DataFrame] = None,
    save_path: str = "results/figures/portfolio_equity_optimized.png"
) -> None:
    """
    Renders a comprehensive, publication-quality 3-panel portfolio dashboard:
    1. Equity Curves (Per-Symbol Optimized vs Global Best vs BTC Benchmark)
    2. Underwater Drawdown (%) Comparison
    3. Portfolio Resource Allocation (Cash vs Invested) & Concurrent Position Count
    """
    os.makedirs(os.path.dirname(save_path), exist_ok=True)

    df_opt = per_symbol_res["daily_df"]
    df_glb = global_res["daily_df"]

    fig = plt.figure(figsize=(15, 12), constrained_layout=True)
    gs = fig.add_gridspec(3, 1, height_ratios=[2.5, 1.2, 1.3])

    ax1 = fig.add_subplot(gs[0, 0])
    ax2 = fig.add_subplot(gs[1, 0], sharex=ax1)
    ax3 = fig.add_subplot(gs[2, 0], sharex=ax1)

    # -------------------------------------------------------------
    # Panel 1: Portfolio Equity Growth Curves
    # -------------------------------------------------------------
    ret_opt = per_symbol_res['total_return_pct']
    ret_glb = global_res['total_return_pct']
    uniform_config = global_res.get("configuration", {"ma_type": "EMA", "ma_period": 20, "drop_pct": 0.30})
    uniform_label = f"{uniform_config['ma_type']}-{uniform_config['ma_period']}, {uniform_config['drop_pct']:.0%} Dip"
    timeframe = per_symbol_res.get("timeframe")
    max_positions = per_symbol_res.get("max_positions", 10)

    line_opt, = ax1.plot(
        df_opt["date"], df_opt["portfolio_equity"],
        label=f"Per-Symbol Optimized Portfolio ({ret_opt:+.1f}%)",
        color="#00C853", linewidth=2.8, zorder=5
    )

    line_glb, = ax1.plot(
        df_glb["date"], df_glb["portfolio_equity"],
        label=f"Global Best Portfolio ({uniform_label}: {ret_glb:+.1f}%)",
        color="#2979FF", linewidth=2.0, linestyle="--", zorder=4
    )

    if benchmark_df is not None and not benchmark_df.empty:
        btc_ret = ((benchmark_df["btc_equity"].iloc[-1] - per_symbol_res["initial_capital"]) / per_symbol_res["initial_capital"]) * 100.0
        ax1.plot(
            benchmark_df["date"], benchmark_df["btc_equity"],
            label=f"BTC Buy & Hold Benchmark ({btc_ret:+.1f}%)",
            color="#FF9800", linewidth=1.6, linestyle=":", alpha=0.85, zorder=3
        )

    ax1.axhline(per_symbol_res["initial_capital"], color="#757575", linestyle=":", alpha=0.7, label=f"Initial Capital (${per_symbol_res['initial_capital']:,.0f})")

    # Annotation box for final equity
    final_eq_opt = per_symbol_res["final_equity"]
    ax1.annotate(
        f"Final: ${final_eq_opt:,.0f}\nRet: {ret_opt:+.1f}%\nWin: {per_symbol_res['win_rate_pct']}%\nTrades: {per_symbol_res['portfolio_trades_count']}",
        xy=(df_opt["date"].iloc[-1], final_eq_opt),
        xytext=(0.98, 0.72),
        textcoords="axes fraction",
        ha="right",
        va="top",
        zorder=10,
        bbox=dict(boxstyle="round,pad=0.5", facecolor="#E8F5E9", edgecolor="#2E7D32", alpha=0.9),
        fontsize=10,
        fontweight="bold",
        arrowprops=dict(arrowstyle="->", color="#2E7D32", lw=1.5)
    )

    title = "AiPC Trading Laboratory — Portfolio Performance (Best Optimization Results)"
    if timeframe:
        title = f"AiPC Trading Laboratory — Portfolio Performance [{timeframe}]"
    ax1.set_title(title, fontsize=14, fontweight="bold", pad=12)
    ax1.set_ylabel("Portfolio Value (USDT)", fontsize=11, fontweight="bold")
    ax1.yaxis.set_major_formatter("${x:,.0f}")
    ax1.grid(True, linestyle="--", alpha=0.4)
    ax1.legend(loc="upper left", framealpha=0.9, fontsize=10)

    # -------------------------------------------------------------
    # Panel 2: Underwater Drawdown (%)
    # -------------------------------------------------------------
    dd_opt_min = per_symbol_res['max_drawdown_pct']
    dd_glb_min = global_res['max_drawdown_pct']

    ax2.fill_between(df_opt["date"], df_opt["drawdown_pct"], 0, color="#00C853", alpha=0.25, label=f"Per-Symbol DD (Max: -{dd_opt_min:.1f}%)")
    ax2.plot(df_opt["date"], df_opt["drawdown_pct"], color="#00C853", linewidth=1.5)

    ax2.plot(df_glb["date"], df_glb["drawdown_pct"], color="#2979FF", linewidth=1.4, linestyle="--", label=f"Global Best DD (Max: -{dd_glb_min:.1f}%)")

    if benchmark_df is not None and not benchmark_df.empty:
        btc_dd_min = abs(float(benchmark_df["btc_drawdown_pct"].min()))
        ax2.plot(benchmark_df["date"], benchmark_df["btc_drawdown_pct"], color="#FF9800", linewidth=1.0, linestyle=":", alpha=0.7, label=f"BTC DD (Max: -{btc_dd_min:.1f}%)")

    ax2.set_ylabel("Drawdown (%)", fontsize=11, fontweight="bold")
    ax2.yaxis.set_major_formatter("{x:.0f}%")
    ax2.grid(True, linestyle="--", alpha=0.4)
    ax2.legend(loc="lower left", framealpha=0.9, fontsize=9)

    # -------------------------------------------------------------
    # Panel 3: Capital Allocation & Concurrent Open Positions
    # -------------------------------------------------------------
    ax3_twin = ax3.twinx()

    # Stacked area for Cash vs Invested
    ax3.stackplot(
        df_opt["date"],
        df_opt["cash"],
        df_opt["invested_value"],
        labels=["Cash Reserve", "Active Crypto Exposure"],
        colors=["#ECEFF1", "#81C784"],
        alpha=0.85
    )
    ax3.set_ylabel("Capital Split ($)", fontsize=11, fontweight="bold")
    ax3.yaxis.set_major_formatter("${x:,.0f}")
    ax3.grid(True, linestyle="--", alpha=0.4)
    ax3.legend(loc="upper left", framealpha=0.9, fontsize=9)

    # Twin axis: Active positions count
    ax3_twin.plot(df_opt["date"], df_opt["open_positions"], color="#6A1B9A", linewidth=1.6, label=f"Open Position Slots (Max: {max_positions})")
    ax3_twin.axhline(max_positions, color="#6A1B9A", linestyle=":", alpha=0.5)
    ax3_twin.set_ylabel("Active Positions (Count)", color="#6A1B9A", fontsize=11, fontweight="bold")
    ax3_twin.tick_params(axis="y", labelcolor="#6A1B9A")
    ax3_twin.set_ylim(0, max_positions + 2)
    ax3_twin.legend(loc="upper right", framealpha=0.9, fontsize=9)

    ax3.set_xlabel("Date", fontsize=11, fontweight="bold")
    date_locator = mdates.AutoDateLocator(minticks=4, maxticks=8)
    ax3.xaxis.set_major_locator(date_locator)
    ax3.xaxis.set_major_formatter(mdates.ConciseDateFormatter(date_locator))

    fig.savefig(save_path, dpi=220)
    plt.close(fig)

