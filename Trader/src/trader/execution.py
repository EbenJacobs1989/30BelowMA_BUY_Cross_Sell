from typing import Any

from .storage import Storage


class PaperBroker:
    """Simulate fills locally. This class has no exchange connection."""

    def __init__(self, storage: Storage, commission_bps: float, slippage_bps: float) -> None:
        self.storage = storage
        self.commission_fraction = commission_bps / 10_000.0
        self.slippage_fraction = slippage_bps / 10_000.0

    def buy(self, symbol: str, quote_amount: float, reference_price: float) -> dict[str, Any]:
        if self.storage.position(symbol) is not None:
            raise ValueError(f"A paper position already exists for {symbol}.")
        if reference_price <= 0:
            raise ValueError("Paper fill reference price must be positive.")

        price = reference_price * (1.0 + self.slippage_fraction)
        cash = self.storage.get_cash()
        spend = min(quote_amount, cash / (1.0 + self.commission_fraction))
        fee = spend * self.commission_fraction
        quantity = spend / price
        now = self.storage.now()
        position = {
            "symbol": symbol,
            "quantity": quantity,
            "entry_price": price,
            "entry_notional": spend,
            "entry_fee": fee,
            "entry_time": now,
        }
        self.storage.set_cash(cash - spend - fee)
        self.storage.save_position(position)
        fill = {
            "timestamp": now,
            "symbol": symbol,
            "side": "BUY",
            "quantity": quantity,
            "price": price,
            "fee": fee,
            "realized_pnl": None,
            "note": "Paper fill; ticker reference plus configured slippage.",
        }
        self.storage.add_fill(fill)
        self.storage.add_event(
            "PAPER_BUY", f"Paper entry filled near {price:.6g}.", symbol,
            details={"quantity": quantity, "fee": fee},
        )
        return fill

    def sell(self, symbol: str, reference_price: float, reason: str) -> dict[str, Any]:
        position = self.storage.position(symbol)
        if position is None:
            raise ValueError(f"No paper position exists for {symbol}.")
        if reference_price <= 0:
            raise ValueError("Paper fill reference price must be positive.")

        price = reference_price * (1.0 - self.slippage_fraction)
        quantity = float(position["quantity"])
        gross = quantity * price
        fee = gross * self.commission_fraction
        realized_pnl = gross - fee - float(position["entry_notional"]) - float(position["entry_fee"])
        self.storage.set_cash(self.storage.get_cash() + gross - fee)
        self.storage.delete_position(symbol)
        fill = {
            "timestamp": self.storage.now(),
            "symbol": symbol,
            "side": "SELL",
            "quantity": quantity,
            "price": price,
            "fee": fee,
            "realized_pnl": realized_pnl,
            "note": f"Paper exit: {reason}",
        }
        self.storage.add_fill(fill)
        self.storage.add_event(
            "PAPER_SELL", f"Paper exit filled near {price:.6g}.", symbol,
            details={"quantity": quantity, "fee": fee, "realized_pnl": realized_pnl},
        )
        return fill