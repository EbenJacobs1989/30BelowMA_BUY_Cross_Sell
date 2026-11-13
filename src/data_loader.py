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
    "4h": 730,
    "1h": 730,
    "15m": 730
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


def get_cached_symbols(
    universe_file: str,
    cache_dir: str,
    quote: str = "USDT",
    limit: int = 50
) -> List[str]:
    """Reuse saved symbols without claiming a fresh volume ranking."""
    symbols = []
    if os.path.exists(universe_file):
        try:
            with open(universe_file) as stream:
                saved = json.load(stream)
            symbols = [symbol for symbol in saved.get("symbols", []) if symbol.endswith(f"/{quote}")]
        except (OSError, ValueError, AttributeError) as error:
            logger.warning(f"Cannot read saved universe: {error}")
    if not symbols:
        for timeframe in SUPPORTED_TIMEFRAMES:
            directory = os.path.join(cache_dir, timeframe)
            if os.path.isdir(directory):
                for filename in sorted(os.listdir(directory)):
                    stem, extension = os.path.splitext(filename)
                    if extension in {".csv", ".parquet"} and stem.endswith(f"_{quote}"):
                        symbols.append(stem.replace("_", "/"))
    symbols = list(dict.fromkeys(symbols))[:limit]
    if not symbols:
        raise ValueError("No saved symbol universe or matching cached pairs. Restore the universe file before using Yahoo fallback.")
    logger.warning(f"Using {len(symbols)} saved symbols; this is not a current Binance volume ranking.")
    return symbols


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

    incomplete = False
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

        except ccxt.NetworkError:
            raise
        except Exception as e:
            logger.warning(f"Error fetching OHLCV for {symbol} ({timeframe}) at {current_since}: {e}.")
            incomplete = True
            break

    if not all_ohlcv:
        return pd.DataFrame()

    df = pd.DataFrame(all_ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    df.drop_duplicates(subset=["timestamp"], inplace=True)
    df.sort_values("timestamp", inplace=True)
    df.reset_index(drop=True, inplace=True)
    df.attrs["incomplete"] = incomplete
    return df


def fetch_yfinance_history(
    symbol: str,
    timeframe: str = "1d",
    lookback_days: Optional[int] = None
) -> pd.DataFrame:
    """Fetch Yahoo crypto USD candles without presenting them as Binance USDT data."""
    import yfinance as yf

    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError(f"Unsupported Yahoo timeframe: {timeframe}")
    base, quote = symbol.split("/")
    if quote not in {"USDT", "USD"}:
        raise ValueError(f"Yahoo USD fallback does not support quote currency {quote}")
    ticker = f"{base}-USD"
    interval = "1h" if timeframe == "4h" else timeframe
    requested_days = lookback_days if lookback_days is not None else DEFAULT_LOOKBACK_DAYS[timeframe]
    if requested_days <= 0:
        raise ValueError("Lookback must be positive")
    max_days = 59 if interval == "15m" else 729 if interval == "1h" else requested_days
    days = min(requested_days, max_days)
    if days < requested_days:
        logger.warning(f"Yahoo {ticker} [{timeframe}]: requesting {days} days instead of {requested_days} due to intraday history limits.")
    now = datetime.now(timezone.utc)
    history = yf.Ticker(ticker).history(
        start=now - timedelta(days=days), end=now, interval=interval,
        auto_adjust=False, actions=False, timeout=20
    )
    if history.empty:
        logger.warning(f"Yahoo returned no candles for {ticker} [{timeframe}]. The symbol may be unavailable.")
        return pd.DataFrame()
    frame = history[["Open", "High", "Low", "Close", "Volume"]].rename(columns=str.lower).copy()
    frame.index = pd.to_datetime(frame.index, utc=True)
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame.dropna(subset=["open", "high", "low", "close", "volume"], inplace=True)
    if timeframe == "4h":
        grouped = frame.resample("4h", origin="epoch", label="left", closed="left")
        counts = grouped["close"].count()
        frame = grouped.agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        frame = frame.loc[counts == 4]
    frame.insert(0, "timestamp", frame.index.as_unit("ms").asi8)
    frame["datetime"] = frame.index
    frame["source"] = "yfinance"
    frame["source_symbol"] = ticker
    frame["quote_currency"] = "USD"
    frame.reset_index(drop=True, inplace=True)
    return frame


def download_all_top_symbols(
    symbols: List[str],
    cache_dir: str = "data/raw",
    timeframe: str = "1d",
    lookback_days: Optional[int] = None,
    provider: str = "auto"
) -> Dict[str, pd.DataFrame]:
    """
    Downloads history and updates Parquet and CSV caches for all provided symbols
    under 'cache_dir/{timeframe}/{clean_name}'.
    """
    if lookback_days is None:
        lookback_days = DEFAULT_LOOKBACK_DAYS.get(timeframe, 180)
    if provider not in {"auto", "binance", "yfinance"}:
        raise ValueError(f"Unsupported provider: {provider}")

    tf_dir = os.path.join(cache_dir, timeframe)
    os.makedirs(tf_dir, exist_ok=True)

    exchange = None
    if provider != "yfinance":
        try:
            exchange = get_binance_exchange()
        except ccxt.BaseError as error:
            if provider == "binance":
                raise
            logger.warning(f"Binance unavailable: {error}. Switching to Yahoo.")
            provider = "yfinance"
    data_dict = {}

    for symbol in tqdm(symbols, desc=f"Fetching OHLCV [{timeframe}]"):
        try:
            source = "yfinance" if provider == "yfinance" else "binance"
            df = pd.DataFrame()
            if source == "binance":
                try:
                    df = fetch_ohlcv_history(exchange, symbol, timeframe=timeframe, lookback_days=lookback_days)
                except ccxt.BaseError as error:
                    if provider == "binance":
                        raise
                    logger.warning(f"Binance failed for {symbol} [{timeframe}]: {error}. Trying Yahoo.")
                    if isinstance(error, ccxt.NetworkError):
                        provider = "yfinance"
                if provider != "binance" and (len(df) < 30 or df.attrs.get("incomplete", False)):
                    logger.warning(f"Using Yahoo USD fallback for {symbol} [{timeframe}]; Binance and Yahoo caches remain separate.")
                    source = "yfinance"
            if source == "yfinance":
                df = fetch_yfinance_history(symbol, timeframe=timeframe, lookback_days=lookback_days)
                target_dir = os.path.join(cache_dir, "yfinance", timeframe)
                cached_symbol = f"{symbol.split('/')[0]}/USD"
            else:
                target_dir = tf_dir
                cached_symbol = symbol
            clean_name = cached_symbol.replace("/", "_").replace(":", "_")
            file_path = os.path.join(target_dir, f"{clean_name}.parquet")
            csv_path = os.path.join(target_dir, f"{clean_name}.csv")
            if not df.empty and len(df) >= 30:
                os.makedirs(target_dir, exist_ok=True)
                if os.path.exists(file_path):
                    cached = pd.read_parquet(file_path)
                    df = pd.concat([cached, df], ignore_index=True)
                elif os.path.exists(csv_path):
                    cached = pd.read_csv(csv_path)
                    df = pd.concat([cached, df], ignore_index=True)
                df.drop_duplicates(subset=["timestamp"], keep="last", inplace=True)
                df.sort_values("timestamp", inplace=True)
                df.reset_index(drop=True, inplace=True)
                df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
                df.to_parquet(file_path, index=False)
                df.to_csv(csv_path, index=False)
                data_dict[cached_symbol] = df
                logger.info(f"Saved {cached_symbol} [{timeframe}] from {source}: {len(df)} candles in '{target_dir}'.")
            else:
                logger.warning(f"Insufficient data returned for {symbol} ({len(df)} candles).")
        except Exception as e:
            logger.error(f"Failed to fetch {symbol}: {e}")

    logger.info(f"Successfully cached {len(data_dict)} symbol datasets for [{timeframe}].")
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
