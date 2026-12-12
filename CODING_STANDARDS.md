# Coding Standards

Judgement calls for review. Mechanical rules live in `ruff`, `mypy --strict` and the tests (`.githooks/pre-commit`).

## Every request gets an answer

An HTTP handler turns every outcome into a JSON response: input errors as 400, anything unexpected as 500 with the exception's type and message. The browser code treats a failed `fetch` the same way and shows the message. A request that ends without a response is a bug, whatever caused it.

## Bulk actions report each item

An action over several tickets, signals or rows handles each item on its own and returns one outcome per item: accepted, rejected with a reason, or refused. One item's failure stays on that item's outcome; the items already done, and the items still to do, keep their own. This holds for `Trader` methods as much as for the test UI, because the real broker adapter can fail on any single ticket.

## JSON numbers are checked strictly

Values from a request body are validated for the type and range they stand for: an index or ticket is an `int` that is not a `bool`, a length or count is non-negative, a price is a finite positive `Decimal`. Validation happens once, at the edge, in the `web.py` helpers (`_is_int`, `_decimal`, `_tickets`), and the rest of the code trusts the result.

## Shared state is locked

State that lives across requests in the threaded test server (the simulated broker, its call log, the loaded signals) is read and changed only while holding `WebApp.lock`. A new route goes through `do_POST`, which takes the lock for it.
