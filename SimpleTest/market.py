import json
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

COINBASE = "https://api.exchange.coinbase.com"
COINGECKO = "https://api.coingecko.com/api/v3"
STABLE = set("USDT USDC DAI USDS USDE USD1 USDP TUSD FDUSD PYUSD GUSD "
             "USDD USDT0 USDSC USDG RLUSD EURC EURT EURS XSGD BUSD UST USTC "
             "USDX USDY AUSD USDB FRAX FRXUSD LUSD CRVUSD GHO USDC.E USDS.E".split())


class FeedError(RuntimeError):
    pass


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"Invalid price: {value!r}")
    return number


@dataclass(frozen=True)
class Bar:
    start: int
    open: float
    high: float
    low: float
    close: float


class Market:
    def __init__(self):
        self.last_request = 0.0
        self.demo_key = os.getenv("COINGECKO_API_KEY")

    def get(self, root, path, **params):
        headers = {"Accept": "application/json", "User-Agent": "simple-spot-research/1"}
        if root == COINGECKO and self.demo_key:
            headers["x-cg-demo-api-key"] = self.demo_key
        request = Request(f"{root}{path}?{urlencode(params)}", headers=headers)
        delay = 1.0 if root == COINGECKO else 0.16
        time.sleep(max(0, self.last_request + delay - time.monotonic()))
        self.last_request = time.monotonic()
        try:
            with urlopen(request, timeout=12) as result:
                return json.load(result)
        except HTTPError as exc:
            raise FeedError(f"{root}{path}: HTTP {exc.code}") from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise FeedError(f"{root}{path}: {exc}") from exc

    def universe(self, count=50):
        try:
            return self._universe(count)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise FeedError(f"Invalid universe response: {exc}") from exc

    def _universe(self, count):
        products = self.get(COINBASE, "/products")
        if not isinstance(products, list) or not products:
            raise FeedError("Missing Coinbase product catalog")
        usd = {
            row["base_currency"]: row["id"]
            for row in products
            if row["quote_currency"] == "USD"
            and row["status"] == "online"
            and not any(row.get(flag) for flag in (
                "trading_disabled", "cancel_only", "post_only", "limit_only", "auction_mode"
            ))
            and row["base_currency"] not in STABLE
            and re.fullmatch(r"[A-Z0-9.]+-USD", row["id"])
        }
        pegged = set()
        for page in range(1, 21):
            batch = self.get(COINGECKO, "/coins/markets", vs_currency="usd",
                             category="stablecoins", per_page=250, page=page)
            if not isinstance(batch, list) or (page == 1 and not batch):
                raise FeedError("Missing CoinGecko stablecoin classification")
            pegged.update(row["id"] for row in batch)
            if len(batch) < 250:
                break
        else:
            raise FeedError("Stablecoin classification pagination limit exceeded")
        identities = {}
        blocked = set()
        for page in range(1, 21):
            batch = self.get(COINGECKO, "/exchanges/coinbase/tickers", page=page)["tickers"]
            if not isinstance(batch, list) or (page == 1 and not batch):
                raise FeedError("Missing CoinGecko Coinbase ticker identity data")
            if not batch:
                break
            for row in batch:
                base, coin_id = row["base"], row.get("coin_id")
                if row["target"] != "USD" or base not in usd or not coin_id:
                    continue
                if coin_id in pegged:
                    blocked.add(base)
                identities.setdefault(base, set()).add(coin_id)
        else:
            raise FeedError("Coinbase identity pagination limit exceeded")
        by_id = {}
        for base, ids in identities.items():
            if base not in blocked and len(ids) == 1:
                by_id.setdefault(next(iter(ids)), []).append(usd[base])

        selected = []
        seen = set()
        last_rank = 0
        for page in range(1, 21):
            batch = self.get(COINGECKO, "/coins/markets", vs_currency="usd",
                             order="market_cap_desc", per_page=250, page=page)
            if not isinstance(batch, list) or (page == 1 and not batch):
                raise FeedError("Missing CoinGecko market-cap ranking")
            for row in batch:
                rank, coin_id = row["market_cap_rank"], row["id"]
                if not isinstance(rank, int) or rank < 1:
                    continue
                if rank < last_rank or coin_id in seen:
                    raise FeedError("CoinGecko ranking changed during pagination; retry refresh")
                seen.add(coin_id)
                last_rank = rank
                matches = by_id.get(coin_id, [])
                if (coin_id not in pegged and len(matches) == 1
                        and row["symbol"].upper() not in STABLE):
                    selected.append({"product": matches[0], "coin_id": coin_id,
                                     "rank": rank, "market_cap_usd": positive(row["market_cap"])})
                    if len(selected) == count:
                        return {"as_of": int(time.time()), "assets": selected}
            if len(batch) < 250:
                break
        raise FeedError(f"Only {len(selected)} of {count} eligible assets found; no snapshot replaced")

    def bars(self, product, first, end, step):
        """Return finalized candles with opens in [first, end)."""
        candles = {}
        for start in range(first, end, step * 299):
            stop = min(end, start + step * 299)
            rows = self.get(COINBASE, f"/products/{product}/candles",
                            granularity=step, start=utc(start), end=utc(stop))
            if not isinstance(rows, list) or (rows and not isinstance(rows[0], list)):
                raise FeedError(f"{product}: invalid candle response")
            try:
                for ts, low, high, opening, close, _volume in rows:
                    ts = int(ts)
                    if start <= ts < stop:
                        bar = Bar(ts, positive(opening), positive(high), positive(low), positive(close))
                        if ts % step or not bar.low <= min(bar.open, bar.close) <= max(
                            bar.open, bar.close
                        ) <= bar.high:
                            raise ValueError(f"Invalid OHLC at {utc(ts)}")
                        if ts in candles and bar != candles[ts]:
                            raise ValueError(f"Conflicting candles at {utc(ts)}")
                        candles[ts] = bar
            except (TypeError, ValueError) as exc:
                raise FeedError(f"{product}: {exc}") from exc
        return sorted(candles.values(), key=lambda bar: bar.start)

    def tick(self, product):
        row = self.get(COINBASE, f"/products/{product}/ticker")
        try:
            timestamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                raise ValueError("Ticker time has no timezone")
            return int(timestamp.timestamp()), positive(row["price"])
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise FeedError(f"{product}: invalid ticker: {exc}") from exc
