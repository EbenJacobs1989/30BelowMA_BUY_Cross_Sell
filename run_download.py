#!/usr/bin/env python3
"""
CLI Script: Download & Cache Top 50 Crypto OHLCV Data
Supports multiple timeframes: 1d, 4h, 1h, 15m.
"""

import argparse
import yaml
import logging

from src.data_loader import (
    get_binance_exchange,
    get_top_50_symbols,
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
    parser.add_argument("--lookback", type=int, default=None, help="Lookback in days (default: adaptive per timeframe)")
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

    exchange = get_binance_exchange()
    symbols = get_top_50_symbols(exchange, limit=limit, quote=quote, universe_file=universe_file)

    lookback_map = config["data"].get("timeframe_lookbacks", DEFAULT_LOOKBACK_DAYS)

    for tf in target_timeframes:
        lb = args.lookback or lookback_map.get(tf, DEFAULT_LOOKBACK_DAYS.get(tf, 180))
        logger.info(f"\n{'='*60}\nDownloading OHLCV [{tf}] (Lookback: {lb} days) into '{cache_dir}/{tf}'...\n{'='*60}")
        download_all_top_symbols(symbols, cache_dir=cache_dir, timeframe=tf, lookback_days=lb)

    logger.info("All requested market data downloads complete.")


if __name__ == "__main__":
    main()
