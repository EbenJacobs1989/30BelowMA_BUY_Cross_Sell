from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class TraderConfig:
    fallback_symbols: tuple[str, ...]
    timeframe: str
    poll_seconds: int
    candle_limit: int
    market_cap_top_n: int
    market_cap_quote_currency: str
    market_cap_refresh_seconds: int
    market_cap_retry_seconds: int
    ma_period: int
    drop_pct: float
    starting_quote_balance: float
    order_quote_amount: float
    max_position_quote: float
    max_gross_exposure_quote: float
    max_open_positions: int
    max_daily_loss_quote: float
    commission_bps: float
    slippage_bps: float
    dashboard_port: int
    refresh_seconds: int


def load_config(path: Path) -> TraderConfig:
    raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    market = raw["market_data"]
    universe = raw["universe"]
    strategy = raw["strategy"]
    paper = raw["paper"]
    dashboard = raw["dashboard"]

    config = TraderConfig(
        fallback_symbols=tuple(market["fallback_symbols"]),
        timeframe=str(market["timeframe"]),
        poll_seconds=int(market["poll_seconds"]),
        candle_limit=int(market["candle_limit"]),
        market_cap_top_n=int(universe["top_n"]),
        market_cap_quote_currency=str(universe["quote_currency"]),
        market_cap_refresh_seconds=int(universe["refresh_seconds"]),
        market_cap_retry_seconds=int(universe["retry_seconds"]),
        ma_period=int(strategy["ma_period"]),
        drop_pct=float(strategy["drop_pct"]),
        starting_quote_balance=float(paper["starting_quote_balance"]),
        order_quote_amount=float(paper["order_quote_amount"]),
        max_position_quote=float(paper["max_position_quote"]),
        max_gross_exposure_quote=float(paper["max_gross_exposure_quote"]),
        max_open_positions=int(paper["max_open_positions"]),
        max_daily_loss_quote=float(paper["max_daily_loss_quote"]),
        commission_bps=float(paper["commission_bps"]),
        slippage_bps=float(paper["slippage_bps"]),
        dashboard_port=int(dashboard["port"]),
        refresh_seconds=int(dashboard["refresh_seconds"]),
    )

    if not config.fallback_symbols:
        raise ValueError("Configure at least one fallback market-data symbol.")
    if config.ma_period < 2 or config.candle_limit < config.ma_period + 5:
        raise ValueError("candle_limit must be at least ma_period + 5.")
    if not 0 < config.drop_pct < 1:
        raise ValueError("drop_pct must be between 0 and 1.")
    if config.poll_seconds < 5 or config.max_open_positions < 1:
        raise ValueError("poll_seconds must be >= 5 and max_open_positions must be positive.")
    if config.market_cap_top_n < 1 or config.market_cap_refresh_seconds < 60:
        raise ValueError("Market-cap top_n must be positive and refresh_seconds must be >= 60.")
    if config.market_cap_retry_seconds < 30:
        raise ValueError("Market-cap retry_seconds must be >= 30.")
    if config.order_quote_amount <= 0 or config.max_position_quote <= 0:
        raise ValueError("Paper order and position limits must be positive.")

    return config