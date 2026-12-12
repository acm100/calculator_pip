"""An in-memory TradingGateway that records every call, for the test UI.

Nothing reaches a broker: values come from settings the user types, orders
fill at once (market at the ask/bid, pending at their own price), and every
call is kept as a JSON-ready record.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from decimal import Decimal
from enum import Enum
from typing import Any, TypeVar

from .models import Direction, OrderOutcome, OrderRequest, OrderType, Quote, SymbolSpec

T = TypeVar("T")


class SimulatedGateway:
    def __init__(
        self,
        *,
        balance: Decimal = Decimal("10000"),
        netting: bool = False,
        specs: Mapping[str, SymbolSpec] | None = None,
        quotes: Mapping[str, Quote] | None = None,
    ) -> None:
        self.balance = balance
        self.netting = netting
        self.specs: dict[str, SymbolSpec] = dict(specs or {})
        self.quotes: dict[str, Quote] = dict(quotes or {})
        self.positions: dict[int, dict[str, Any]] = {}
        self.calls: list[dict[str, Any]] = []
        self._next_ticket = 100000

    # TradingGateway

    def get_balance(self) -> Decimal:
        return self._record("get_balance", {}, self.balance)

    def is_netting_account(self) -> bool:
        return self._record("is_netting_account", {}, self.netting)

    def get_symbol_spec(self, symbol: str) -> SymbolSpec:
        if symbol not in self.specs:
            self._record_error("get_symbol_spec", {"symbol": symbol}, f"no symbol settings for {symbol}")
            raise KeyError(f"no symbol settings for {symbol!r}: add it to the symbol settings")
        return self._record("get_symbol_spec", {"symbol": symbol}, self.specs[symbol])

    def get_quote(self, symbol: str) -> Quote:
        if symbol not in self.quotes:
            self._record_error("get_quote", {"symbol": symbol}, f"no quote for {symbol}")
            raise KeyError(f"no quote for {symbol!r}")
        return self._record("get_quote", {"symbol": symbol}, self.quotes[symbol])

    def place_order(self, order: OrderRequest) -> OrderOutcome:
        self._next_ticket += 1
        ticket = self._next_ticket
        quote = self.quotes.get(order.symbol)
        if order.order_type is OrderType.MARKET:
            if quote is None:
                outcome = OrderOutcome(accepted=False, message=f"no quote for {order.symbol}")
                return self._record("place_order", {"order": order}, outcome)
            fill = quote.ask if order.direction is Direction.BUY else quote.bid
        elif order.order_type is OrderType.STOP_LIMIT and order.stop_limit_price is not None:
            fill = order.stop_limit_price
        else:
            assert order.price is not None
            fill = order.price
        self.positions[ticket] = {
            "ticket": ticket,
            "symbol": order.symbol,
            "direction": order.direction,
            "order_type": order.order_type,
            "volume": order.volume,
            "price_open": fill,
            "stop_loss": order.stop_loss,
            "take_profit": order.take_profit,
        }
        outcome = OrderOutcome(accepted=True, message="filled (simulated)", ticket=ticket)
        return self._record("place_order", {"order": order}, outcome)

    def modify_position(
        self,
        ticket: int,
        *,
        stop_loss: Decimal | None = None,
        take_profit: Decimal | None = None,
    ) -> OrderOutcome:
        args = {"ticket": ticket, "stop_loss": stop_loss, "take_profit": take_profit}
        position = self.positions.get(ticket)
        if position is None:
            return self._record("modify_position", args, OrderOutcome(False, f"no position {ticket}"))
        if stop_loss is not None:
            position["stop_loss"] = stop_loss
        if take_profit is not None:
            position["take_profit"] = take_profit
        return self._record("modify_position", args, OrderOutcome(True, "modified (simulated)", ticket))

    def get_position_open_price(self, ticket: int) -> Decimal:
        position = self.positions.get(ticket)
        if position is None:
            self._record_error("get_position_open_price", {"ticket": ticket}, f"no position {ticket}")
            raise KeyError(f"no position {ticket}")
        price: Decimal = position["price_open"]
        return self._record("get_position_open_price", {"ticket": ticket}, price)

    # Helpers for the UI

    def take_calls(self) -> list[dict[str, Any]]:
        """Return the calls recorded since the last take, and forget them."""
        calls, self.calls = self.calls, []
        return calls

    def _record(self, call: str, args: dict[str, Any], result: T) -> T:
        self.calls.append({"call": call, "args": to_json(args), "returns": to_json(result)})
        return result

    def _record_error(self, call: str, args: dict[str, Any], error: str) -> None:
        self.calls.append({"call": call, "args": to_json(args), "error": error})


def to_json(value: Any) -> Any:
    """Turn dataclasses, Decimals and Enums into JSON-ready values."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_json(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    return value
