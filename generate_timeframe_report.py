#!/usr/bin/env python3
"""
Generate a consolidated report comparing optimization results across timeframes.
The script reads per‑symbol grid CSV files produced by `run_per_symbol_optimization.py`
(which are located in `results/per_symbol_opt/`), extracts the best metric per timeframe
for each symbol, and creates:
  * `timeframe_comparison.csv` – a table with one row per symbol‑timeframe containing
    key performance metrics (Sharpe, total return, win rate, profit factor).
  * `timeframe_sharpe_heatmap.png` – a heat‑map visualising Sharpe ratios across
    symbols (rows) and timeframes (columns).
This provides a professional trader with a quick view of which timeframes work
best for each asset and a global overview of performance.
"""

import os
import glob
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

# Attempt to use seaborn for nicer heatmaps; fallback to plain matplotlib if unavailable.
try:
    import seaborn as sns
    _SEABORN = True
except Exception:
    _SEABORN = False

RESULTS_DIR = os.path.join('results')
PER_SYMBOL_OPT_DIR = os.path.join(RESULTS_DIR, 'per_symbol_opt')
REPORT_DIR = os.path.join(RESULTS_DIR, 'trader_report')
os.makedirs(REPORT_DIR, exist_ok=True)

# Collect all grid CSV files (pattern: *_grid.csv)
grid_files = glob.glob(os.path.join(PER_SYMBOL_OPT_DIR, '*_grid.csv'))
if not grid_files:
    print('No grid files found – ensure per‑symbol optimization was run.')
    exit(0)

records = []  # will hold rows for the comparison CSV

for grid_path in grid_files:
    symbol = os.path.basename(grid_path).replace('_grid.csv', '')
    try:
        df = pd.read_csv(grid_path)
    except Exception as e:
        print(f'Failed to read {grid_path}: {e}')
        continue
    # Ensure expected columns exist; rename if needed.
    # Typical columns: timeframe, ma_type, ma_period, drop_pct, sharpe_ratio, total_return_pct, win_rate_pct, profit_factor, total_trades
    required = ['timeframe', 'sharpe_ratio', 'total_return_pct', 'win_rate_pct', 'profit_factor']
    if not all(col in df.columns for col in required):
        # Try alternative column names (e.g., 'Sharpe', 'Total Return %')
        # Skip if critical data missing.
        continue
    # For each timeframe, pick the row with highest Sharpe (or total return if Sharpe missing)
    for tf, grp in df.groupby('timeframe'):
        # Choose best row by Sharpe ratio; fallback to total_return_pct
        if 'sharpe_ratio' in grp.columns and not grp['sharpe_ratio'].isnull().all():
            best = grp.loc[grp['sharpe_ratio'].idxmax()]
        else:
            best = grp.loc[grp['total_return_pct'].idxmax()]
        records.append({
            'symbol': symbol,
            'timeframe': tf,
            'sharpe_ratio': best.get('sharpe_ratio'),
            'total_return_pct': best.get('total_return_pct'),
            'win_rate_pct': best.get('win_rate_pct'),
            'profit_factor': best.get('profit_factor'),
            'total_trades': best.get('total_trades', np.nan)
        })

# Build DataFrame
comp_df = pd.DataFrame.from_records(records)
# Save CSV
csv_path = os.path.join(REPORT_DIR, 'timeframe_comparison.csv')
comp_df.to_csv(csv_path, index=False)
print(f'Saved timeframe comparison CSV to {csv_path}')

# Pivot for heatmap: symbols x timeframes → Sharpe
pivot = comp_df.pivot(index='symbol', columns='timeframe', values='sharpe_ratio')
# Order symbols alphabetically for reproducibility
pivot = pivot.sort_index()
# Plot heatmap
plt.figure(figsize=(10, max(6, len(pivot) * 0.25)))
if _SEABORN:
    sns.heatmap(pivot, cmap='RdYlGn', annot=True, fmt=".2f", linewidths=0.5)
else:
    im = plt.imshow(pivot, aspect='auto', cmap='RdYlGn', interpolation='nearest')
    plt.colorbar(im, label='Sharpe Ratio')
    plt.xticks(ticks=range(len(pivot.columns)), labels=pivot.columns, rotation=45, ha='right')
    plt.yticks(ticks=range(len(pivot.index)), labels=pivot.index)
    # Add text annotations manually for each cell
    for i in range(pivot.shape[0]):
        for j in range(pivot.shape[1]):
            val = pivot.iloc[i, j]
            plt.text(j, i, f"{val:.2f}" if not pd.isna(val) else "‑", ha='center', va='center', color='black')
plt.title('Sharpe Ratio per Symbol and Timeframe')
plt.tight_layout()
heatmap_path = os.path.join(REPORT_DIR, 'timeframe_sharpe_heatmap.png')
plt.savefig(heatmap_path, dpi=150)
plt.close()
print(f'Saved Sharpe heatmap to {heatmap_path}')

