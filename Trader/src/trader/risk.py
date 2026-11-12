from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    reason: str
    quote_amount: float = 0.0


class RiskManager:
    def __init__(self, config: Any) -> None:
        self.config = config

    def approve_entry(
        self,
        symbol: str,
        price: float,
        positions: list[dict[str, Any]],
        marks: dict[str, float],
        cash: float,
        daily_pnl: float,
        paused: bool,
    ) -> RiskDecision:
        if paused:
            return RiskDecision(False, "New entries are paused.")
        if price <= 0:
            return RiskDecision(False, "A positive market price is required.")
        if any(position["symbol"] == symbol for position in positions):
            return RiskDecision(False, "A position already exists for this symbol.")
        if len(positions) >= self.config.max_open_positions:
            return RiskDecision(False, "Maximum open paper positions reached.")
        if daily_pnl <= -self.config.max_daily_loss_quote:
            return RiskDecision(False, "Paper daily-loss limit reached.")

        gross_exposure = sum(
            float(position["quantity"]) * marks.get(
                position["symbol"], float(position["entry_price"])
            )
            for position in positions
        )
        quote_amount = min(self.config.order_quote_amount, self.config.max_position_quote)
        if gross_exposure + quote_amount > self.config.max_gross_exposure_quote:
            return RiskDecision(False, "Maximum paper gross exposure would be exceeded.")

        fee_fraction = self.config.commission_bps / 10_000.0
        affordable_amount = cash / (1.0 + fee_fraction)
        quote_amount = min(quote_amount, affordable_amount)
        if quote_amount < 10.0:
            return RiskDecision(False, "Paper cash is below the minimum order amount.")
        return RiskDecision(True, "Paper risk checks passed.", quote_amount)