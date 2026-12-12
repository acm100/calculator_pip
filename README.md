# calculator_pip

Turns one parsed trading signal (a record from `parse_trading_message`'s `parsed_results.json`) into the **Volume** to trade, sized from the account **Balance** and a **Risk**, and places it as one **Leg** per **Take Profit**. It also moves positions' Stop Loss / Take Profit and moves them to **Break Even**. Closing trades is out of scope.

Read `GLOSSARY.md` for the terms and `docs/adr/` for the decisions.

## Formula

```
Risk money    = Balance x Risk%            (or a fixed amount)
Loss per lot  = |sizing entry - Stop Loss| / tick_size x tick_value
Volume        = Risk money / Loss per lot
Leg Volume    = Volume / number of Take Profits, rounded down to the volume step
```

The sizing entry is whichever of the signal's entry, entry-range ends and the actual fill price lies farthest from the Stop Loss, so a trade never risks more than asked. Only `stop_loss_1` is used. Leverage plays no part: MT5 rejects an order whose margin is too large.

## Use

The larger application implements `calculator_pip.TradingGateway` (an adapter over its `api_mt5` client) and passes it in:

```python
from calculator_pip import Risk, StopLossRequiredError, Trader

trader = Trader(gateway)
try:
    result = trader.open_trade(parsed_result, Risk.of_percent(1))
except StopLossRequiredError as missing:
    sl = ask_user(missing.question)            # the signal had no Stop Loss
    result = trader.open_trade(parsed_result, Risk.of_percent(1), stop_loss=sl)

tickets = result.tickets                       # the caller keeps these per trade idea
trader.update_levels(tickets, stop_loss="3650")
trader.move_to_break_even(tickets)
```

`trader.plan(...)` returns the same sizing without sending anything.

Refusals raise `NotAnOpenSignalError`, `InvalidSignalError`, `StopLossRequiredError`, `VolumeTooSmallError` (a Leg would be under the minimum Volume) or `NettingAccountError` (several Take Profits on a netting account).

## Develop

```sh
uv run pytest
```
