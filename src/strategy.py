"""
Strategy Signal Generation Module
Implements:
- BUY: Price <= MA * (1 - drop_pct)
- SELL: Position held AND Price > MA (Crosses above MA)
"""

from typing import Dict, Any, List, Optional
import pandas as pd
import numpy as np

from src.indicators import calculate_ma


def generate_signals(
    df: pd.DataFrame,
    ma_type: str = "EMA",
    ma_period: int = 50,
    drop_pct: float = 0.20
) -> pd.DataFrame:
    """
    Computes indicators and generates trade entry/exit signals.
    
    Args:
        df: DataFrame containing at least ['open', 'high', 'low', 'close', 'datetime']
        ma_type: 'EMA' or 'SMMA'
        ma_period: Lookback period for MA
        drop_pct: Threshold fraction below MA (e.g. 0.20 = 20% below MA)
        
    Returns:
        DataFrame augmented with:
        - 'ma': computed moving average
        - 'buy_threshold': ma * (1 - drop_pct)
        - 'distance_to_ma_pct': (close - ma) / ma
        - 'raw_buy_condition': close <= buy_threshold
        - 'raw_sell_condition': close > ma
    """
    df_out = df.copy()

    # Calculate Moving Average
    df_out["ma"] = calculate_ma(df_out["close"], ma_type=ma_type, period=ma_period)

    # Threshold for entering BUY
    df_out["buy_threshold"] = df_out["ma"] * (1.0 - drop_pct)
    df_out["distance_to_ma_pct"] = (df_out["close"] - df_out["ma"]) / df_out["ma"]

    # Entry condition: price drops at least drop_pct below MA
    df_out["raw_buy_condition"] = df_out["close"] <= df_out["buy_threshold"]

    # Exit condition: price closes back above MA
    df_out["raw_sell_condition"] = df_out["close"] > df_out["ma"]

    return df_out


def extract_symbol_trades(
    df: pd.DataFrame,
    symbol: str,
    ma_type: str = "EMA",
    ma_period: int = 50,
    drop_pct: float = 0.20,
    timeframe: str = "1d",
    commission_bps: float = 7.5,
    slippage_bps: float = 5.0
) -> List[Dict[str, Any]]:
    """
    Simulates trades for a single symbol based on stateful position tracking.
    Guarantees that once bought, a position can only be closed when price moves above MA.
    
    Args:
        df: OHLCV DataFrame
        symbol: Ticker symbol
        ma_type: 'EMA' or 'SMMA'
        ma_period: MA period
        drop_pct: Drop threshold
        timeframe: Bar timeframe (e.g. '1d', '4h', '1h', '15m')
        commission_bps: Commission in basis points (7.5 bps = 0.075%)
        slippage_bps: Slippage buffer in basis points
        
    Returns:
        List of completed trade dictionaries.
    """
    if len(df) < ma_period + 5:
        return []

    signals_df = generate_signals(df, ma_type=ma_type, ma_period=ma_period, drop_pct=drop_pct)

    fee_mult = (commission_bps + slippage_bps) / 10000.0

    dts = pd.to_datetime(signals_df["datetime"])
    if hasattr(dts.dt, "tz") and dts.dt.tz is not None:
        dts = dts.dt.tz_localize(None)

    closes = signals_df["close"].to_numpy(dtype=float)
    dates = dts.values
    mas = signals_df["ma"].to_numpy(dtype=float)
    buys = signals_df["raw_buy_condition"].to_numpy(dtype=bool)
    sells = signals_df["raw_sell_condition"].to_numpy(dtype=bool)

    trades = []
    in_position = False
    entry_idx = 0
    entry_price = 0.0

    # Iterate chronologically through bars (after MA warmup)
    for i in range(ma_period, len(closes)):
        if not in_position:
            # Check Buy Condition: Price drops drop_pct below MA
            if buys[i]:
                in_position = True
                entry_idx = i
                # Incorporate buy slippage/fee into effective cost basis
                entry_price = closes[i] * (1.0 + fee_mult)
        else:
            # Check Sell Condition: Position is only allowed to be sold if price moves ABOVE MA
            if sells[i]:
                exit_price = closes[i] * (1.0 - fee_mult)
                pnl_pct = (exit_price - entry_price) / entry_price
                bars_held = i - entry_idx

                trades.append({
                    "symbol": symbol,
                    "entry_date": pd.Timestamp(dates[entry_idx]),
                    "entry_price": round(entry_price, 6),
                    "exit_date": pd.Timestamp(dates[i]),
                    "exit_price": round(exit_price, 6),
                    "bars_held": bars_held,
                    "return_pct": round(pnl_pct * 100.0, 3),
                    "net_pnl_fraction": pnl_pct,
                    "is_winner": bool(pnl_pct > 0),
                    "entry_ma": round(float(mas[entry_idx]), 6),
                    "exit_ma": round(float(mas[i]), 6),
                    "ma_type": ma_type,
                    "ma_period": ma_period,
                    "drop_pct": drop_pct,
                    "timeframe": timeframe
                })

                in_position = False

    return trades

