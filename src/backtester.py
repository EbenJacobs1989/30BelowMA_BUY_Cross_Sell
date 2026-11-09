"""
Backtesting Engine Module
Simulates individual symbol performance as well as multi-asset portfolio execution,
enforcing maximum position sizing constraints and cash management.
"""

import os
from typing import Dict, List, Any, Optional
import pandas as pd
import numpy as np

from src.strategy import extract_symbol_trades


def calculate_trade_metrics(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Computes performance statistics for a list of trades.
    """
    if not trades:
        return {
            "total_trades": 0,
            "win_rate_pct": 0.0,
            "profit_factor": 0.0,
            "total_return_pct": 0.0,
            "avg_trade_return_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "avg_bars_held": 0.0,
            "sharpe_ratio": 0.0
        }

    df_t = pd.DataFrame(trades)
    returns = df_t["net_pnl_fraction"].values

    total_trades = len(returns)
    wins = returns[returns > 0]
    losses = returns[returns < 0]

    win_rate = (len(wins) / total_trades) * 100.0 if total_trades > 0 else 0.0

    gross_profit = wins.sum() if len(wins) > 0 else 0.0
    gross_loss = abs(losses.sum()) if len(losses) > 0 else 0.0
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)

    # Cumulative equity curve from isolated 1-unit trade compounding
    cum_equity = np.cumprod(1.0 + returns)
    peak = np.maximum.accumulate(cum_equity)
    drawdowns = (cum_equity - peak) / peak
    max_dd = abs(float(drawdowns.min())) * 100.0 if len(drawdowns) > 0 else 0.0

    total_ret = (cum_equity[-1] - 1.0) * 100.0 if len(cum_equity) > 0 else 0.0
    avg_ret = float(returns.mean()) * 100.0 if len(returns) > 0 else 0.0
    avg_bars = float(df_t["bars_held"].mean()) if "bars_held" in df_t else 0.0

    # Trade-level pseudo-Sharpe (annualized assuming 365 daily bars / avg duration)
    if len(returns) > 1 and np.std(returns) > 0:
        trades_per_year = max(1.0, 365.0 / (avg_bars + 1e-4))
        sharpe = (np.mean(returns) / np.std(returns)) * np.sqrt(trades_per_year)
    else:
        sharpe = 0.0

    return {
        "total_trades": total_trades,
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": round(float(profit_factor), 2),
        "total_return_pct": round(float(total_ret), 2),
        "avg_trade_return_pct": round(float(avg_ret), 2),
        "max_drawdown_pct": round(float(max_dd), 2),
        "avg_bars_held": round(float(avg_bars), 1),
        "sharpe_ratio": round(float(sharpe), 2)
    }


class Backtester:
    """
    Orchestrates per-symbol backtesting and unified portfolio-level simulation.
    """

    def __init__(
        self,
        data_dict: Dict[str, pd.DataFrame],
        initial_capital: float = 100000.0,
        max_position_size: float = 0.10,
        max_positions: int = 10,
        commission_bps: float = 7.5,
        slippage_bps: float = 5.0
    ):
        self.data_dict = data_dict
        self.initial_capital = initial_capital
        self.max_position_size = max_position_size
        self.max_positions = max_positions
        self.commission_bps = commission_bps
        self.slippage_bps = slippage_bps

    def run_per_symbol_backtest(
        self,
        ma_type: str = "EMA",
        ma_period: int = 50,
        drop_pct: float = 0.20,
        timeframe: str = "1d",
        save_dir: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Runs strategy independently on every symbol in universe, calculates individual stats,
        and saves per-symbol trade logs.
        """
        if save_dir:
            os.makedirs(save_dir, exist_ok=True)

        symbol_results = {}
        all_trades = []

        for symbol, df in self.data_dict.items():
            trades = extract_symbol_trades(
                df=df,
                symbol=symbol,
                ma_type=ma_type,
                ma_period=ma_period,
                drop_pct=drop_pct,
                timeframe=timeframe,
                commission_bps=self.commission_bps,
                slippage_bps=self.slippage_bps
            )

            metrics = calculate_trade_metrics(trades)
            metrics["symbol"] = symbol

            clean_sym = symbol.replace("/", "_").replace(":", "_")
            if save_dir:
                trades_df = pd.DataFrame(trades)
                trades_path = os.path.join(save_dir, f"{clean_sym}_trades.csv")
                trades_df.to_csv(trades_path, index=False)

            symbol_results[symbol] = {
                "metrics": metrics,
                "trades": trades
            }
            all_trades.extend(trades)

        summary_df = pd.DataFrame([res["metrics"] for res in symbol_results.values()])
        if not summary_df.empty:
            summary_df.sort_values(by="total_return_pct", ascending=False, inplace=True)
            summary_df.reset_index(drop=True, inplace=True)

        return {
            "symbol_results": symbol_results,
            "summary_df": summary_df,
            "all_trades": all_trades
        }

    def run_portfolio_simulation(
        self,
        ma_type: str = "EMA",
        ma_period: int = 50,
        drop_pct: float = 0.20,
        timeframe: str = "1d"
    ) -> Dict[str, Any]:
        """
        Executes a chronological event-driven portfolio simulation across all 50 symbols.
        Strictly enforces max_position_size and available cash capacity.
        """
        # Collect all completed trade proposals from universe
        per_symbol_run = self.run_per_symbol_backtest(
            ma_type=ma_type,
            ma_period=ma_period,
            drop_pct=drop_pct,
            timeframe=timeframe,
            save_dir=None
        )
        all_trades = per_symbol_run["all_trades"]

        if not all_trades:
            return {
                "initial_capital": self.initial_capital,
                "final_equity": self.initial_capital,
                "total_return_pct": 0.0,
                "portfolio_trades_count": 0,
                "max_drawdown_pct": 0.0,
                "win_rate_pct": 0.0,
                "profit_factor": 0.0,
                "sharpe_ratio": 0.0,
                "equity_curve": pd.DataFrame()
            }

        # Sort candidate trade opportunities chronologically by entry date
        all_trades.sort(key=lambda t: t["entry_date"])

        cash = self.initial_capital
        active_positions = []  # list of open positions
        completed_portfolio_trades = []
        equity_records = []

        # Convert trade entries and exits into chronological events
        events = []
        for tr in all_trades:
            events.append({
                "time": tr["entry_date"],
                "type": "ENTRY_SIGNAL",
                "trade_data": tr
            })
            events.append({
                "time": tr["exit_date"],
                "type": "EXIT_SIGNAL",
                "trade_data": tr
            })

        # Sort events by time; on exact tie, execute EXIT before ENTRY to free up capital
        events.sort(key=lambda x: (x["time"], 0 if x["type"] == "EXIT_SIGNAL" else 1))

        current_capital = self.initial_capital

        for ev in events:
            ev_type = ev["type"]
            tr = ev["trade_data"]

            if ev_type == "EXIT_SIGNAL":
                # Find matching active position
                matched = None
                for pos in active_positions:
                    if pos["trade_data"]["symbol"] == tr["symbol"] and pos["trade_data"]["entry_date"] == tr["entry_date"]:
                        matched = pos
                        break

                if matched:
                    active_positions.remove(matched)
                    allocated_dollars = matched["allocated_dollars"]
                    ret_fraction = tr["net_pnl_fraction"]
                    pnl_dollars = allocated_dollars * ret_fraction
                    returned_capital = allocated_dollars + pnl_dollars
                    cash += returned_capital

                    completed_portfolio_trades.append({
                        **tr,
                        "allocated_dollars": round(allocated_dollars, 2),
                        "pnl_dollars": round(pnl_dollars, 2),
                        "exit_portfolio_cash": round(cash, 2)
                    })

            elif ev_type == "ENTRY_SIGNAL":
                # Check slot and capital availability
                if len(active_positions) < self.max_positions:
                    # Target allocation = min(max_position_size * total_equity, available_cash)
                    total_portfolio_equity = cash + sum(p["allocated_dollars"] for p in active_positions)
                    target_alloc = total_portfolio_equity * self.max_position_size

                    alloc = min(target_alloc, cash)
                    if alloc >= 50.0:  # Minimum viable order size
                        cash -= alloc
                        active_positions.append({
                            "trade_data": tr,
                            "allocated_dollars": alloc,
                            "entry_time": tr["entry_date"]
                        })

            # Record portfolio equity checkpoint
            total_equity = cash + sum(p["allocated_dollars"] for p in active_positions)
            equity_records.append({
                "datetime": ev["time"],
                "cash": cash,
                "open_positions": len(active_positions),
                "total_equity": total_equity
            })

        # Calculate final equity metrics
        final_equity = cash + sum(p["allocated_dollars"] for p in active_positions)
        total_pnl_pct = ((final_equity - self.initial_capital) / self.initial_capital) * 100.0

        equity_df = pd.DataFrame(equity_records)
        if not equity_df.empty:
            equity_df.drop_duplicates(subset=["datetime"], keep="last", inplace=True)
            equity_df.sort_values("datetime", inplace=True)
            peak = equity_df["total_equity"].cummax()
            dd = (equity_df["total_equity"] - peak) / peak
            max_dd = abs(float(dd.min())) * 100.0
        else:
            max_dd = 0.0

        port_metrics = calculate_trade_metrics(completed_portfolio_trades)

        return {
            "initial_capital": self.initial_capital,
            "final_equity": round(final_equity, 2),
            "total_pnl_dollars": round(final_equity - self.initial_capital, 2),
            "total_return_pct": round(total_pnl_pct, 2),
            "portfolio_trades_count": len(completed_portfolio_trades),
            "win_rate_pct": port_metrics["win_rate_pct"],
            "profit_factor": port_metrics["profit_factor"],
            "max_drawdown_pct": round(max_dd, 2),
            "sharpe_ratio": port_metrics["sharpe_ratio"],
            "completed_trades": completed_portfolio_trades,
            "equity_curve": equity_df
        }

