# Infer a missing order type from the current price

Most parsed signals (145 of 148 in `parse_trading_message`'s `parsed_results.json`, 2026-12-12) carry `order_type: null`. When the type is missing, the module compares the entry with the price a market order would fill at (ask for BUY, bid for SELL): at the entry, or inside an entry range, is a market order; a better price is a limit order; a worse price is a stop order. A pending order on an entry range waits at the range end nearest the current price. An explicit `order_type` is always kept.

## Considered Options

- **Treat a missing type as market**: rejected because it would buy far above a signal's entry when price has already moved away.
- **Refuse signals without a type**: rejected because it would refuse almost every real signal.
