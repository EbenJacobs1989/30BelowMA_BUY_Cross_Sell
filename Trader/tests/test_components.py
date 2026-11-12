import tempfile
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from trader.execution import PaperBroker
from trader.risk import RiskManager
from trader.storage import Storage
from trader.strategy import analyze_closed_candles, timeframe_milliseconds
from trader.service import TraderService
from trader.universe import CoinGeckoMarketCapUniverse


class StrategyTests(unittest.TestCase):
    def test_strategy_uses_only_passed_closed_candles(self) -> None:
        candles = [[index * 900_000, 100, 100, 100, 100, 1] for index in range(60)]
        candles[-1][4] = 70
        result = analyze_closed_candles("BTC/USDT", "15m", candles, 20, 0.2)
        self.assertTrue(result.ready)
        self.assertEqual(result.signal, "ENTRY")
        self.assertLessEqual(result.close, result.buy_threshold)

    def test_candle_gap_blocks_signal(self) -> None:
        candles = [[index * 900_000, 100, 100, 100, 100, 1] for index in range(60)]
        candles[-1][0] += 900_000
        result = analyze_closed_candles("BTC/USDT", "15m", candles, 20, 0.2)
        self.assertFalse(result.ready)
        self.assertEqual(result.signal, "DATA_GAP")

    def test_timeframe_conversion(self) -> None:
        self.assertEqual(timeframe_milliseconds("15m"), 900_000)


class PaperFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp_dir.name) / "test.sqlite3", 1000.0)
        self.config = SimpleNamespace(
            max_open_positions=2,
            max_daily_loss_quote=100.0,
            order_quote_amount=250.0,
            max_position_quote=250.0,
            max_gross_exposure_quote=500.0,
            commission_bps=10.0,
            slippage_bps=5.0,
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_paper_buy_and_sell_update_cash_and_realized_pnl(self) -> None:
        broker = PaperBroker(self.storage, 10.0, 5.0)
        broker.buy("BTC/USDT", 250.0, 100.0)
        self.assertEqual(len(self.storage.positions()), 1)
        broker.sell("BTC/USDT", 110.0, "test exit")
        self.assertEqual(len(self.storage.positions()), 0)
        self.assertGreater(self.storage.realized_pnl(), 0)
        self.assertEqual(len(self.storage.recent_fills()), 2)

    def test_risk_blocks_paused_entries(self) -> None:
        decision = RiskManager(self.config).approve_entry(
            "BTC/USDT", 100.0, [], {}, 1000.0, 0.0, True
        )
        self.assertFalse(decision.approved)
        self.assertIn("paused", decision.reason)

    def test_risk_blocks_daily_loss_limit(self) -> None:
        decision = RiskManager(self.config).approve_entry(
            "BTC/USDT", 100.0, [], {}, 1000.0, -100.0, False
        )
        self.assertFalse(decision.approved)
        self.assertIn("daily-loss", decision.reason)


class MarketUniverseTests(unittest.TestCase):
    def test_market_cap_rank_maps_only_active_spot_quote_pairs(self) -> None:
        exchange = SimpleNamespace(load_markets=lambda: {
            "BTC/USDT": {"base": "BTC", "quote": "USDT", "spot": True, "active": True},
            "ETH/USDT": {"base": "ETH", "quote": "USDT", "spot": True, "active": False},
            "SOL/USDC": {"base": "SOL", "quote": "USDC", "spot": True, "active": True},
        })
        coins = [
            {"id": "bitcoin", "name": "Bitcoin", "symbol": "btc", "market_cap_rank": 1, "market_cap": 1000},
            {"id": "ethereum", "name": "Ethereum", "symbol": "eth", "market_cap_rank": 2, "market_cap": 500},
            {"id": "solana", "name": "Solana", "symbol": "sol", "market_cap_rank": 3, "market_cap": 200},
        ]
        provider = CoinGeckoMarketCapUniverse(
            3,
            "USDT",
            fetch_json=lambda url, headers: coins,
        )

        result = provider.fetch(exchange).to_dict()

        self.assertEqual(result["symbols"], ["BTC/USDT"])
        self.assertEqual(result["mapped_count"], 1)
        self.assertEqual(result["unmatched_count"], 2)
        self.assertEqual(result["assets"][0]["rank"], 1)

    def test_open_position_stays_in_monitored_symbols_outside_universe(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        storage = Storage(Path(temp_dir.name) / "test.sqlite3", 1000.0)
        storage.save_position({
            "symbol": "OLD/USDT",
            "quantity": 1.0,
            "entry_price": 100.0,
            "entry_notional": 100.0,
            "entry_fee": 0.1,
            "entry_time": storage.now(),
        })
        config = SimpleNamespace(
            fallback_symbols=("BTC/USDT",),
            market_cap_top_n=50,
            market_cap_quote_currency="USDT",
            market_cap_refresh_seconds=900,
            market_cap_retry_seconds=300,
            commission_bps=7.5,
            slippage_bps=5.0,
        )
        service = TraderService(config, storage, exchange=object(), universe_provider=object())
        service._apply_universe({
            "symbols": ["BTC/USDT", "ETH/USDT"],
            "assets": [{"rank": 1, "binance_symbol": "BTC/USDT"}],
        })

        self.assertEqual(
            service._symbols_to_monitor(),
            ["BTC/USDT", "ETH/USDT", "OLD/USDT"],
        )


if __name__ == "__main__":
    unittest.main()