from decimal import Decimal as D

import pytest

from calculator_pip import (
    InvalidSignalError,
    NettingAccountError,
    NotAnOpenSignalError,
    OrderOutcome,
    OrderType,
    Quote,
    Risk,
    StopLossRequiredError,
    SymbolSpec,
    Trader,
    TradingGateway,
    VolumeTooSmallError,
)

# XAUUSD with 100 oz per lot: a 0.01 move is worth $1 per 1.00 lot.
GOLD = SymbolSpec(
    tick_size=D("0.01"), tick_value=D("1"), volume_min=D("0.01"), volume_max=D("100"), volume_step=D("0.01")
)


class FakeGateway:
    def __init__(self, *, balance="5400", bid="3660", ask="3660", netting=False, spec=GOLD):
        self.balance = D(balance)
        self.quote = Quote(bid=D(bid), ask=D(ask))
        self.netting = netting
        self.spec = spec
        self.orders = []
        self.modified = []
        self.open_prices = {}
        self.failing_tickets = set()
        self.failing_order_numbers = set()
        self._next = 1000

    def get_balance(self):
        return self.balance

    def is_netting_account(self):
        return self.netting

    def get_symbol_spec(self, symbol):
        return self.spec

    def get_quote(self, symbol):
        return self.quote

    def place_order(self, order):
        if len(self.orders) + 1 in self.failing_order_numbers:
            self.orders.append(None)
            raise ConnectionError("outcome unknown")
        self.orders.append(order)
        self._next += 1
        return OrderOutcome(accepted=True, ticket=self._next)

    def modify_position(self, ticket, *, stop_loss=None, take_profit=None):
        if ticket in self.failing_tickets:
            raise ConnectionError("worker timed out")
        self.modified.append((ticket, stop_loss, take_profit))
        return OrderOutcome(accepted=True, ticket=ticket)

    def get_position_open_price(self, ticket):
        return self.open_prices[ticket]


def signal(**overrides):
    """A record shaped like parse_trading_message's parsed_results.json."""
    base = {
        "event_type": "open_signal",
        "instrument": "XAUUSD",
        "direction": "BUY",
        "order_type": None,
        "entry_price": "3655",
        "entry_range_start": None,
        "entry_range_end": None,
        "text": "$XAUUSD - BUY\nEntry: 3655\nSL: 3649\nTargets: 3657 / 3661 / 3665",
        "stop_loss_1": "3649",
        "stop_loss_2": None,
        "take_profit_1": "3657",
        "take_profit_2": "3661",
        "take_profit_3": "3665",
        "take_profit_4": None,
        "take_profit_5": None,
        "take_profit_6": None,
    }
    base.update(overrides)
    return base


def test_gateway_fake_matches_the_interface():
    assert isinstance(FakeGateway(), TradingGateway)


def test_three_take_profits_split_the_volume_into_three_legs():
    # 1% of 5400 = 54; SL distance 6.00 = 600 ticks = $600 per lot; 54 / 600 = 0.09 lots.
    gw = FakeGateway()
    result = Trader(gw).open_trade(signal(), Risk.of_percent(1))

    assert result.plan.total_volume == D("0.09")
    assert [o.volume for o in gw.orders] == [D("0.03")] * 3
    assert [o.take_profit for o in gw.orders] == [D("3657"), D("3661"), D("3665")]
    assert all(o.stop_loss == D("3649") for o in gw.orders)
    assert result.tickets == (1001, 1002, 1003)


def test_uneven_split_rounds_each_leg_down():
    # 60 / 600 = 0.10 lots over 3 Legs -> 0.03 each, total 0.09: never above Risk.
    gw = FakeGateway()
    plan = Trader(gw).plan(signal(), Risk.of_amount(60))
    assert [leg.volume for leg in plan.legs] == [D("0.03")] * 3
    assert plan.planned_loss <= plan.risk_money


def test_leg_below_minimum_volume_is_refused():
    with pytest.raises(VolumeTooSmallError):
        Trader(FakeGateway()).plan(signal(), Risk.of_amount(12))  # 0.02 lots over 3 Legs


def test_volume_is_capped_at_the_broker_maximum():
    spec = SymbolSpec(D("0.01"), D("1"), D("0.01"), D("0.05"), D("0.01"))
    plan = Trader(FakeGateway(spec=spec)).plan(signal(), Risk.of_percent(50))
    assert [leg.volume for leg in plan.legs] == [D("0.05")] * 3


def test_netting_account_refuses_several_take_profits():
    with pytest.raises(NettingAccountError):
        Trader(FakeGateway(netting=True)).plan(signal(), Risk.of_percent(1))


def test_netting_account_accepts_a_single_take_profit():
    plan = Trader(FakeGateway(netting=True)).plan(
        signal(take_profit_2=None, take_profit_3=None), Risk.of_percent(1)
    )
    assert [leg.volume for leg in plan.legs] == [D("0.09")]


def test_no_take_profit_opens_one_leg_without_one():
    plan = Trader(FakeGateway()).plan(
        signal(take_profit_1=None, take_profit_2=None, take_profit_3=None), Risk.of_percent(1)
    )
    assert len(plan.legs) == 1
    assert plan.legs[0].take_profit is None
    assert plan.legs[0].volume == D("0.09")


def test_missing_stop_loss_asks_for_one_then_accepts_it():
    trader = Trader(FakeGateway())
    with pytest.raises(StopLossRequiredError) as raised:
        trader.plan(signal(stop_loss_1=None), Risk.of_percent(1))
    assert "Stop Loss" in raised.value.question

    plan = trader.plan(signal(stop_loss_1=None), Risk.of_percent(1), stop_loss="3649")
    assert plan.total_volume == D("0.09")


def test_only_stop_loss_1_is_used():
    plan = Trader(FakeGateway()).plan(signal(stop_loss_2="3600"), Risk.of_percent(1))
    assert all(leg.stop_loss == D("3649") for leg in plan.legs)


def test_entry_range_sizes_from_the_end_farther_from_the_stop_loss():
    # Market (3652) is inside 3650-3655: market order, sized from 3655 (6.00 from SL).
    gw = FakeGateway(bid="3652", ask="3652")
    plan = Trader(gw).plan(
        signal(entry_price=None, entry_range_start="3655", entry_range_end="3650"), Risk.of_percent(1)
    )
    assert plan.sizing_entry == D("3655")
    assert plan.legs[0].order_type is OrderType.MARKET
    assert plan.legs[0].price is None
    assert plan.total_volume == D("0.09")


def test_buy_range_below_the_market_waits_at_its_top_as_a_limit():
    plan = Trader(FakeGateway(bid="3660", ask="3660")).plan(
        signal(entry_price=None, entry_range_start="3650", entry_range_end="3655"), Risk.of_percent(1)
    )
    assert plan.legs[0].order_type is OrderType.LIMIT
    assert plan.legs[0].price == D("3655")


@pytest.mark.parametrize(
    ("direction", "entry", "stop_loss", "expected"),
    [
        ("BUY", "3655", "3649", OrderType.LIMIT),  # below the ask
        ("BUY", "3665", "3649", OrderType.STOP),  # above the ask
        ("SELL", "3665", "3670", OrderType.LIMIT),  # above the bid
        ("SELL", "3655", "3670", OrderType.STOP),  # below the bid
        ("BUY", "3660", "3649", OrderType.MARKET),  # at the ask
    ],
)
def test_missing_order_type_is_worked_out_from_the_current_price(direction, entry, stop_loss, expected):
    plan = Trader(FakeGateway(bid="3660", ask="3660")).plan(
        signal(direction=direction, entry_price=entry, stop_loss_1=stop_loss, take_profit_2=None, take_profit_3=None,
               take_profit_1="3700" if direction == "BUY" else "3600"),
        Risk.of_percent(1),
    )
    assert plan.legs[0].order_type is expected


def test_explicit_market_order_sizes_from_the_worse_of_signal_and_market_price():
    # Signal says 3655, market buy fills at 3660: 11.00 from SL is the larger distance.
    plan = Trader(FakeGateway()).plan(signal(order_type="market"), Risk.of_amount("66"))
    assert plan.legs[0].order_type is OrderType.MARKET
    assert plan.sizing_entry == D("3660")
    assert plan.total_volume == D("0.06")  # 66 / 1100 = 0.06 -> 0.02 per Leg


def test_stop_limit_order_carries_its_limit_price():
    plan = Trader(FakeGateway()).plan(
        signal(order_type="stop_limit", entry_price="3665"), Risk.of_percent(1), stop_limit_price="3664"
    )
    leg = plan.legs[0]
    assert leg.order_type is OrderType.STOP_LIMIT
    assert (leg.price, leg.stop_limit_price) == (D("3665"), D("3664"))


def test_stop_loss_on_the_wrong_side_is_refused():
    with pytest.raises(InvalidSignalError):
        Trader(FakeGateway()).plan(signal(stop_loss_1="3670"), Risk.of_percent(1))


def test_non_opening_messages_are_refused():
    with pytest.raises(NotAnOpenSignalError):
        Trader(FakeGateway()).plan(signal(event_type="trade_update"), Risk.of_percent(1))


def test_move_to_break_even_sets_stop_loss_to_each_open_price():
    gw = FakeGateway()
    gw.open_prices = {7: D("3655.20"), 8: D("3655.40")}
    outcomes = Trader(gw).move_to_break_even([7, 8])
    assert gw.modified == [(7, D("3655.20"), None), (8, D("3655.40"), None)]
    assert all(o.accepted for o in outcomes.values())


def test_update_levels_changes_only_what_is_given():
    gw = FakeGateway()
    Trader(gw).update_levels([7], take_profit="3700")
    assert gw.modified == [(7, None, D("3700"))]


def test_risk_needs_exactly_one_form():
    with pytest.raises(ValueError):
        Risk()
    with pytest.raises(ValueError):
        Risk(percent=D("1"), amount=D("10"))


def test_break_even_carries_on_past_a_ticket_the_broker_fails_on():
    gw = FakeGateway()
    gw.open_prices = {7: D("3655.20"), 8: D("3655.40")}  # 9 is unknown to the broker
    outcomes = Trader(gw).move_to_break_even([7, 9, 8])

    assert gw.modified == [(7, D("3655.20"), None), (8, D("3655.40"), None)]
    assert outcomes[7].accepted and outcomes[8].accepted
    assert not outcomes[9].accepted
    assert "9" in outcomes[9].message


def test_update_levels_carries_on_past_a_ticket_the_broker_fails_on():
    gw = FakeGateway()
    gw.failing_tickets = {8}
    outcomes = Trader(gw).update_levels([7, 8, 9], stop_loss="3650")

    assert [t for t, _, _ in gw.modified] == [7, 9]
    assert not outcomes[8].accepted
    assert "worker timed out" in outcomes[8].message


def test_open_trade_keeps_every_legs_outcome_when_one_leg_fails():
    gw = FakeGateway()
    gw.failing_order_numbers = {2}
    result = Trader(gw).open_trade(signal(), Risk.of_percent(1))

    assert [p.outcome.accepted for p in result.placed] == [True, False, True]
    assert "outcome unknown" in result.placed[1].outcome.message
    assert result.tickets == (1001, 1002)
