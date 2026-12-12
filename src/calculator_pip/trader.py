"""Place and update trades through a TradingGateway.

Stateless: the caller keeps which tickets belong to which trade idea.
Closing trades is out of scope (the caller does it through api_mt5).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import Any

from .gateway import TradingGateway
from .models import OrderOutcome, PlacedLeg, Risk, TradePlan, TradeResult
from .signal import read_signal
from .sizing import plan_trade


class Trader:
    def __init__(self, gateway: TradingGateway) -> None:
        self._gateway = gateway

    def plan(
        self,
        parsed_result: Mapping[str, Any],
        risk: Risk,
        *,
        stop_loss: Decimal | str | None = None,
        stop_limit_price: Decimal | str | None = None,
    ) -> TradePlan:
        """Size a parsed ``open_signal`` without sending anything.

        Raises StopLossRequiredError when the signal has no Stop Loss: ask the
        user for one and call again with ``stop_loss``.
        """
        signal = read_signal(parsed_result, stop_loss=stop_loss, stop_limit_price=stop_limit_price)
        return plan_trade(
            signal,
            balance=self._gateway.get_balance(),
            risk=risk,
            spec=self._gateway.get_symbol_spec(signal.symbol),
            quote=self._gateway.get_quote(signal.symbol),
            netting=self._gateway.is_netting_account(),
        )

    def open_trade(
        self,
        parsed_result: Mapping[str, Any],
        risk: Risk,
        *,
        stop_loss: Decimal | str | None = None,
        stop_limit_price: Decimal | str | None = None,
    ) -> TradeResult:
        """Size a parsed ``open_signal`` and send one order per Leg.

        Every Leg is sent even if an earlier one is rejected; each outcome is
        returned so the caller can decide what to do.
        """
        plan = self.plan(parsed_result, risk, stop_loss=stop_loss, stop_limit_price=stop_limit_price)
        return self.execute(plan)

    def execute(self, plan: TradePlan) -> TradeResult:
        placed = tuple(PlacedLeg(leg, self._gateway.place_order(leg)) for leg in plan.legs)
        return TradeResult(plan=plan, placed=placed)

    def update_levels(
        self,
        tickets: Iterable[int],
        *,
        stop_loss: Decimal | str | None = None,
        take_profit: Decimal | str | None = None,
    ) -> dict[int, OrderOutcome]:
        """Set a new Stop Loss and/or Take Profit on each position."""
        if stop_loss is None and take_profit is None:
            raise ValueError("give a stop_loss, a take_profit, or both")
        sl = None if stop_loss is None else Decimal(str(stop_loss))
        tp = None if take_profit is None else Decimal(str(take_profit))
        return {
            ticket: self._gateway.modify_position(ticket, stop_loss=sl, take_profit=tp)
            for ticket in tickets
        }

    def move_to_break_even(self, tickets: Iterable[int]) -> dict[int, OrderOutcome]:
        """Move each position's Stop Loss to its own open price."""
        return {
            ticket: self._gateway.modify_position(
                ticket, stop_loss=self._gateway.get_position_open_price(ticket)
            )
            for ticket in tickets
        }
