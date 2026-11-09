"""
Data Loader Module
Fetches and caches top 50 cryptocurrency pairs by volume from Binance via CCXT.
Filters out stablecoins and leveraged tokens to focus on genuine crypto assets.
Supports multiple timeframes: 1d, 4h, 1h, 15m.
"""

import os
import json
import time
import logging
from typing import List, Dict, Optional
from datetime import datetime, timedelta, timezone

import pandas as pd
from tqdm import tqdm
import ccxt

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

STABLE_AND_FIAT_CURRENCIES = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "EUR", "GBP", "TRY", "USDP", "USDD", "AEUR"
}

SUPPORTED_TIMEFRAMES = ["1d", "4h", "1h", "15m"]

DEFAULT_LOOKBACK_DAYS = {
    "1d": 730,   # 2 years daily (~730 bars)
    "4h": 365,   # 1 year 4-hour (~2,190 bars)
    "1h": 90,    # 3 months hourly (~2,160 bars)
    "15m": 30    # 1 month 15-minute (~2,880 bars)
}


def get_binance_exchange() -> ccxt.binance:
    return ccxt.binance({
        "enableRateLimit": True,
        "options": {"defaultType": "spot"}
    })


def get_top_50_symbols(
    exchange: Optional[ccxt.binance] = None,
    limit: int = 50,
    quote: str = "USDT",
    universe_file: Optional[str] = None
) -> List[str]:
    """
    Identifies top N pairs by 24h quote volume, filtering out stable-to-stable and leveraged tokens.
    """
    if exchange is None:
        exchange = get_binance_exchange()

    logger.info(f"Loading spot markets from {exchange.id}...")
    exchange.load_markets()
    tickers = exchange.fetch_tickers()

    eligible = []
    for symbol, ticker in tickers.items():
        market = exchange.markets.get(symbol)
        if not market or not market.get("spot") or not market.get("active"):
            continue

        base = market.get("base")
        quote_cur = market.get("quote")

        # Must match quote currency (e.g., USDT)
        if quote_cur != quote:
            continue

        # Filter out stablecoins vs stablecoins
        if base in STABLE_AND_FIAT_CURRENCIES:
            continue

        # Filter out leveraged / token derivatives (UP/DOWN/BEAR/BULL)
        if any(base.endswith(sfx) for sfx in ["UP", "DOWN", "BEAR", "BULL"]):
            continue

        quote_vol = ticker.get("quoteVolume", 0) or 0
        eligible.append({
            "symbol": symbol,
            "base": base,
            "quote": quote_cur,
            "quote_volume": quote_vol
        })

    # Sort descending by 24h trading volume
    eligible.sort(key=lambda x: x["quote_volume"], reverse=True)
    top_symbols = [item["symbol"] for item in eligible[:limit]]

    logger.info(f"Selected top {len(top_symbols)} symbols by 24h volume.")

    if universe_file:
        os.makedirs(os.path.dirname(universe_file), exist_ok=True)
        with open(universe_file, "w") as f:
            json.dump({
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "quote": quote,
                "symbols": top_symbols,
                "details": eligible[:limit]
            }, f, indent=2)
        logger.info(f"Saved universe list to {universe_file}")

    return top_symbols


def fetch_ohlcv_history(
    exchange: ccxt.binance,
    symbol: str,
    timeframe: str = "1d",
    lookback_days: Optional[int] = None
) -> pd.DataFrame:
    """
    Paginates historical OHLCV data from Binance for a single symbol and timeframe.
    """
    if lookback_days is None:
        lookback_days = DEFAULT_LOOKBACK_DAYS.get(timeframe, 180)

    now = datetime.now(timezone.utc)
    since = now - timedelta(days=lookback_days)
    since_ms = int(since.timestamp() * 1000)

    all_ohlcv = []
    limit = 1000
    current_since = since_ms

    while True:
        try:
            ohlcv = exchange.fetch_ohlcv(symbol, timeframe=timeframe, since=current_since, limit=limit)
            if not ohlcv:
                break

            all_ohlcv.extend(ohlcv)

            if len(ohlcv) < limit:
                break

            current_since = ohlcv[-1][0] + 1
            time.sleep(exchange.rateLimit / 1000 * 1.1)

        except Exception as e:
            logger.warning(f"Error fetching OHLCV for {symbol} ({timeframe}) at {current_since}: {e}. Retrying in 2s...")
            time.sleep(2)
            break

    if not all_ohlcv:
        return pd.DataFrame()

    df = pd.DataFrame(all_ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    df.drop_duplicates(subset=["timestamp"], inplace=True)
    df.sort_values("timestamp", inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df


def download_all_top_symbols(
    symbols: List[str],
    cache_dir: str = "data/raw",
    timeframe: str = "1d",
    lookback_days: Optional[int] = None
) -> Dict[str, pd.DataFrame]:
    """
    Downloads and caches historical data for all provided symbols into parquet files
    under 'cache_dir/{timeframe}/{clean_name}.parquet'.
    """
    if lookback_days is None:
        lookback_days = DEFAULT_LOOKBACK_DAYS.get(timeframe, 180)

    tf_dir = os.path.join(cache_dir, timeframe)
    os.makedirs(tf_dir, exist_ok=True)

    exchange = get_binance_exchange()
    data_dict = {}

    for symbol in tqdm(symbols, desc=f"Fetching OHLCV [{timeframe}]"):
        clean_name = symbol.replace("/", "_").replace(":", "_")
        file_path = os.path.join(tf_dir, f"{clean_name}.parquet")

        try:
            df = fetch_ohlcv_history(exchange, symbol, timeframe=timeframe, lookback_days=lookback_days)
            if not df.empty and len(df) >= 30:
                df.to_parquet(file_path, index=False)
                data_dict[symbol] = df
            else:
                logger.warning(f"Insufficient data returned for {symbol} ({len(df)} candles).")
        except Exception as e:
            logger.error(f"Failed to fetch {symbol}: {e}")

    logger.info(f"Successfully cached {len(data_dict)} symbol datasets in '{tf_dir}'.")
    return data_dict


def load_cached_data(
    cache_dir: str = "data/raw",
    timeframe: str = "1d",
    symbols: Optional[List[str]] = None
) -> Dict[str, pd.DataFrame]:
    """
    Loads cached parquet files for a specific timeframe into memory.
    Checks 'cache_dir/{timeframe}' first, falling back to 'cache_dir' if timeframe == '1d'.
    """
    tf_dir = os.path.join(cache_dir, timeframe)
    target_dir = tf_dir if os.path.exists(tf_dir) else cache_dir

    if not os.path.exists(target_dir):
        return {}

    data_dict = {}
    files = [f for f in os.listdir(target_dir) if f.endswith(".parquet")]

    for fname in files:
        symbol = fname.replace(".parquet", "").replace("_", "/")
        if symbols and symbol not in symbols:
            continue

        fpath = os.path.join(target_dir, fname)
        try:
            df = pd.read_parquet(fpath)
            if not df.empty:
                df["datetime"] = pd.to_datetime(df["datetime"])
                data_dict[symbol] = df
        except Exception as e:
            logger.warning(f"Failed reading {fpath}: {e}")

    return data_dict


def load_all_timeframes_data(
    cache_dir: str = "data/raw",
    timeframes: Optional[List[str]] = None,
    symbols: Optional[List[str]] = None
) -> Dict[str, Dict[str, pd.DataFrame]]:
    """
    Loads cached datasets across multiple timeframes.
    Returns: { '1d': {symbol: df}, '4h': {symbol: df}, ... }
    """
    if timeframes is None:
        timeframes = SUPPORTED_TIMEFRAMES

    nested_dict = {}
    for tf in timeframes:
        tf_data = load_cached_data(cache_dir=cache_dir, timeframe=tf, symbols=symbols)
        if tf_data:
            nested_dict[tf] = tf_data
            logger.info(f"Loaded {len(tf_data)} symbols for timeframe '{tf}'.")

    return nested_dict
