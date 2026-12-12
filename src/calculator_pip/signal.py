"""Read one parse_trading_message result into a TradeSignal."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from .errors import InvalidSignalError, NotAnOpenSignalError, StopLossRequiredError
from .models import Direction, OrderType, TradeSignal

_TAKE_PROFIT_KEYS = tuple(f"take_profit_{n}" for n in range(1, 7))


def read_signal(
    result: Mapping[str, Any],
    *,
    stop_loss: Decimal | str | None = None,
    stop_limit_price: Decimal | str | None = None,
) -> TradeSignal:
    """Turn a parsed ``open_signal`` result into a TradeSignal.

    Only ``stop_loss_1`` is used. When it is missing, pass the Stop Loss the
    user chose as ``stop_loss``; otherwise StopLossRequiredError is raised.
    ``stop_limit_price`` (or a ``stop_limit_price`` key in the result) is needed
    only for ``order_type == "stop_limit"``.
    """
    if result.get("event_type") != "open_signal":
        raise NotAnOpenSignalError(
            f"expected event_type 'open_signal', got {result.get('event_type')!r}"
        )

    symbol = result.get("instrument")
    if not symbol:
        raise InvalidSignalError("signal has no instrument")

    try:
        direction = Direction(str(result.get("direction")).upper())
    except ValueError:
        raise InvalidSignalError(f"unknown direction {result.get('direction')!r}") from None

    raw_type = result.get("order_type")
    try:
        order_type = OrderType(raw_type) if raw_type is not None else None
    except ValueError:
        raise InvalidSignalError(f"unknown order_type {raw_type!r}") from None

    entry_price = _price(result, "entry_price")
    start = _price(result, "entry_range_start")
    end = _price(result, "entry_range_end")
    if (start is None) != (end is None):
        raise InvalidSignalError("entry range needs both entry_range_start and entry_range_end")
    entry_range = (min(start, end), max(start, end)) if start is not None and end is not None else None

    if entry_price is None and entry_range is None and order_type is not OrderType.MARKET:
        raise InvalidSignalError("signal has no entry price or entry range")

    chosen_sl = _decimal(stop_loss, "stop_loss") if stop_loss is not None else _price(result, "stop_loss_1")
    if chosen_sl is None:
        raise StopLossRequiredError(result.get("text"))

    take_profits = tuple(
        tp for tp in (_price(result, key) for key in _TAKE_PROFIT_KEYS) if tp is not None
    )

    if stop_limit_price is None:
        stop_limit_price = result.get("stop_limit_price")
    limit = _decimal(stop_limit_price, "stop_limit_price") if stop_limit_price is not None else None
    if order_type is OrderType.STOP_LIMIT and limit is None:
        raise InvalidSignalError("a stop_limit order needs a stop_limit_price")

    return TradeSignal(
        symbol=str(symbol),
        direction=direction,
        order_type=order_type,
        entry_price=entry_price,
        entry_range=entry_range,
        stop_loss=chosen_sl,
        take_profits=take_profits,
        stop_limit_price=limit,
    )


def _price(result: Mapping[str, Any], key: str) -> Decimal | None:
    value = result.get(key)
    return None if value is None or value == "" else _decimal(value, key)


def _decimal(value: Any, name: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise InvalidSignalError(f"{name} is not a number: {value!r}") from None
    if not number.is_finite() or number <= 0:
        raise InvalidSignalError(f"{name} must be a positive price: {value!r}")
    return number
