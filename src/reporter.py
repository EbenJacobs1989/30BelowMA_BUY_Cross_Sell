"""
Reporter & Visualizer Module
Outputs formatted ASCII summary tables and publication-ready equity/drawdown charts.
"""

import os
from typing import Dict, Any, Optional
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns
from tabulate import tabulate


def print_overall_summary(
    portfolio_res: Dict[str, Any],
    symbol_summary_df: pd.DataFrame,
    ma_type: str,
    ma_period: int,
    drop_pct: float
) -> None:
    """
    Prints human-readable performance summary to stdout.
    """
    print("\n" + "=" * 80)
    print(f"30BelowMA_BUY_Cross_Sell — BACKTEST RESULTS SUMMARY")
    print(f"Parameters: MA Type = {ma_type} | Period = {ma_period} | Drop Threshold = {drop_pct*100:.1f}%")
    print("=" * 80)

    # Portfolio metrics table
    port_table = [
        ["Initial Capital", f"${portfolio_res['initial_capital']:,.2f}"],
        ["Final Portfolio Equity", f"${portfolio_res['final_equity']:,.2f}"],
        ["Total Net Profit", f"${portfolio_res['total_pnl_dollars']:,.2f}"],
        ["Total Portfolio Return", f"{portfolio_res['total_return_pct']:+.2f}%"],
        ["Portfolio Max Drawdown", f"{portfolio_res['max_drawdown_pct']:.2f}%"],
        ["Total Portfolio Trades", f"{portfolio_res['portfolio_trades_count']}"],
        ["Portfolio Win Rate", f"{portfolio_res['win_rate_pct']:.2f}%"],
        ["Portfolio Profit Factor", f"{portfolio_res['profit_factor']:.2f}"],
        ["Annualized Sharpe Ratio", f"{portfolio_res['sharpe_ratio']:.2f}"]
    ]
    print("\nPORTFOLIO PERFORMANCE:")
    print(tabulate(port_table, headers=["Metric", "Value"], tablefmt="fancy_grid"))

    # Per-symbol breakdown (Top 10 & Bottom 5)
    if not symbol_summary_df.empty:
        print("\nTOP 10 PERFORMING ASSETS (Isolated Compounded Return):")
        display_cols = ["symbol", "total_trades", "win_rate_pct", "profit_factor", "total_return_pct", "max_drawdown_pct"]
        top_10 = symbol_summary_df.head(10)[display_cols]
        print(tabulate(top_10, headers="keys", tablefmt="simple", showindex=False))

        print("\nWORST 5 PERFORMING ASSETS:")
        bottom_5 = symbol_summary_df.tail(5)[display_cols]
        print(tabulate(bottom_5, headers="keys", tablefmt="simple", showindex=False))

    print("=" * 80 + "\n")


def plot_portfolio_results(
    portfolio_res: Dict[str, Any],
    symbol_summary_df: pd.DataFrame,
    save_path: str = "results/figures/portfolio_equity.png"
) -> None:
    """
    Creates and saves a 2-panel chart: Portfolio Equity Curve & Underwater Drawdown.
    """
    eq_df = portfolio_res.get("equity_curve")
    if eq_df is None or eq_df.empty or len(eq_df) < 2:
        return

    os.makedirs(os.path.dirname(save_path), exist_ok=True)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 8), sharex=True, gridspec_kw={"height_ratios": [2.5, 1]})

    # 1. Equity Curve
    ax1.plot(eq_df["datetime"], eq_df["total_equity"], label="Portfolio Equity (USDT)", color="#1E88E5", linewidth=2.0)
    ax1.axhline(portfolio_res["initial_capital"], color="gray", linestyle="--", alpha=0.7, label="Initial Capital")
    ax1.set_ylabel("Portfolio Equity ($)", fontsize=11, fontweight="bold")
    ax1.set_title("30BelowMA_BUY_Cross_Sell — Multi-Asset Portfolio Equity", fontsize=13, fontweight="bold")
    ax1.grid(True, linestyle="--", alpha=0.5)
    ax1.legend(loc="upper left")

    # 2. Drawdown Chart
    peak = eq_df["total_equity"].cummax()
    drawdown = (eq_df["total_equity"] - peak) / peak * 100.0
    ax2.fill_between(eq_df["datetime"], drawdown, 0, color="#E53935", alpha=0.35, label="Drawdown (%)")
    ax2.plot(eq_df["datetime"], drawdown, color="#C62828", linewidth=1.2)
    ax2.set_ylabel("Drawdown (%)", fontsize=11, fontweight="bold")
    ax2.set_xlabel("Date", fontsize=11, fontweight="bold")
    ax2.grid(True, linestyle="--", alpha=0.5)
    ax2.legend(loc="lower left")

    plt.tight_layout()
    fig.savefig(save_path, dpi=200)
    plt.close(fig)


def plot_per_symbol_returns(
    symbol_summary_df: pd.DataFrame,
    save_path: str = "results/figures/symbol_returns.png"
) -> None:
    """
    Creates a bar plot comparing individual symbol returns across the top 50 universe.
    """
    if symbol_summary_df.empty:
        return

    os.makedirs(os.path.dirname(save_path), exist_ok=True)

    df_sorted = symbol_summary_df.sort_values(by="total_return_pct", ascending=True)

    plt.figure(figsize=(10, max(8, len(df_sorted) * 0.28)))
    colors = ["#2E7D32" if x > 0 else "#C62828" for x in df_sorted["total_return_pct"]]
    plt.barh(df_sorted["symbol"], df_sorted["total_return_pct"], color=colors, alpha=0.85)
    plt.axvline(0, color="black", linestyle="-", linewidth=0.8)
    plt.xlabel("Total Compounded Return (%)", fontsize=11, fontweight="bold")
    plt.title("Per-Symbol Strategy Performance Across Universe", fontsize=13, fontweight="bold")
    plt.grid(axis="x", linestyle="--", alpha=0.5)
    plt.tight_layout()
    plt.savefig(save_path, dpi=200)
    plt.close()


def plot_optimization_heatmap(
    grid_df: pd.DataFrame,
    save_path: str = "results/figures/optimization_heatmap.png"
) -> None:
    """
    Creates heatmaps of Sharpe Ratio and Total Return for MA Period vs Drop %.
    Handles multiple timeframes by showing subplots per timeframe and MA type.
    """
    if grid_df.empty or "trade_sharpe_ratio" not in grid_df.columns:
        return

    os.makedirs(os.path.dirname(save_path), exist_ok=True)

    timeframes = grid_df["timeframe"].unique() if "timeframe" in grid_df.columns else ["1d"]
    ma_types = grid_df["ma_type"].unique()

    n_rows = len(timeframes)
    n_cols = len(ma_types)

    fig, axes = plt.subplots(n_rows, n_cols, figsize=(7 * n_cols, 4.5 * n_rows), squeeze=False)

    for r, tf in enumerate(timeframes):
        for c, ma_t in enumerate(ma_types):
            sub = grid_df[(grid_df["ma_type"] == ma_t)]
            if "timeframe" in grid_df.columns:
                sub = sub[sub["timeframe"] == tf]

            if sub.empty:
                continue

            pivot = sub.pivot_table(index="ma_period", columns="drop_pct_label", values="trade_sharpe_ratio", aggfunc="max")

            sns.heatmap(pivot, annot=True, fmt=".2f", cmap="viridis", ax=axes[r, c], cbar_kws={'label': 'Sharpe Ratio'})
            axes[r, c].set_title(f"[{tf}] MA Type: {ma_t} (Sharpe Ratio)", fontsize=11, fontweight="bold")
            axes[r, c].set_xlabel("Drop % Below MA", fontsize=9, fontweight="bold")
            axes[r, c].set_ylabel("MA Period", fontsize=9, fontweight="bold")

    plt.suptitle("Strategy Optimization Grid: Sharpe Ratio Comparison Across Timeframes", fontsize=13, fontweight="bold", y=1.01)
    plt.tight_layout()
    fig.savefig(save_path, dpi=200, bbox_inches="tight")
    plt.close(fig)

