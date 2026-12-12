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

## Test UI

```sh
uv run python -m calculator_pip.web
```

Opens `http://127.0.0.1:8000` (`--port` to change it, `--no-browser` to skip opening, `--signals-path` for another file; the default is `../parse_trading_message/parsed_results.json`, relative to the folder you start it from, so start it from the repo root or pass the path). It runs against a simulated broker: nothing reaches MT5, nothing is saved, and every call the module makes to the broker is shown as JSON.

1. Set the Balance, Risk, netting and per-Symbol settings (tick size, tick value per 1.00 lot, Volume limits).
2. Pick a signal, adjust the bid/ask (prefilled with the signal's entry), then **Plan** (sends nothing) or **Place**.
3. Placed orders fill at once (market at the ask/bid, pending at their price) and appear under Positions (netting accounts are not simulated: each order opens its own position); tick some to update Stop Loss / Take Profit or move them to Break Even.
4. **Plan all** sizes every `open_signal` in the file, each priced at its own entry.

## Develop

```sh
uv run pytest
uv run ruff check
uv run mypy
```

`.githooks/pre-commit` runs all three before each commit. Enable it once per clone with `git config core.hooksPath .githooks`.
