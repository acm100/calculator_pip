"""The interface this module calls to reach the broker.

calculator_pip does not depend on api_mt5. The larger application implements
TradingGateway with an adapter over its api_mt5 client and passes it in.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol, runtime_checkable

from .models import OrderOutcome, OrderRequest, Quote, SymbolSpec


@runtime_checkable
class TradingGateway(Protocol):
    def get_balance(self) -> Decimal:
        """The account Balance, in the account currency."""
        ...

    def is_netting_account(self) -> bool:
        """True if the account merges positions on one Symbol into one."""
        ...

    def get_symbol_spec(self, symbol: str) -> SymbolSpec:
        """Tick size, tick value per 1.00 lot and the Volume limits of a Symbol."""
        ...

    def get_quote(self, symbol: str) -> Quote:
        """The current bid and ask of a Symbol."""
        ...

    def place_order(self, order: OrderRequest) -> OrderOutcome:
        """Send one market, limit, stop or stop-limit order."""
        ...

    def modify_position(
        self,
        ticket: int,
        *,
        stop_loss: Decimal | None = None,
        take_profit: Decimal | None = None,
    ) -> OrderOutcome:
        """Change a position's levels; None leaves that level unchanged."""
        ...

    def get_position_open_price(self, ticket: int) -> Decimal:
        """The price an open position was filled at."""
        ...
