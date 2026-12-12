# Position Sizing

This context turns a trade idea (Symbol, Stop Loss, Take Profits and Risk) into the Volume to trade, and places it through MT5 as one or more Legs. Terms shared with MT5 execution follow `api_mt5`'s glossary.

## Language

**Balance**:
The account's cash as MT5 reports it, not counting open profit or loss; the base that **Risk** is a share of.
_Avoid_: Capital, sum of money, equity

**Risk**:
The money a trade idea may lose if every **Leg** hits its **Stop Loss**: a percentage of the **Balance**, or a fixed amount.
_Avoid_: Risk percentage (when meaning the money amount)

**Break Even**:
A **Stop Loss** moved to the **Leg**'s open price, so the **Leg** can no longer lose money.
_Avoid_: BE, breakeven level

**Symbol**:
The broker's exact name for a tradable instrument in MT5, such as `XAUUSD`.
_Avoid_: Ticker, instrument code

**Volume**:
The size of a trade in lots, as MT5 measures it; the result the calculator produces.
_Avoid_: Lot size, position size, quantity

**Stop Loss**:
A price level at which a losing **Leg** is closed; its distance from entry, together with **Risk**, determines the **Volume**.
_Avoid_: SL distance (when meaning the level itself), stop order

**Take Profit**:
A price level at which a winning **Leg** is closed. A trade idea may carry several, each owning one **Leg**.
_Avoid_: Target, TP ladder

**Sizing Entry**:
The entry price the **Volume** is computed from: of the signal's entry, its entry-range ends and the actual fill price, the one farthest from the **Stop Loss**.
_Avoid_: Entry (when meaning the sizing price), average entry

**Leg**:
One of the positions opened for a single trade idea, holding an equal share of the total **Volume** and exactly one **Take Profit**.
_Avoid_: Split, sub-position, partial
