#!/usr/bin/env python3
"""
CLI Script: Download & Cache Top 50 Crypto OHLCV Data
Supports multiple timeframes: 1d, 4h, 1h, 15m.
"""

import argparse
import yaml
import logging
import truststore
import ccxt

from src.data_loader import (
    get_binance_exchange,
    get_top_50_symbols,
    get_cached_symbols,
    download_all_top_symbols,
    SUPPORTED_TIMEFRAMES,
    DEFAULT_LOOKBACK_DAYS
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="Download Top 50 Cryptos historical OHLCV data from Binance.")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--limit", type=int, default=None, help="Number of symbols to fetch (default: from config)")
    parser.add_argument("--timeframe", type=str, default=None, choices=["1d", "4h", "1h", "15m"], help="OHLCV timeframe")
    parser.add_argument("--all-timeframes", action="store_true", help="Download all supported timeframes (1d, 4h, 1h, 15m)")
    parser.add_argument("--lookback", type=int, default=None, help="Lookback in days (default: 730 days per timeframe, configurable)")
    parser.add_argument("--provider", choices=["auto", "binance", "yfinance"], default="auto", help="Data provider (default: Binance with Yahoo fallback)")
    args = parser.parse_args()

    with open(args.config, "r") as f:
        config = yaml.safe_load(f)

    limit = args.limit or config["data"].get("top_n", 50)
    cache_dir = config["data"].get("cache_dir", "data/raw")
    universe_file = config["data"].get("universe_file", "data/top50_universe.json")
    quote = config["data"].get("quote_currency", "USDT")

    if args.all_timeframes:
        target_timeframes = SUPPORTED_TIMEFRAMES
    elif args.timeframe:
        target_timeframes = [args.timeframe]
    else:
        target_timeframes = [config["data"].get("timeframe", "1d")]

    logger.info(f"Targeting Top {limit} {quote} pairs on Binance for timeframes: {target_timeframes}")

    truststore.inject_into_ssl()
    provider = args.provider
    if provider != "yfinance":
        try:
            exchange = get_binance_exchange()
            symbols = get_top_50_symbols(exchange, limit=limit, quote=quote, universe_file=universe_file)
            if not symbols:
                raise ccxt.ExchangeError("Binance returned no eligible symbols")
        except ccxt.BaseError as error:
            if provider == "binance":
                raise
            logger.warning(f"Binance symbol discovery failed: {error}. Switching to Yahoo with saved symbols.")
            provider = "yfinance"
    if provider == "yfinance":
        symbols = get_cached_symbols(universe_file, cache_dir, quote=quote, limit=limit)
        logger.warning(f"Yahoo supplies USD prices, not Binance {quote} candles. Separate cache: '{cache_dir}/yfinance'.")

    lookback_map = config["data"].get("timeframe_lookbacks", DEFAULT_LOOKBACK_DAYS)

    downloaded_count = 0
    for tf in target_timeframes:
        lb = args.lookback or lookback_map.get(tf, DEFAULT_LOOKBACK_DAYS.get(tf, 180))
        logger.info(f"\n{'='*60}\nDownloading OHLCV [{tf}] (Lookback: {lb} days) into '{cache_dir}/{tf}'...\n{'='*60}")
        downloaded = download_all_top_symbols(symbols, cache_dir=cache_dir, timeframe=tf, lookback_days=lb, provider=provider)
        downloaded_count += len(downloaded)

    if not downloaded_count:
        logger.error("No datasets updated. Check provider access and saved symbol availability. Existing caches were retained.")
        raise SystemExit(1)
    logger.info(f"Market data downloads complete: {downloaded_count} symbol/timeframe datasets updated. Review warnings for missing history.")


if __name__ == "__main__":
    main()
