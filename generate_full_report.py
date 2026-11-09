#!/usr/bin/env python3
"""
Combined PDF report generator for the 30BelowMA BUY Cross Sell project.
It collects:
  * Per‑symbol best‑parameter table (CSV -> markdown -> table image)
  * Top‑10 PnL comparison chart
  * Portfolio equity chart (per‑symbol vs global vs BTC)
  * Time‑frame Sharpe heat‑map (generated previously)
  * Drawdown heat‑map (max drawdown per symbol & timeframe)
  * Return correlation matrix (for a chosen timeframe, default '1h')
All figures and tables are compiled into a single PDF using matplotlib's PdfPages.
"""

import os
import glob
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

# Optional nicer heatmaps with seaborn
try:
    import seaborn as sns
    _SEABORN = True
except Exception:
    _SEABORN = False

RESULTS_DIR = 'results'
REPORT_DIR = os.path.join(RESULTS_DIR, 'trader_report')
os.makedirs(REPORT_DIR, exist_ok=True)

pdf_path = os.path.join(REPORT_DIR, 'full_trader_report.pdf')

# Helper to add a figure to the PDF
def add_fig(pdf, fig, title=None):
    if title:
        fig.suptitle(title, fontsize=14, fontweight='bold')
    pdf.savefig(fig, bbox_inches='tight')
    plt.close(fig)

with PdfPages(pdf_path) as pdf:
    # ------------------------------------------------------------
    # 1. Per‑symbol best‑parameter table (as an image)
    # ------------------------------------------------------------
    best_params_csv = os.path.join(RESULTS_DIR, 'per_symbol_best_parameters.csv')
    if os.path.exists(best_params_csv):
        df = pd.read_csv(best_params_csv)
        # Limit columns for readability
        display_cols = ['symbol', 'timeframe', 'ma_type', 'ma_period', 'drop_pct',
                         'total_trades', 'win_rate_pct', 'profit_factor',
                         'total_return_pct', 'max_drawdown_pct', 'sharpe_ratio']
        df_display = df[display_cols].copy()
        # Create a matplotlib table figure
        fig, ax = plt.subplots(figsize=(12, max(2, len(df_display) * 0.2)))
        ax.axis('off')
        tbl = ax.table(cellText=df_display.values,
                       colLabels=df_display.columns,
                       cellLoc='center',
                       loc='center')
        tbl.auto_set_font_size(False)
        tbl.set_fontsize(8)
        tbl.scale(1, 1.5)
        add_fig(pdf, fig, title='Per‑Symbol Best Parameters')
    else:
        print('Best‑parameter CSV not found')

    # ------------------------------------------------------------
    # 2. Top‑10 PnL comparison chart
    # ------------------------------------------------------------
    top10_path = os.path.join(RESULTS_DIR, 'figures', 'top_10_symbols_pnl_comparison.png')
    if os.path.exists(top10_path):
        img = plt.imread(top10_path)
        fig, ax = plt.subplots(figsize=(10, 6))
        ax.imshow(img)
        ax.axis('off')
        add_fig(pdf, fig, title='Top‑10 Symbols – Cumulative Returns')
    else:
        print('Top‑10 chart not found')

    # ------------------------------------------------------------
    # 3. Portfolio equity chart (optimized vs global vs BTC)
    # ------------------------------------------------------------
    portfolio_eq_path = os.path.join(RESULTS_DIR, 'figures', 'portfolio_equity_optimized.png')
    if os.path.exists(portfolio_eq_path):
        img = plt.imread(portfolio_eq_path)
        fig, ax = plt.subplots(figsize=(10, 6))
        ax.imshow(img)
        ax.axis('off')
        add_fig(pdf, fig, title='Portfolio Equity Comparison')
    else:
        print('Portfolio equity chart not found')

    # ------------------------------------------------------------
    # 4. Time‑frame Sharpe heat‑map (already generated)
    # ------------------------------------------------------------
    heatmap_path = os.path.join(REPORT_DIR, 'timeframe_sharpe_heatmap.png')
    if os.path.exists(heatmap_path):
        img = plt.imread(heatmap_path)
        fig, ax = plt.subplots(figsize=(12, 8))
        ax.imshow(img)
        ax.axis('off')
        add_fig(pdf, fig, title='Sharpe Ratio – Symbol vs Timeframe')
    else:
        print('Sharpe heat‑map not found')

    # ------------------------------------------------------------
    # 5. Drawdown heat‑map (max drawdown per symbol & timeframe)
    # ------------------------------------------------------------
    grid_files = glob.glob(os.path.join(REPORT_DIR, '..', 'per_symbol_opt', '*_grid.csv'))
    records = []
    for path in grid_files:
        symbol = os.path.basename(path).replace('_grid.csv', '')
        try:
            df = pd.read_csv(path)
        except Exception:
            continue
        if 'timeframe' not in df.columns or 'max_drawdown_pct' not in df.columns:
            continue
        for tf, grp in df.groupby('timeframe'):
            # pick the row with lowest drawdown (i.e., highest negative value is worse, so take min absolute)
            best = grp.loc[grp['max_drawdown_pct'].idxmin()]
            records.append({
                'symbol': symbol,
                'timeframe': tf,
                'max_drawdown_pct': best['max_drawdown_pct']
            })
    if records:
        dd_df = pd.DataFrame.from_records(records)
        pivot_dd = dd_df.pivot(index='symbol', columns='timeframe', values='max_drawdown_pct')
        pivot_dd = pivot_dd.sort_index()
        fig, ax = plt.subplots(figsize=(10, max(6, len(pivot_dd) * 0.25)))
        if _SEABORN:
            sns.heatmap(pivot_dd, cmap='YlOrRd', annot=True, fmt=".2f", linewidths=0.5, ax=ax)
        else:
            im = ax.imshow(pivot_dd, aspect='auto', cmap='YlOrRd', interpolation='nearest')
            plt.colorbar(im, ax=ax, label='Max Drawdown %')
            ax.set_xticks(range(len(pivot_dd.columns)))
            ax.set_xticklabels(pivot_dd.columns, rotation=45, ha='right')
            ax.set_yticks(range(len(pivot_dd.index)))
            ax.set_yticklabels(pivot_dd.index)
            for i in range(pivot_dd.shape[0]):
                for j in range(pivot_dd.shape[1]):
                    val = pivot_dd.iloc[i, j]
                    ax.text(j, i, f"{val:.2f}" if not pd.isna(val) else "‑", ha='center', va='center', color='black')
        add_fig(pdf, fig, title='Max Drawdown % – Symbol vs Timeframe')
    else:
        print('No drawdown data found')

    # ------------------------------------------------------------
    # 6. Return correlation matrix (default timeframe = '1h')
    # ------------------------------------------------------------
    # Load all symbols for the chosen timeframe
    target_tf = '1h'
    from src.data_loader import load_all_timeframes_data
    all_tf_data = load_all_timeframes_data(cache_dir=os.path.join('data', 'raw'), timeframes=[target_tf])
    tf_data = all_tf_data.get(target_tf, {})
    # Compute daily returns (using close price) for each symbol
    returns = {}
    for sym, df in tf_data.items():
        if 'close' in df.columns:
            # Ensure datetime index
            df = df.copy()
            if not isinstance(df.index, pd.DatetimeIndex):
                df.index = pd.to_datetime(df['timestamp'], errors='coerce')
            df = df.sort_index()
            returns[sym] = df['close'].pct_change().dropna()
    if returns:
        ret_df = pd.DataFrame(returns)
        corr = ret_df.corr()
        fig, ax = plt.subplots(figsize=(12, 10))
        if _SEABORN:
            sns.heatmap(corr, cmap='coolwarm', annot=True, fmt=".2f", linewidths=0.5, ax=ax)
        else:
            im = ax.imshow(corr, cmap='coolwarm', interpolation='nearest')
            plt.colorbar(im, ax=ax, label='Correlation')
            ax.set_xticks(range(len(corr.columns)))
            ax.set_xticklabels(corr.columns, rotation=90)
            ax.set_yticks(range(len(corr.index)))
            ax.set_yticklabels(corr.index)
            for i in range(corr.shape[0]):
                for j in range(corr.shape[1]):
                    val = corr.iloc[i, j]
                    ax.text(j, i, f"{val:.2f}", ha='center', va='center', color='black')
        add_fig(pdf, fig, title=f'Return Correlation Matrix – Timeframe {target_tf}')
    else:
        print('No return data for correlation matrix')

print(f'Combined PDF report generated at {pdf_path}')
