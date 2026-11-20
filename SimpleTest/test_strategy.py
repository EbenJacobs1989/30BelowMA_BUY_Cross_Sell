import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from market import Bar, COINBASE, FeedError, Market
from run_strategy import main
from simulation import Book, Settings, averages, backtest, paper_cycle


def snapshot(*products, as_of=0):
    return {"as_of": as_of, "assets": [
        {"product": product, "rank": rank} for rank, product in enumerate(products, 1)
    ]}


def bar(ts, close, high=None):
    return Bar(ts, close, high or close, close, close)


class RankingMarket(Market):
    def get(self, root, path, **params):
        bases = ["USDT", "USDC", "FAKE", "BTC", "ETH", "SOL"]
        ids = ["tether", "usd-coin", "pegged-coin", "bitcoin", "ethereum", "solana"]
        if root == COINBASE:
            return [dict(id=f"{b}-{q}", base_currency=b, quote_currency=q, status="online")
                    for b, q in [(b, "USD") for b in bases] + [("BTC", "USDC"), ("USDT", "USDC")]]
        if path.endswith("/tickers"):
            return {"tickers": [dict(base=b, target="USD", coin_id=i) for b, i in zip(bases, ids)]
                    if params["page"] == 1 else []}
        if params.get("category") == "stablecoins":
            return [{"id": "pegged-coin"}]
        return [dict(id=i, symbol=b.lower(), market_cap_rank=rank, market_cap=100)
                for rank, (b, i) in enumerate(zip(bases, ids), 1)]


class TestStrategy(unittest.TestCase):
    def setUp(self):
        self.cfg = Settings(step=60, ma="SMA", period=2, drop_pct=20,
                            fee_bps=0, slippage_bps=0, initial_cash=100, stake=100)

    def test_selects_first_eligible_ranked_assets_by_exchange_identity(self):
        assets = RankingMarket().universe(2)["assets"]
        self.assertEqual([(a["product"], a["rank"]) for a in assets],
                         [("BTC-USD", 4), ("ETH-USD", 5)])
        with self.assertRaisesRegex(FeedError, "Only 3 of 4"):
            RankingMarket().universe(4)

    def test_candle_ranges_exclude_unfinalized_end_and_pre_range_rows(self):
        feed = Market()
        with patch.object(feed, "get", return_value=[
            [120, 10, 11, 10, 11, 4], [60, 10, 11, 10, 11, 4], [0, 10, 11, 10, 11, 4]
        ]):
            self.assertEqual(feed.bars("BTC-USD", 60, 120, 60), [Bar(60, 10, 11, 10, 11)])

    def test_averages_reset_after_data_gap(self):
        bars = [bar(0, 100), bar(60, 80), bar(120, 110), bar(240, 100), bar(300, 80)]
        for ma, expected in (("SMA", 95), ("EMA", 90 + 20 * 2 / 3), ("SMMA", 100)):
            with self.subTest(ma=ma):
                settings = Settings(step=60, ma=ma, period=2)
                values = [value for _, value in averages(bars, settings)]
                self.assertEqual(values[:2], [None, 90])
                self.assertAlmostEqual(values[2], expected)
                self.assertEqual(values[3:], [None, 90])

    def test_threshold_equality_and_intrabar_exit_in_timestamp_order(self):
        # 60 close is exactly 20% below its 75 MA. 120 high equals that MA;
        # 180 high is above the last closed MA (60) even though its close is below it.
        candles = [bar(0, 90), bar(60, 60), bar(120, 60, 75), bar(180, 59, 61)]
        result = backtest(self.cfg, snapshot("BTC-USD"), {"BTC-USD": candles}, 0, 240, [])
        fills = [e for e in result.events if e["kind"] in {"entry", "exit"}]
        self.assertEqual([(e["kind"], e["timestamp"]) for e in fills],
                         [("entry", 120), ("exit", 240)])
        self.assertEqual(fills[1]["exit_price"], 60)
        self.assertEqual(result.account["cash"], 100)

    def test_intrabar_sale_does_not_fund_earlier_open_and_end_position_is_marked(self):
        curves = {
            "BTC-USD": [bar(0, 100), bar(60, 50), bar(120, 50), bar(180, 49, 51)],
            "ETH-USD": [bar(0, 100), bar(60, 100), bar(120, 50), bar(180, 33)]
        }
        universe = snapshot(*curves)
        open_result = backtest(self.cfg, universe, curves, 0, 180, [])
        self.assertIn("BTC-USD", open_result.positions)
        final_result = backtest(self.cfg, universe, curves, 0, 240, [])
        skips = [e for e in final_result.events if e.get("reason") == "cash_or_position_limit"]
        self.assertEqual([e["product"] for e in skips], ["ETH-USD"])
        self.assertEqual(final_result.positions, {})

    def test_gap_above_ma_uses_open_and_applies_costs(self):
        cfg = Settings(step=60, ma="SMA", period=2, initial_cash=100, stake=100,
                       fee_bps=100, slippage_bps=50)
        candles = [bar(0, 100), bar(60, 50), bar(120, 50), bar(180, 90)]
        result = backtest(cfg, snapshot("BTC-USD"), {"BTC-USD": candles}, 0, 240, [])
        sale, = [e for e in result.events if e["kind"] == "exit"]
        self.assertEqual((sale["timestamp"], sale["reason"]), (180, "above_ma_at_open"))
        self.assertAlmostEqual(sale["exit_price"], 90 * 0.995)
        self.assertAlmostEqual(result.account["cash"], 100 / 1.01 / 50.25 * 89.55 * 0.99)

    def test_retains_held_pair_on_rank_changes_then_removes_after_exit(self):
        state = {"universe": snapshot("BTC-USD"), "indicators": {
            "BTC-USD": {"end": 120, "ma": 100}
        }}
        book = Book(self.cfg)
        book.enter("BTC-USD", 120, 80, 100)
        state["account"] = book.account
        feed = type("Feed", (), {
            "universe": lambda self: snapshot("ETH-USD", as_of=122),
            "bars": lambda self, *args: [bar(0, 100), bar(60, 100)],
            "tick": lambda self, product: (122, 100),
        })()
        paper_cycle(feed, self.cfg, state, 60, 45, lambda: 122)
        self.assertEqual(state["exit_only"], ["BTC-USD"])
        feed.tick = lambda product: (123, 101)
        result = paper_cycle(feed, self.cfg, state, 60, 45, lambda: 123)
        self.assertEqual(state["exit_only"], [])
        self.assertEqual(result.positions, {})
        self.assertEqual([e["product"] for e in result.events if e["kind"] == "exit"], ["BTC-USD"])

    def test_failed_refresh_blocks_entry_but_does_not_replace_snapshot(self):
        state = {"universe": snapshot("BTC-USD"), "indicators": {
            "BTC-USD": {"end": 60, "ma": None}
        }}

        class OfflineRanking:
            def universe(self):
                raise FeedError("ranking offline")

            def bars(self, *args):
                return [bar(0, 100), bar(60, 50)]

            def tick(self, product):
                return 120, 50

        result = paper_cycle(OfflineRanking(), self.cfg, state, 60, 45, lambda: 121)
        self.assertEqual(state["universe"]["as_of"], 0)
        self.assertEqual(result.positions, {})
        self.assertIn("entry_skipped", [event["kind"] for event in result.events])

    def test_cli_writes_no_trade_analytics_and_paper_state_survives_restart(self):
        class Fixture:
            def __init__(self):
                self.refreshes = 0

            def universe(self):
                self.refreshes += 1
                return snapshot("BTC-USD", as_of=1_704_153_610)

            def bars(self, product, first, end, step):
                return [bar(start, 100) for start in range(first, end, step)]

        fixture = Fixture()
        with tempfile.TemporaryDirectory() as folder, patch("time.time", return_value=1_704_153_611):
            root = Path(folder)
            historical = root / "historical"
            args = ["backtest", "--start", "2024-01-01", "--end", "2024-01-02",
                    "--out", str(historical)]
            self.assertEqual(main(args, fixture), 0)
            summary = json.loads((historical / "summary.json").read_text())
            self.assertIn("survivorship bias", summary["universe_bias"])
            self.assertEqual(summary["closed_trades"], 0)
            with (historical / "equity.csv").open(newline="") as stream:
                self.assertEqual(len(list(csv.DictReader(stream))), 24)
            self.assertTrue((historical / "index.html").exists())

            db, out = root / "paper.sqlite3", root / "paper"
            args = ["paper", "--once", "--db", str(db), "--out", str(out)]
            self.assertEqual(main(args, fixture), 0)
            self.assertEqual(main(args, fixture), 0)
            self.assertEqual(fixture.refreshes, 2)
            with closing(sqlite3.connect(db)) as conn:
                events = [json.loads(row[0]) for row in conn.execute("SELECT payload FROM events")]
            self.assertEqual([e["kind"] for e in events], ["universe_refresh", "equity", "equity"])


if __name__ == "__main__":
    unittest.main()
