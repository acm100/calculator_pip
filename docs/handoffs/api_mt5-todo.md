# Draft handoff: api_mt5 changes needed by calculator_pip

Collected during the calculator_pip `grill-with-docs` session (started 2026-12-12). Not final: it becomes a full handoff when the calculator_pip module is done. Every claim was true when written; check `../api_mt5` before acting on it.

## TODO in api_mt5

1. **Account balance.** `AccountInfo` (`src/api_mt5/models.py`) has no `balance`. calculator_pip sizes Risk from the Balance, so expose it (also worth adding `equity`, `margin_free`, `leverage` while there).
2. **Money value of a price move.** `SymbolInfo` has `point`, `tick_size`, `volume_min/max/step` but no `trade_tick_value` (or `trade_contract_size`). calculator_pip needs `loss per 1.00 lot = SL distance / tick_size * tick_value`, so expose `trade_tick_value` (and `trade_contract_size`).
3. **Netting to hedging.** calculator_pip refuses multi-Take-Profit trades on netting accounts. Find out whether `api_mt5` (or MT5 at all) can switch an account to hedging; if it can, calculator_pip should ask the user whether to switch. Expected answer: MT5's margin mode is fixed by the broker when the account is opened and cannot be changed through the terminal API, so the realistic option is opening a hedging account with the broker. Verify.

## TODO in the larger application

4. **Gateway adapter.** Implement `calculator_pip.TradingGateway` (`src/calculator_pip/gateway.py`) over the shared `MT5Client`:
   - `get_balance` / `get_symbol_spec`: need TODO 1 and 2 first.
   - `is_netting_account`: `AccountInfo.margin_mode != "hedging"`.
   - `get_quote`: `get_tick` (bid, ask).
   - `place_order`: dispatch on direction and order type to `buy_market` / `sell_market` / `buy_limit` / ... / `sell_stop_limit(symbol, volume, trigger_price=price, limit_price=stop_limit_price)`, SL/TP as absolute prices.
   - `modify_position`: map `None` to `api_mt5`'s `UNCHANGED`.
   - `get_position_open_price`: `get_positions()` filtered by ticket, `price_open`.
   - Map `instrument` names to the broker's Symbol (for example `XAUUSD` to `XAUUSD.a`, `BTC` to `BTCUSD`) before calling `Trader`.

## Not needed from api_mt5

- Margin checks: MT5 rejects a trade whose margin is too large, and calculator_pip passes that error on.
