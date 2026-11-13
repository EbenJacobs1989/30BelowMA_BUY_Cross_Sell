import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ccxt
import pandas as pd

import run_download
from src import data_loader as loader


class DataLoaderTests(unittest.TestCase):
    def setUp(self):
        self.history = pd.DataFrame(
            {"Open": 1.0, "High": 2.0, "Low": 0.5, "Close": 1.5, "Volume": 10.0},
            index=pd.date_range("2026-11-01", periods=130, freq="h", tz="UTC"),
        )

    def yahoo_frame(self):
        with patch("yfinance.Ticker") as ticker:
            ticker.return_value.history.return_value = self.history
            return loader.fetch_yfinance_history("BTC/USDT", "1h", 30)

    def test_yahoo_intervals_and_provenance(self):
        with patch("yfinance.Ticker") as ticker:
            ticker.return_value.history.return_value = self.history
            for timeframe in loader.SUPPORTED_TIMEFRAMES:
                with self.subTest(timeframe=timeframe):
                    frame = loader.fetch_yfinance_history("BTC/USDT", timeframe, 730)
                    ticker.assert_called_with("BTC-USD")
                    kwargs = ticker.return_value.history.call_args.kwargs
                    days = 59 if timeframe == "15m" else 729 if timeframe in {"1h", "4h"} else 730
                    self.assertEqual((kwargs["end"] - kwargs["start"]).days, days)
                    self.assertFalse(kwargs["auto_adjust"])
                    self.assertEqual(set(frame["quote_currency"]), {"USD"})
                    self.assertEqual(set(frame["source"]), {"yfinance"})
                    self.assertEqual(frame["timestamp"].iloc[0], int(self.history.index[0].timestamp() * 1000))
                    if timeframe == "4h":
                        self.assertEqual(len(frame), 32)
                        self.assertEqual(frame.iloc[0][["open", "high", "low", "close", "volume"]].tolist(), [1, 2, 0.5, 1.5, 40])

    def test_four_hour_missing_candle_is_not_filled(self):
        with patch("yfinance.Ticker") as ticker:
            ticker.return_value.history.return_value = self.history.drop(self.history.index[1])
            frame = loader.fetch_yfinance_history("BTC/USDT", "4h", 30)
            self.assertEqual(len(frame), 31)
            self.assertEqual(frame["datetime"].iloc[0], self.history.index[4])

    def test_yahoo_empty_and_unsupported_quote(self):
        with patch("yfinance.Ticker") as ticker:
            ticker.return_value.history.return_value = pd.DataFrame()
            self.assertTrue(loader.fetch_yfinance_history("MISSING/USDT").empty)
        with self.assertRaises(ValueError):
            loader.fetch_yfinance_history("BTC/EUR")

    def test_network_failover_preserves_binance_and_updates_yahoo(self):
        yahoo = self.yahoo_frame()
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(loader, "fetch_ohlcv_history", return_value=yahoo):
                loader.download_all_top_symbols(["BTC/USDT"], directory, "1h", provider="binance")
            original = (Path(directory) / "1h/BTC_USDT.csv").read_bytes()
            with patch.object(loader, "fetch_ohlcv_history", side_effect=ccxt.NetworkError("offline")) as binance, patch.object(loader, "fetch_yfinance_history", return_value=yahoo):
                result = loader.download_all_top_symbols(["BTC/USDT", "ETH/USDT"], directory, "1h")
                self.assertEqual(binance.call_count, 1)
                self.assertEqual(set(result), {"BTC/USD", "ETH/USD"})
            self.assertEqual((Path(directory) / "1h/BTC_USDT.csv").read_bytes(), original)
            refreshed = yahoo.iloc[10:].copy()
            refreshed["close"] = 3.0
            with patch.object(loader, "fetch_yfinance_history", return_value=refreshed):
                loader.download_all_top_symbols(["BTC/USDT"], directory, "1h", provider="yfinance")
            cached = loader.load_cached_data(str(Path(directory) / "yfinance"), "1h")["BTC/USD"]
            self.assertEqual(len(cached), len(yahoo))
            self.assertEqual(cached.loc[0, "close"], 1.5)
            self.assertEqual(cached.loc[10, "close"], 3.0)
            self.assertTrue(cached["timestamp"].is_unique)
            csv_path = Path(directory) / "yfinance/1h/BTC_USD.csv"
            before = csv_path.read_bytes()
            with patch.object(loader, "fetch_yfinance_history", side_effect=RuntimeError("Yahoo offline")):
                self.assertFalse(loader.download_all_top_symbols(["BTC/USDT"], directory, "1h", provider="yfinance"))
            self.assertEqual(csv_path.read_bytes(), before)

    def test_short_binance_response_uses_yahoo(self):
        yahoo = self.yahoo_frame()
        with tempfile.TemporaryDirectory() as directory, patch.object(loader, "fetch_ohlcv_history", return_value=yahoo.iloc[:10]), patch.object(loader, "fetch_yfinance_history", return_value=yahoo) as fallback:
            result = loader.download_all_top_symbols(["BTC/USDT"], directory, "1h")
            fallback.assert_called_once()
            self.assertIn("BTC/USD", result)

    def test_saved_universe_and_cache_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            universe = Path(directory) / "universe.json"
            universe.write_text(json.dumps({"symbols": ["BTC/USDT", "BTC/USDT", "ETH/EUR"]}))
            self.assertEqual(loader.get_cached_symbols(str(universe), directory), ["BTC/USDT"])
            universe.unlink()
            partition = Path(directory) / "15m"
            partition.mkdir()
            (partition / "ETH_USDT.csv").touch()
            self.assertEqual(loader.get_cached_symbols(str(universe), directory), ["ETH/USDT"])
            with self.assertRaises(ValueError):
                loader.get_cached_symbols(str(universe), directory, quote="EUR")

    def test_cli_discovery_failover_and_no_update_exit(self):
        with patch("sys.argv", ["run_download.py", "--all-timeframes"]), patch.object(run_download, "get_top_50_symbols", side_effect=ccxt.NetworkError("offline")), patch.object(run_download, "get_cached_symbols", return_value=["BTC/USDT"]), patch.object(run_download, "download_all_top_symbols", return_value={"BTC/USD": self.yahoo_frame()}) as download:
            run_download.main()
            self.assertEqual(download.call_count, 4)
            self.assertTrue(all(call.kwargs["provider"] == "yfinance" and call.kwargs["lookback_days"] == 730 for call in download.call_args_list))
        with patch("sys.argv", ["run_download.py", "--provider", "yfinance"]), patch.object(run_download, "get_binance_exchange") as binance, patch.object(run_download, "get_cached_symbols", return_value=["BTC/USDT"]), patch.object(run_download, "download_all_top_symbols", return_value={}):
            with self.assertRaises(SystemExit) as failure:
                run_download.main()
            self.assertEqual(failure.exception.code, 1)
            binance.assert_not_called()


if __name__ == "__main__":
    unittest.main()