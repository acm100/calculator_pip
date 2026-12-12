# Reach the broker through a gateway protocol, not api_mt5

calculator_pip is one module of a larger application, and that application owns the `api_mt5` client (one long-lived client per account, see `api_mt5`'s `docs/embedding.md`). So this module does not import `api_mt5`: it calls the `TradingGateway` protocol in `src/calculator_pip/gateway.py`, and the larger application implements it with an adapter over its `api_mt5` client. Balance, tick value and Volume limits arrive through the same protocol, which also keeps sizing testable with plain numbers and no MT5 terminal.
