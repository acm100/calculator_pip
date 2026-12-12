"""Place and update trades through a TradingGateway.

Stateless: the caller keeps which tickets belong to which trade idea.
Closing trades is out of scope (the caller does it through api_mt5).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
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

        Every Leg is sent even if an earlier one is rejected or the broker
        fails on it; each outcome is returned so the caller can decide what
        to do (a failed Leg's outcome may be unknown: check the account).
        """
        plan = self.plan(parsed_result, risk, stop_loss=stop_loss, stop_limit_price=stop_limit_price)
        return self.execute(plan)

    def execute(self, plan: TradePlan) -> TradeResult:
        placed = []
        for leg in plan.legs:
            try:
                outcome = self._gateway.place_order(leg)
            except Exception as exc:  # noqa: BLE001 - one Leg's failure must not hide the others' tickets
                outcome = _failed(exc)
            placed.append(PlacedLeg(leg, outcome))
        return TradeResult(plan=plan, placed=tuple(placed))

    def update_levels(
        self,
        tickets: Iterable[int],
        *,
        stop_loss: Decimal | str | None = None,
        take_profit: Decimal | str | None = None,
    ) -> dict[int, OrderOutcome]:
        """Set a new Stop Loss and/or Take Profit on each position.

        Returns one outcome per ticket; a ticket the broker fails on is
        reported as rejected and the remaining tickets are still updated.
        """
        if stop_loss is None and take_profit is None:
            raise ValueError("give a stop_loss, a take_profit, or both")
        sl = None if stop_loss is None else Decimal(str(stop_loss))
        tp = None if take_profit is None else Decimal(str(take_profit))
        return _each(tickets, lambda t: self._gateway.modify_position(t, stop_loss=sl, take_profit=tp))

    def move_to_break_even(self, tickets: Iterable[int]) -> dict[int, OrderOutcome]:
        """Move each position's Stop Loss to its own open price.

        Returns one outcome per ticket; a ticket the broker fails on is
        reported as rejected and the remaining tickets are still moved.
        """
        return _each(
            tickets,
            lambda t: self._gateway.modify_position(t, stop_loss=self._gateway.get_position_open_price(t)),
        )


def _each(tickets: Iterable[int], action: Callable[[int], OrderOutcome]) -> dict[int, OrderOutcome]:
    """Run ``action`` per ticket, turning any broker error into that ticket's rejected outcome."""
    outcomes: dict[int, OrderOutcome] = {}
    for ticket in tickets:
        try:
            outcomes[ticket] = action(ticket)
        except Exception as exc:  # noqa: BLE001 - one ticket's failure must not hide the others' outcomes
            outcomes[ticket] = _failed(exc, ticket)
    return outcomes


def _failed(exc: Exception, ticket: int | None = None) -> OrderOutcome:
    message = str(exc.args[0]) if isinstance(exc, KeyError) and exc.args else str(exc)
    return OrderOutcome(accepted=False, message=f"{type(exc).__name__}: {message}", ticket=ticket)
