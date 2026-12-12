"""Value types shared by sizing, signal reading and the trading gateway."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum


class Direction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"


@dataclass(frozen=True)
class Risk:
    """Money a trade idea may lose: a percentage of the Balance, or a fixed amount."""

    percent: Decimal | None = None
    amount: Decimal | None = None

    def __post_init__(self) -> None:
        if (self.percent is None) == (self.amount is None):
            raise ValueError("Risk needs exactly one of percent or amount")
        value = self.percent if self.percent is not None else self.amount
        if value is None or value <= 0:
            raise ValueError("Risk must be greater than zero")
        if self.percent is not None and self.percent > 100:
            raise ValueError("Risk percent must be at most 100")

    @classmethod
    def of_percent(cls, percent: Decimal | int | str) -> Risk:
        return cls(percent=Decimal(str(percent)))

    @classmethod
    def of_amount(cls, amount: Decimal | int | str) -> Risk:
        return cls(amount=Decimal(str(amount)))

    def money(self, balance: Decimal) -> Decimal:
        if self.amount is not None:
            return self.amount
        assert self.percent is not None
        return balance * self.percent / Decimal(100)


@dataclass(frozen=True)
class TradeSignal:
    """An opening trade idea, read from one parse_trading_message result."""

    symbol: str
    direction: Direction
    order_type: OrderType | None
    entry_price: Decimal | None
    entry_range: tuple[Decimal, Decimal] | None
    stop_loss: Decimal
    take_profits: tuple[Decimal, ...]
    stop_limit_price: Decimal | None = None


@dataclass(frozen=True)
class SymbolSpec:
    """What sizing needs to know about a Symbol, as the broker defines it."""

    tick_size: Decimal
    tick_value: Decimal
    """Account-currency value of one tick_size move for 1.00 lot."""
    volume_min: Decimal
    volume_max: Decimal
    volume_step: Decimal


@dataclass(frozen=True)
class Quote:
    bid: Decimal
    ask: Decimal


@dataclass(frozen=True)
class OrderRequest:
    """One Leg, ready to send to the broker."""

    symbol: str
    direction: Direction
    order_type: OrderType
    volume: Decimal
    stop_loss: Decimal
    take_profit: Decimal | None
    price: Decimal | None = None
    """Entry (trigger) price for pending orders; None for market orders."""
    stop_limit_price: Decimal | None = None
    """Limit price placed once a stop-limit order triggers."""


@dataclass(frozen=True)
class OrderOutcome:
    accepted: bool
    message: str = ""
    ticket: int | None = None


@dataclass(frozen=True)
class TradePlan:
    """The sizing result: the Legs to send, and the numbers behind them."""

    balance: Decimal
    risk_money: Decimal
    sizing_entry: Decimal
    loss_per_lot: Decimal
    total_volume: Decimal
    legs: tuple[OrderRequest, ...]

    @property
    def planned_loss(self) -> Decimal:
        """Money lost if every Leg hits its Stop Loss from the sizing entry."""
        return self.total_volume * self.loss_per_lot


@dataclass(frozen=True)
class PlacedLeg:
    request: OrderRequest
    outcome: OrderOutcome


@dataclass(frozen=True)
class TradeResult:
    plan: TradePlan
    placed: tuple[PlacedLeg, ...] = field(default_factory=tuple)

    @property
    def tickets(self) -> tuple[int, ...]:
        return tuple(p.outcome.ticket for p in self.placed if p.outcome.ticket is not None)
