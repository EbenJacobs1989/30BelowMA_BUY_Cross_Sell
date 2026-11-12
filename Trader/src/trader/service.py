import threading
import time
import os
from datetime import datetime, timezone
from typing import Any

import ccxt

from .config import TraderConfig
from .execution import PaperBroker
from .risk import RiskManager
from .storage import Storage
from .strategy import SignalSnapshot, analyze_closed_candles, timeframe_milliseconds
from .universe import CoinGeckoMarketCapUniverse


class TraderService:
    def __init__(
        self,
        config: TraderConfig,
        storage: Storage,
        exchange: Any | None = None,
        universe_provider: Any | None = None,
    ) -> None:
        self.config = config
        self.storage = storage
        self.exchange = exchange or ccxt.binance({
            "enableRateLimit": True,
            "options": {"defaultType": "spot"},
        })
        self.universe_provider = universe_provider or CoinGeckoMarketCapUniverse(
            config.market_cap_top_n,
            config.market_cap_quote_currency,
            api_key=os.getenv("COINGECKO_API_KEY", ""),
        )
        self.risk = RiskManager(config)
        self.broker = PaperBroker(storage, config.commission_bps, config.slippage_bps)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._status = "starting"
        self._started_at = datetime.now(timezone.utc).isoformat()
        self._market: dict[str, dict[str, Any]] = {
            symbol: {"symbol": symbol, "status": "waiting", "signal": "WAITING"}
            for symbol in config.fallback_symbols
        }
        self._symbols = list(config.fallback_symbols)
        self._tradeable_symbols: set[str] = set()
        self._ranked_assets: list[dict[str, Any]] = []
        self._rank_by_symbol: dict[str, dict[str, Any]] = {}
        self._universe_status = "loading"
        self._universe_error: str | None = None
        self._universe_refreshed_at: str | None = None
        self._universe_next_refresh = 0.0
        self._last_error: str | None = None
        cached_universe = self.storage.get_value("market_cap_universe")
        if isinstance(cached_universe, dict):
            self._apply_universe(cached_universe)
            self._universe_status = "stale"
            self._universe_refreshed_at = cached_universe.get("refreshed_at")
            self._universe_error = "Refreshing cached market-cap universe."

    def _apply_universe(self, universe: dict[str, Any]) -> None:
        symbols = list(dict.fromkeys(universe.get("symbols", [])))
        assets = list(universe.get("assets", []))
        self._tradeable_symbols = set(symbols)
        self._symbols = symbols or list(self.config.fallback_symbols)
        self._ranked_assets = assets
        self._rank_by_symbol = {
            asset["binance_symbol"]: asset
            for asset in assets
            if asset.get("binance_symbol")
        }
        retained = list(dict.fromkeys(
            self._symbols + [position["symbol"] for position in self.storage.positions()]
        ))
        with self._lock:
            self._market = {
                symbol: self._market.get(
                    symbol, {"symbol": symbol, "status": "waiting", "signal": "WAITING"}
                )
                for symbol in retained
            }

    def _symbols_to_monitor(self) -> list[str]:
        with self._lock:
            symbols = list(self._symbols)
        held_symbols = [position["symbol"] for position in self.storage.positions()]
        return list(dict.fromkeys(symbols + held_symbols))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="market-data-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        with self._lock:
            self._status = "stopped"

    def set_paused(self, paused: bool) -> None:
        self.storage.set_paused(paused)
        self.storage.add_event(
            "RISK_PAUSE" if paused else "RISK_RESUME",
            "New paper entries paused." if paused else "New paper entries resumed.",
            level="WARNING" if paused else "INFO",
        )

    def _run(self) -> None:
        while not self._stop.is_set():
            cycle_started = time.monotonic()
            try:
                poll_error = self._poll_once()
                with self._lock:
                    self._status = "degraded" if poll_error else "online"
                    self._last_error = poll_error
            except Exception as error:
                with self._lock:
                    self._status = "degraded"
                    self._last_error = str(error)
                self.storage.add_event("WORKER_ERROR", str(error), level="ERROR")
            elapsed = time.monotonic() - cycle_started
            self._stop.wait(max(1.0, self.config.poll_seconds - elapsed))

    def _poll_once(self) -> str | None:
        failures = []
        successful_symbols = 0
        universe_error = self._refresh_universe_if_due()
        with self._lock:
            universe_status = self._universe_status
            tradeable_symbols = set(self._tradeable_symbols)
        symbols = self._symbols_to_monitor()

        if universe_error:
            failures.append(universe_error)
        elif universe_status != "current":
            failures.append(self._universe_error or f"Market-cap universe is {universe_status}.")

        try:
            tickers = self.exchange.fetch_tickers(symbols)
        except Exception as error:
            tickers = {}
            failures.append(f"Ticker batch: {error}")
            self.storage.add_event("TICKER_BATCH_ERROR", str(error), level="ERROR")

        for symbol in symbols:
            if self._stop.is_set():
                break
            try:
                raw_candles = self.exchange.fetch_ohlcv(
                    symbol, timeframe=self.config.timeframe, limit=self.config.candle_limit
                )
                successful_symbols += 1
                if len(raw_candles) < self.config.ma_period + 6:
                    self._update_symbol(symbol, {"status": "warming", "signal": "WARMUP"})
                    self._initialize_daily_baseline()
                    continue

                # The last OHLCV row is the currently forming candle on Binance.
                closed_candles = raw_candles[:-1]
                snapshot = analyze_closed_candles(
                    symbol, self.config.timeframe, closed_candles,
                    self.config.ma_period, self.config.drop_pct,
                )
                ticker = tickers.get(symbol, {})
                ticker_price = ticker.get("last") or ticker.get("close")
                ticker_available = ticker_price is not None and float(ticker_price) > 0
                if not ticker_available:
                    ticker_price = snapshot.close

                market_row = self._snapshot_dict(
                    snapshot, float(ticker_price), ticker_available=ticker_available
                )
                self._update_symbol(symbol, market_row)
                self._initialize_daily_baseline()
                if snapshot.ready:
                    entry_enabled = (
                        ticker_available
                        and universe_status == "current"
                        and symbol in tradeable_symbols
                    )
                    self._process_new_close(snapshot, float(ticker_price), entry_enabled)
                successful_symbols += 1
            except Exception as error:
                self._update_symbol(symbol, {
                    "symbol": symbol,
                    "status": "error",
                    "signal": "DATA_ERROR",
                    "error": str(error),
                    "last_update": datetime.now(timezone.utc).isoformat(),
                })
                self.storage.add_event(
                    "MARKET_DATA_ERROR", str(error), symbol, level="ERROR"
                )
                failures.append(f"{symbol}: {error}")
        if successful_symbols == 0:
            return "; ".join(failures) or "No market data was received."
        return "; ".join(failures) if failures else None

    def _refresh_universe_if_due(self) -> str | None:
        now = time.monotonic()
        if now < self._universe_next_refresh:
            if self._universe_status != "current":
                return self._universe_error or f"Market-cap universe is {self._universe_status}."
            return None

        try:
            result = self.universe_provider.fetch(self.exchange)
            universe = result.to_dict()
            self.storage.set_value("market_cap_universe", universe)
            self._apply_universe(universe)
            self._universe_refreshed_at = universe["refreshed_at"]
            self._universe_error = None
            if universe["mapped_count"]:
                self._universe_status = "current"
                self._universe_next_refresh = now + self.config.market_cap_refresh_seconds
                self.storage.add_event(
                    "UNIVERSE_REFRESH",
                    f"Loaded {universe['mapped_count']} of {universe['ranked_count']} ranked assets as active Binance Spot pairs.",
                    details={"top_n": universe["top_n"], "mapped": universe["mapped_count"]},
                )
                return None

            self._universe_status = "unmapped"
            self._universe_error = "No ranked assets map to active Binance Spot pairs."
            self._universe_next_refresh = now + self.config.market_cap_retry_seconds
            return self._universe_error
        except Exception as error:
            self._universe_status = "stale" if self._ranked_assets else "unavailable"
            self._universe_error = str(error)
            self._universe_next_refresh = now + self.config.market_cap_retry_seconds
            self.storage.add_event("UNIVERSE_REFRESH_ERROR", str(error), level="WARNING")
            return f"Market-cap universe refresh failed: {error}"

    def _snapshot_dict(
        self,
        snapshot: SignalSnapshot,
        ticker_price: float,
        ticker_available: bool,
    ) -> dict[str, Any]:
        interval = timeframe_milliseconds(self.config.timeframe)
        latest_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        candle_age = max(0, latest_ms - (snapshot.candle_timestamp + interval))
        status = "online" if snapshot.ready and ticker_available else "warming"
        if snapshot.ready and not ticker_available:
            status = "quote_stale"
        if snapshot.signal == "DATA_GAP":
            status = "data_gap"
        position = self.storage.position(snapshot.symbol)
        signal = snapshot.signal
        if position is not None:
            signal = "EXIT" if snapshot.ready and snapshot.close > float(snapshot.moving_average or 0.0) else "IN_POSITION"
        rank_data = self._rank_by_symbol.get(snapshot.symbol, {})
        return {
            "symbol": snapshot.symbol,
            "status": status,
            "timeframe": snapshot.timeframe,
            "candle_timestamp": snapshot.candle_timestamp,
            "close": snapshot.close,
            "price": ticker_price,
            "moving_average": snapshot.moving_average,
            "buy_threshold": snapshot.buy_threshold,
            "signal": signal,
            "market_cap_rank": rank_data.get("rank"),
            "market_cap_name": rank_data.get("name"),
            "market_cap_usd": rank_data.get("market_cap_usd"),
            "position_open": position is not None,
            "message": snapshot.message,
            "candle_age_seconds": int(candle_age / 1000),
            "chart": snapshot.chart,
            "last_update": datetime.now(timezone.utc).isoformat(),
        }

    def _process_new_close(
        self,
        snapshot: SignalSnapshot,
        reference_price: float,
        entry_enabled: bool,
    ) -> None:
        previous = self.storage.get_last_candle(snapshot.symbol)
        timestamp = snapshot.candle_timestamp
        if previous is None:
            self.storage.set_last_candle(snapshot.symbol, timestamp)
            self.storage.add_event(
                "WARMUP_BASELINE", "Loaded history; no historical paper order was created.",
                snapshot.symbol,
            )
            return
        if timestamp <= previous:
            return

        interval = timeframe_milliseconds(snapshot.timeframe)
        if timestamp - previous != interval:
            self.storage.set_last_candle(snapshot.symbol, timestamp)
            self.storage.add_event(
                "CANDLE_GAP", "Missed or irregular candle interval; stale signal skipped.",
                snapshot.symbol, level="WARNING",
                details={"previous": previous, "current": timestamp},
            )
            return

        self.storage.set_last_candle(snapshot.symbol, timestamp)
        position = self.storage.position(snapshot.symbol)
        if position is not None:
            if snapshot.close > float(snapshot.moving_average or 0.0):
                self.broker.sell(snapshot.symbol, reference_price, "close recovered above EMA")
            else:
                self.storage.add_event(
                    "SIGNAL_HOLD", "Position remains open; exit rule is not met.", snapshot.symbol
                )
            return

        if snapshot.signal != "ENTRY":
            self.storage.add_event(
                "SIGNAL_HOLD", "No entry condition on the finalized candle.", snapshot.symbol
            )
            return

        if not entry_enabled:
            self.storage.add_event(
                "RISK_REJECTED",
                "New entries require a current market-cap ranking and a fresh Binance ticker.",
                snapshot.symbol,
                level="WARNING",
            )
            return

        day_key = datetime.now(timezone.utc).date().isoformat()
        day_start = self.storage.get_day_start_equity(day_key)
        if day_start is None:
            self.storage.add_event(
                "RISK_REJECTED", "Daily paper equity baseline is not ready.",
                snapshot.symbol, level="WARNING",
            )
            return
        equity, marks = self._account_values()
        daily_pnl = equity - day_start
        decision = self.risk.approve_entry(
            snapshot.symbol,
            reference_price,
            self.storage.positions(),
            marks,
            self.storage.get_cash(),
            daily_pnl,
            self.storage.is_paused(),
        )
        self.storage.add_event(
            "RISK_APPROVED" if decision.approved else "RISK_REJECTED",
            decision.reason,
            snapshot.symbol,
            level="INFO" if decision.approved else "WARNING",
            details={"quote_amount": decision.quote_amount, "equity": equity, "daily_pnl": daily_pnl},
        )
        if decision.approved:
            self.broker.buy(snapshot.symbol, decision.quote_amount, reference_price)

    def _account_values(self) -> tuple[float, dict[str, float]]:
        marks = {
            symbol: float(row.get("price") or row.get("close") or 0.0)
            for symbol, row in self._market.items()
        }
        equity = self.storage.get_cash() + sum(
            float(position["quantity"]) * marks.get(
                position["symbol"], float(position["entry_price"])
            )
            for position in self.storage.positions()
        )
        return equity, marks

    def _initialize_daily_baseline(self) -> None:
        day_key = datetime.now(timezone.utc).date().isoformat()
        if self.storage.get_day_start_equity(day_key) is not None:
            return
        for position in self.storage.positions():
            market = self._market.get(position["symbol"], {})
            if market.get("status") != "online" or market.get("price") is None:
                return
        equity, _ = self._account_values()
        self.storage.set_day_start_equity(day_key, equity)

    def _update_symbol(self, symbol: str, values: dict[str, Any]) -> None:
        with self._lock:
            current = self._market.setdefault(symbol, {"symbol": symbol})
            current.update(values)

    def dashboard_state(self) -> dict[str, Any]:
        stored_positions = self.storage.positions()
        with self._lock:
            symbols = list(dict.fromkeys(
                self._symbols + [position["symbol"] for position in stored_positions]
            ))
            market = [
                dict(self._market.get(
                    symbol, {"symbol": symbol, "status": "waiting", "signal": "WAITING"}
                ))
                for symbol in symbols
            ]
            status = self._status
            last_error = self._last_error
            universe_assets = list(self._ranked_assets)
            universe_status = self._universe_status
            universe_error = self._universe_error
            universe_refreshed_at = self._universe_refreshed_at
            tradeable_count = len(self._tradeable_symbols)

        marks = {
            row["symbol"]: float(row.get("price") or row.get("close") or 0.0)
            for row in market
        }
        positions = self.storage.positions()
        for position in positions:
            price = marks.get(position["symbol"], float(position["entry_price"]))
            position["mark_price"] = price
            position["market_value"] = float(position["quantity"]) * price
            position["unrealized_pnl"] = (
                (price - float(position["entry_price"])) * float(position["quantity"])
                - float(position["entry_fee"])
            )

        cash = self.storage.get_cash()
        exposure = sum(float(position["market_value"]) for position in positions)
        equity = cash + exposure
        day_key = datetime.now(timezone.utc).date().isoformat()
        day_start = self.storage.get_day_start_equity(day_key)
        return {
            "application": "Trader Backbone",
            "mode": "PAPER ONLY",
            "status": status,
            "last_error": last_error,
            "started_at": self._started_at,
            "server_time": datetime.now(timezone.utc).isoformat(),
            "config": {
                "timeframe": self.config.timeframe,
                "ma_type": "EMA",
                "ma_period": self.config.ma_period,
                "drop_pct": self.config.drop_pct,
                "poll_seconds": self.config.poll_seconds,
                "max_daily_loss_quote": self.config.max_daily_loss_quote,
                "max_gross_exposure_quote": self.config.max_gross_exposure_quote,
                "max_open_positions": self.config.max_open_positions,
                "market_cap_top_n": self.config.market_cap_top_n,
                "market_cap_quote_currency": self.config.market_cap_quote_currency,
            },
            "universe": {
                "source": "CoinGecko market-cap rank",
                "status": universe_status,
                "top_n": self.config.market_cap_top_n,
                "ranked_count": len(universe_assets),
                "mapped_count": tradeable_count,
                "unmatched_count": sum(
                    not asset.get("binance_symbol") for asset in universe_assets
                ),
                "quote_currency": self.config.market_cap_quote_currency,
                "refreshed_at": universe_refreshed_at,
                "error": universe_error,
                "assets": universe_assets,
            },
            "paused": self.storage.is_paused(),
            "market": market,
            "account": {
                "cash": cash,
                "equity": equity,
                "exposure": exposure,
                "realized_pnl": self.storage.realized_pnl(),
                "daily_pnl": equity - day_start if day_start is not None else 0.0,
                "open_positions": len(positions),
            },
            "positions": positions,
            "fills": self.storage.recent_fills(),
            "events": self.storage.recent_events(),
        }