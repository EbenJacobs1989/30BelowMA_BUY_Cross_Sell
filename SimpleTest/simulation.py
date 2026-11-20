import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from statistics import fmean

from market import FeedError


@dataclass(frozen=True)
class Settings:
    step: int = 3600
    ma: str = "EMA"
    period: int = 50
    drop_pct: float = 20
    initial_cash: float = 10000
    stake: float = 500
    max_positions: int = 10
    fee_bps: float = 60
    slippage_bps: float = 10

    def __post_init__(self):
        if self.step not in (60, 300, 900, 3600, 21600, 86400):
            raise ValueError("Unsupported Coinbase candle interval")
        if self.ma not in ("SMA", "EMA", "SMMA") or not 1 <= self.period <= 250:
            raise ValueError("Use SMA, EMA or SMMA with a period of 1-250 bars")
        if not math.isfinite(self.drop_pct) or not 0 < self.drop_pct < 100:
            raise ValueError("drop_pct must be between 0 and 100")
        if not all(math.isfinite(x) and x > 0 for x in (self.initial_cash, self.stake)):
            raise ValueError("Starting cash and stake must be positive and finite")
        if self.stake > self.initial_cash or self.max_positions < 1:
            raise ValueError("Stake must fit starting cash and max_positions must be positive")
        if not all(math.isfinite(x) and 0 <= x < 10000 for x in (
            self.fee_bps, self.slippage_bps
        )):
            raise ValueError("Fee and slippage must be in [0, 10000) basis points")

    @property
    def warmup(self):
        return min(self.period * 5, 1250)


def averages(bars, cfg):
    values = deque(maxlen=cfg.period)
    last = value = None
    for bar in bars:
        if last is not None and bar.start != last + cfg.step:
            values.clear()
            value = None
        last = bar.start
        values.append(bar.close)
        if len(values) < cfg.period:
            yield bar, None
            continue
        if cfg.ma == "SMA" or value is None:
            value = fmean(values)
        else:
            alpha = 2 / (cfg.period + 1) if cfg.ma == "EMA" else 1 / cfg.period
            value += alpha * (bar.close - value)
        yield bar, value


def blank_account(cfg):
    return {"cash": cfg.initial_cash, "positions": {}, "marks": {}}


class Book:
    def __init__(self, cfg, account=None):
        self.cfg = cfg
        self.account = account if account is not None else blank_account(cfg)
        self.positions = self.account["positions"]
        self.marks = self.account["marks"]
        self.events = []

    def log(self, kind, timestamp, product="", **detail):
        self.events.append(dict(kind=kind, timestamp=timestamp, product=product, **detail))

    def enter(self, product, timestamp, reference, ma):
        if product in self.positions:
            return
        if len(self.positions) >= self.cfg.max_positions or self.account["cash"] < self.cfg.stake:
            self.log("entry_skipped", timestamp, product, reason="cash_or_position_limit")
            return
        price = reference * (1 + self.cfg.slippage_bps / 10000)
        fee = self.cfg.stake * self.cfg.fee_bps / (10000 + self.cfg.fee_bps)
        quantity = (self.cfg.stake - fee) / price
        position = dict(entry_time=timestamp, entry_price=price, entry_ma=ma,
                        entry_fee=fee, entry_slippage=(price - reference) * quantity,
                        quantity=quantity, cost=self.cfg.stake)
        self.account["cash"] -= self.cfg.stake
        self.positions[product] = position
        self.marks[product] = [timestamp, reference]
        self.log("entry", timestamp, product, **position)

    def exit(self, product, timestamp, reference, ma, reason):
        position = self.positions.pop(product)
        price = reference * (1 - self.cfg.slippage_bps / 10000)
        gross = position["quantity"] * price
        fee = gross * self.cfg.fee_bps / 10000
        proceeds = gross - fee
        pnl = proceeds - position["cost"]
        self.account["cash"] += proceeds
        self.marks.pop(product, None)
        self.log("exit", timestamp, product, **position, exit_price=price,
                 exit_ma=ma, exit_fee=fee, exit_slippage=(reference - price) * position["quantity"],
                 pnl=pnl, return_pct=100 * pnl / position["cost"], reason=reason,
                 holding_seconds=timestamp - position["entry_time"])

    def equity(self, timestamp):
        market_value = sum(pos["quantity"] * self.marks[product][1]
                           for product, pos in self.positions.items())
        self.log("equity", timestamp, equity=self.account["cash"] + market_value,
                 cash=self.account["cash"], market_value=market_value,
                 positions=len(self.positions))


def backtest(cfg, universe, histories, first, end, issues):
    book = Book(cfg)
    grid = defaultdict(dict)
    ranks = {asset["product"]: asset["rank"] for asset in universe["assets"]}
    pending = {}
    prior = {}
    for product, bars in histories.items():
        for bar, ma in averages(bars, cfg):
            if bar.start < first:
                prior[product] = (bar.start, ma)
            else:
                grid[bar.start][product] = (bar, ma)
    for timestamp in range(first, end, cfg.step):
        rows = grid.get(timestamp, {})
        ordered = sorted(rows, key=lambda product: (ranks[product], product))
        thresholds = {
            product: ma for product, (start, ma) in prior.items()
            if start == timestamp - cfg.step and ma is not None
        }
        # Gap exits occur at the open. An intrabar exit cannot fund an earlier entry.
        for product in ordered:
            ma = thresholds.get(product)
            bar, _ = rows[product]
            if product in book.positions and ma is not None and bar.open > ma:
                book.exit(product, timestamp, bar.open, ma, "above_ma_at_open")
        for product, signal_ma in pending.items():
            if product not in rows:
                book.log("entry_skipped", timestamp, product, reason="missing_next_open")
            elif rows[product][0].open > signal_ma:
                book.log("entry_skipped", timestamp, product, reason="open_above_signal_ma")
            else:
                book.enter(product, timestamp, rows[product][0].open, signal_ma)
        pending = {}
        for product in ordered:
            ma = thresholds.get(product)
            bar, close_ma = rows[product]
            if product in book.positions and ma is not None and bar.high > ma:
                reference = max(ma, bar.open)
                book.exit(product, timestamp + cfg.step, reference, ma, "high_above_ma")
            if product in book.positions:
                book.marks[product] = [timestamp + cfg.step, bar.close]
            if (product not in book.positions and close_ma is not None
                    and bar.close <= close_ma * (1 - cfg.drop_pct / 100)):
                pending[product] = close_ma
                book.log("entry_signal", timestamp + cfg.step, product, price=bar.close, ma=close_ma)
            prior[product] = (timestamp, close_ma)
        book.equity(timestamp + cfg.step)
    for product in pending:
        book.log("entry_skipped", end, product, reason="end_of_test")
    for issue in issues:
        book.log("coverage", end, **issue)
    return book


def paper_cycle(market, cfg, state, refresh_seconds, freshness, clock=None):
    clock = time.time if clock is None else clock
    now = int(clock())
    book = Book(cfg, state.setdefault("account", blank_account(cfg)))
    indicators = state.setdefault("indicators", {})
    snapshot = state.get("universe")
    if not snapshot or now - snapshot["as_of"] >= refresh_seconds:
        # Bound failed refresh retries independently of the snapshot lifetime.
        if now >= state.get("retry_at", 0):
            try:
                snapshot = state["universe"] = market.universe()
                state.pop("retry_at", None)
                book.log("universe_refresh", int(clock()), snapshot=snapshot)
            except FeedError as exc:
                book.log("feed_error", now, reason=str(exc))
                state["retry_at"] = now + min(60, refresh_seconds)
    now = int(clock())
    active = [asset["product"] for asset in snapshot["assets"]] if snapshot else []
    current = now - now % cfg.step
    monitored = list(dict.fromkeys([*book.positions, *active]))
    tradable = set(active)
    for product in set(indicators) - set(monitored):
        del indicators[product]
    for product in monitored:
        previous = indicators.get(product)
        if previous is None or previous["end"] != current:
            try:
                # The last candle is the one that ended at `current`.
                bars = market.bars(product, current - cfg.warmup * cfg.step, current, cfg.step)
                latest = deque(averages(bars, cfg), maxlen=1)
                if not latest or latest[0][0].start != current - cfg.step:
                    book.log("data_gap", now, product, reason="missing_last_completed_candle")
                    continue
                bar, ma = latest[0]
                if (cfg.ma != "SMA" and previous is not None
                        and previous["end"] == current - cfg.step
                        and previous["ma"] is not None):
                    alpha = 2 / (cfg.period + 1) if cfg.ma == "EMA" else 1 / cfg.period
                    ma = previous["ma"] + alpha * (bar.close - previous["ma"])
                indicators[product] = {"end": current, "ma": ma}
                if ma is None:
                    book.log("data_gap", now, product, reason="insufficient_contiguous_ma_history")
                    continue
                signal = (previous is not None and previous["end"] == current - cfg.step
                          and product in tradable and product not in book.positions
                          and bar.close <= ma * (1 - cfg.drop_pct / 100))
            except FeedError as exc:
                book.log("feed_error", now, product, reason=str(exc))
                continue
        else:
            ma = previous["ma"]
            signal = False
        if ma is None or not (signal or product in book.positions):
            continue
        if signal:
            book.log("entry_signal", current, product, price=bar.close, ma=ma)
        try:
            tick_time, price = market.tick(product)
        except FeedError as exc:
            book.log("feed_error", int(clock()), product, reason=str(exc))
            continue
        observed = int(clock())
        if not (current <= tick_time <= observed + 2 and observed - tick_time <= freshness
                and observed < current + cfg.step):
            book.log("stale_ticker", observed, product, ticker_time=tick_time)
            continue
        if product in book.positions:
            old_mark = book.marks[product][0]
            if tick_time < old_mark:
                book.log("stale_ticker", observed, product, ticker_time=tick_time)
                continue
            book.marks[product] = [tick_time, price]
            if price > ma:
                book.exit(product, observed, price, ma, "ticker_above_ma")
        elif signal:
            if (snapshot and observed - snapshot["as_of"] < refresh_seconds
                    and observed - current <= freshness and price <= ma):
                book.enter(product, observed, price, ma)
                if product in book.positions:
                    book.marks[product] = [tick_time, price]
            else:
                book.log("entry_skipped", observed, product,
                         reason="stale_ranking_or_signal_or_price_above_ma")
    state["exit_only"] = sorted(set(book.positions) - tradable)
    book.equity(int(clock()))
    return book
