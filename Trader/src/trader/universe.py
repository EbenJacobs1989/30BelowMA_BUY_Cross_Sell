import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _http_json(url: str, headers: dict[str, str]) -> Any:
    request = Request(url, headers=headers)
    with urlopen(request, timeout=20) as response:
        return json.load(response)


@dataclass(frozen=True)
class MarketCapUniverseResult:
    symbols: list[str]
    assets: list[dict[str, Any]]
    top_n: int
    quote_currency: str
    refreshed_at: str
    source: str = "CoinGecko market-cap rank"

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbols": self.symbols,
            "assets": self.assets,
            "top_n": self.top_n,
            "quote_currency": self.quote_currency,
            "refreshed_at": self.refreshed_at,
            "source": self.source,
            "ranked_count": len(self.assets),
            "mapped_count": len(self.symbols),
            "unmatched_count": max(0, len(self.assets) - len(self.symbols)),
        }


class CoinGeckoMarketCapUniverse:
    def __init__(
        self,
        top_n: int,
        quote_currency: str,
        api_key: str = "",
        fetch_json: Callable[[str, dict[str, str]], Any] = _http_json,
    ) -> None:
        self.top_n = top_n
        self.quote_currency = quote_currency.upper()
        self.api_key = api_key
        self.fetch_json = fetch_json

    def fetch(self, exchange: Any) -> MarketCapUniverseResult:
        query = urlencode({
            "vs_currency": "usd",
            "order": "market_cap_desc",
            "per_page": self.top_n,
            "page": 1,
            "sparkline": "false",
        })
        headers = {"Accept": "application/json", "User-Agent": "trader-backbone/0.1"}
        if self.api_key:
            headers["x-cg-demo-api-key"] = self.api_key
        response = self.fetch_json(
            f"https://api.coingecko.com/api/v3/coins/markets?{query}", headers
        )
        if not isinstance(response, list) or not response:
            raise ValueError("CoinGecko returned an empty or invalid market-cap ranking.")

        markets = exchange.load_markets()
        base_to_symbol: dict[str, str] = {}
        for symbol, market in markets.items():
            if (
                market.get("spot")
                and market.get("active")
                and str(market.get("quote", "")).upper() == self.quote_currency
            ):
                base_to_symbol[str(market.get("base", "")).upper()] = symbol

        sorted_coins = sorted(
            response,
            key=lambda coin: int(coin.get("market_cap_rank") or self.top_n + 1),
        )[: self.top_n]
        ranked_rows = []
        mapped_bases: set[str] = set()
        for index, coin in enumerate(sorted_coins, start=1):
            rank = int(coin.get("market_cap_rank") or index)
            base = str(coin.get("symbol", "")).upper()
            matched_symbol = base_to_symbol.get(base)
            status = "no_active_spot_pair"
            if matched_symbol and base in mapped_bases:
                matched_symbol = None
                status = "duplicate_symbol_unmapped"
            elif matched_symbol:
                mapped_bases.add(base)
                status = "mapped"
            ranked_rows.append({
                "rank": rank,
                "coin_id": str(coin.get("id", "")),
                "name": str(coin.get("name", base)),
                "symbol": base,
                "market_cap_usd": coin.get("market_cap"),
                "binance_symbol": matched_symbol,
                "status": status,
            })

        ranked_rows.sort(key=lambda row: row["rank"])
        symbols = list(dict.fromkeys(
            row["binance_symbol"] for row in ranked_rows if row["binance_symbol"]
        ))
        return MarketCapUniverseResult(
            symbols=symbols,
            assets=ranked_rows,
            top_n=self.top_n,
            quote_currency=self.quote_currency,
            refreshed_at=datetime.now(timezone.utc).isoformat(),
        )