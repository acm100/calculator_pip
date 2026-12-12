"""Risk-based Volume sizing: pure arithmetic, no broker calls.

Volume = Risk money / loss per 1.00 lot, where
loss per 1.00 lot = |sizing entry - Stop Loss| / tick_size * tick_value.
This is the goldlotcalculator.com formula with the pip value taken from the
broker's tick value, so it holds for any Symbol.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal

from .errors import InvalidSignalError, NettingAccountError, VolumeTooSmallError
from .models import (
    Direction,
    OrderRequest,
    OrderType,
    Quote,
    Risk,
    SymbolSpec,
    TradePlan,
    TradeSignal,
)


def plan_trade(
    signal: TradeSignal,
    *,
    balance: Decimal,
    risk: Risk,
    spec: SymbolSpec,
    quote: Quote,
    netting: bool,
) -> TradePlan:
    """Size a trade idea and split it into one Leg per Take Profit."""
    _check_spec(spec)
    leg_count = max(1, len(signal.take_profits))
    if netting and leg_count > 1:
        raise NettingAccountError(
            f"{leg_count} Take Profits need {leg_count} separate positions, "
            "which a netting account cannot hold"
        )

    order_type, order_price = resolve_order(signal, quote)
    fill_price = _fill_price(signal, order_type, order_price, quote)
    candidates = [fill_price, *_signal_entries(signal)]
    _check_stop_loss_side(signal, candidates)

    sizing_entry = max(candidates, key=lambda price: abs(price - signal.stop_loss))
    loss_per_lot = abs(sizing_entry - signal.stop_loss) / spec.tick_size * spec.tick_value
    risk_money = risk.money(balance)
    if risk_money <= 0:
        raise InvalidSignalError("Risk money is zero: check the Balance")

    leg_volume = _floor_to_step(risk_money / loss_per_lot / leg_count, spec.volume_step)
    leg_volume = min(leg_volume, _floor_to_step(spec.volume_max, spec.volume_step))
    if leg_volume < spec.volume_min:
        raise VolumeTooSmallError(
            f"Risk of {risk_money} allows {risk_money / loss_per_lot:.4f} lots in total, "
            f"under {spec.volume_min} per Leg across {leg_count} Leg(s)"
        )

    take_profits: tuple[Decimal | None, ...] = signal.take_profits or (None,)
    legs = tuple(
        OrderRequest(
            symbol=signal.symbol,
            direction=signal.direction,
            order_type=order_type,
            volume=leg_volume,
            stop_loss=signal.stop_loss,
            take_profit=tp,
            price=order_price,
            stop_limit_price=signal.stop_limit_price if order_type is OrderType.STOP_LIMIT else None,
        )
        for tp in take_profits
    )
    return TradePlan(
        balance=balance,
        risk_money=risk_money,
        sizing_entry=sizing_entry,
        loss_per_lot=loss_per_lot,
        total_volume=leg_volume * leg_count,
        legs=legs,
    )


def resolve_order(signal: TradeSignal, quote: Quote) -> tuple[OrderType, Decimal | None]:
    """Pick the order type and entry price, given the current Quote.

    An explicit order type is kept. When the signal gives none, compare the
    entry with the price a market order would fill at: inside an entry range
    (or exactly at the entry) is a market order, a better price is a limit
    order, a worse one is a stop order. With a range, a pending order waits at
    the end of the range nearest the current price.
    """
    market = quote.ask if signal.direction is Direction.BUY else quote.bid
    if signal.order_type is OrderType.MARKET:
        return OrderType.MARKET, None

    if signal.entry_range is not None:
        low, high = signal.entry_range
        entry = min((low, high), key=lambda price: abs(price - market))
        inside = low <= market <= high
    else:
        assert signal.entry_price is not None
        entry = signal.entry_price
        inside = entry == market

    if signal.order_type is not None:
        return signal.order_type, entry
    if inside:
        return OrderType.MARKET, None
    better = entry < market if signal.direction is Direction.BUY else entry > market
    return (OrderType.LIMIT if better else OrderType.STOP), entry


def _fill_price(
    signal: TradeSignal, order_type: OrderType, order_price: Decimal | None, quote: Quote
) -> Decimal:
    if order_type is OrderType.MARKET:
        return quote.ask if signal.direction is Direction.BUY else quote.bid
    if order_type is OrderType.STOP_LIMIT:
        assert signal.stop_limit_price is not None
        return signal.stop_limit_price
    assert order_price is not None
    return order_price


def _signal_entries(signal: TradeSignal) -> list[Decimal]:
    entries = [] if signal.entry_price is None else [signal.entry_price]
    if signal.entry_range is not None:
        entries.extend(signal.entry_range)
    return entries


def _check_stop_loss_side(signal: TradeSignal, entries: list[Decimal]) -> None:
    if signal.direction is Direction.BUY and signal.stop_loss >= min(entries):
        raise InvalidSignalError(f"BUY Stop Loss {signal.stop_loss} must be below the entry")
    if signal.direction is Direction.SELL and signal.stop_loss <= max(entries):
        raise InvalidSignalError(f"SELL Stop Loss {signal.stop_loss} must be above the entry")


def _floor_to_step(volume: Decimal, step: Decimal) -> Decimal:
    return (volume / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _check_spec(spec: SymbolSpec) -> None:
    for name in ("tick_size", "tick_value", "volume_min", "volume_max", "volume_step"):
        if getattr(spec, name) <= 0:
            raise ValueError(f"SymbolSpec.{name} must be greater than zero")
