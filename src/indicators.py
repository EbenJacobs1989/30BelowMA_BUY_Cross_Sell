"""
Technical Indicators Module
Implements vectorized Moving Averages:
- Exponential Moving Average (EMA)
- Smoothed Moving Average (SMMA / Wilder's RMA)
"""

import pandas as pd
import numpy as np


def calculate_ema(series: pd.Series, period: int) -> pd.Series:
    """
    Calculates Exponential Moving Average (EMA).
    Smoothing factor alpha = 2 / (period + 1).
    """
    if len(series) == 0:
        return series
    return series.ewm(span=period, adjust=False).mean()


def calculate_smma(series: pd.Series, period: int) -> pd.Series:
    """
    Calculates Smoothed Moving Average (SMMA / Wilder's RMA).
    Mathematically equivalent to exponential smoothing with alpha = 1 / period.
    Matches standard MetaTrader / TradingView SMMA.
    """
    if len(series) == 0:
        return series
    return series.ewm(alpha=1.0 / period, adjust=False).mean()


def calculate_ma(series: pd.Series, ma_type: str, period: int) -> pd.Series:
    """
    Unified Moving Average Dispatcher.
    
    Args:
        series: Price series (e.g., Close)
        ma_type: 'EMA' or 'SMMA' (case-insensitive)
        period: Lookback window length
        
    Returns:
        pd.Series containing computed moving average values.
    """
    ma_type_clean = str(ma_type).strip().upper()
    
    if period <= 0:
        raise ValueError(f"Moving average period must be positive, got {period}")
        
    if ma_type_clean == "EMA":
        return calculate_ema(series, period)
    elif ma_type_clean == "SMMA":
        return calculate_smma(series, period)
    elif ma_type_clean == "SMA":
        return series.rolling(window=period, min_periods=1).mean()
    else:
        raise ValueError(f"Unsupported ma_type: '{ma_type}'. Supported types: 'EMA', 'SMMA', 'SMA'")

