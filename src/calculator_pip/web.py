"""Browser test UI: load parsed signals, plan and place them against a simulated broker.

Run with ``uv run python -m calculator_pip.web`` and open http://127.0.0.1:8000.
Every call the module makes to the broker is shown as JSON. Nothing is saved.
"""

from __future__ import annotations

import argparse
import collections
import json
import threading
import webbrowser
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, TypeGuard

from .errors import CalculatorError, StopLossRequiredError
from .models import Quote, Risk, SymbolSpec, TradePlan
from .simulated import SimulatedGateway, to_json
from .trader import Trader

DEFAULT_SIGNALS_PATH = Path("../parse_trading_message/parsed_results.json")
_MAX_REQUEST_BYTES = 1_000_000

_BTC_SPEC = {"tick_size": "0.01", "tick_value": "0.01", "volume_min": "0.01", "volume_max": "100", "volume_step": "0.01"}
DEFAULT_SPECS: dict[str, dict[str, str]] = {
    # 100 oz per lot: a 0.01 move is worth $1 per 1.00 lot.
    "XAUUSD": {"tick_size": "0.01", "tick_value": "1", "volume_min": "0.01", "volume_max": "100", "volume_step": "0.01"},
    # 1 BTC per lot: a 0.01 move is worth $0.01 per 1.00 lot.
    "BTCUSD": _BTC_SPEC,
    "BTC": _BTC_SPEC,
}


class BadRequest(Exception):
    pass


class WebApp:
    """Holds the simulated broker and the loaded signals between requests."""

    def __init__(self, signals_path: Path = DEFAULT_SIGNALS_PATH) -> None:
        self.signals_path = signals_path
        self.records: list[dict[str, Any]] = []
        self.gateway = SimulatedGateway()
        self.lock = threading.Lock()
        """Held for each request: the simulated broker and its call log are shared state."""

    # Signals

    def load_signals(self, path: str | None) -> dict[str, Any]:
        if path:
            self.signals_path = Path(path).expanduser()
        try:
            data = json.loads(self.signals_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise BadRequest(f"file not found: {self.signals_path}") from None
        except json.JSONDecodeError as exc:
            raise BadRequest(f"not valid JSON: {exc}") from None
        if not isinstance(data, list):
            raise BadRequest("expected a JSON array of parsed results")
        self.records = [r if isinstance(r, dict) else {} for r in data]
        signals = [
            {"index": i, "label": _label(i, r), "record": r}
            for i, r in enumerate(self.records)
            if r.get("event_type") == "open_signal"
        ]
        return {"path": str(self.signals_path), "total": len(self.records), "signals": signals}

    def _record(self, index: Any) -> dict[str, Any]:
        if not _is_int(index) or not 0 <= index < len(self.records):
            raise BadRequest("pick a signal first (load the file, then select one)")
        return self.records[index]

    # Actions

    def plan(self, body: dict[str, Any], *, place: bool) -> dict[str, Any]:
        record = self._record(body.get("index"))
        self._apply_settings(body)
        symbol = record.get("instrument")
        if symbol:
            self.gateway.quotes[str(symbol)] = Quote(
                bid=_decimal(body.get("bid"), "bid"), ask=_decimal(body.get("ask"), "ask")
            )
        trader = Trader(self.gateway)
        kwargs = {
            "stop_loss": _optional_decimal(body.get("stop_loss"), "stop_loss"),
            "stop_limit_price": _optional_decimal(body.get("stop_limit_price"), "stop_limit_price"),
        }
        risk = _risk(body)
        try:
            if place:
                result = trader.open_trade(record, risk, **kwargs)
                return {"plan": _plan_json(result.plan), "placed": to_json(result.placed), **self._after()}
            return {"plan": _plan_json(trader.plan(record, risk, **kwargs)), **self._after()}
        except StopLossRequiredError as missing:
            return {"needs_stop_loss": True, "question": missing.question, **self._after()}
        except (CalculatorError, KeyError) as exc:
            return {"error": _message(exc), **self._after()}

    def update_levels(self, body: dict[str, Any]) -> dict[str, Any]:
        tickets = _tickets(body)
        stop_loss = _optional_decimal(body.get("stop_loss"), "stop_loss")
        take_profit = _optional_decimal(body.get("take_profit"), "take_profit")
        if stop_loss is None and take_profit is None:
            raise BadRequest("enter a Stop Loss, a Take Profit, or both")
        outcomes = Trader(self.gateway).update_levels(tickets, stop_loss=stop_loss, take_profit=take_profit)
        return {"outcomes": to_json(outcomes), **self._after()}

    def break_even(self, body: dict[str, Any]) -> dict[str, Any]:
        outcomes = Trader(self.gateway).move_to_break_even(_tickets(body))
        return {"outcomes": to_json(outcomes), **self._after()}

    def plan_all(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self.records:
            raise BadRequest("load the signals file first")
        risk = _risk(body)
        settings = _settings(body)
        rows: list[dict[str, Any]] = []
        counts: collections.Counter[str] = collections.Counter()
        for index, record in enumerate(self.records):
            if record.get("event_type") != "open_signal":
                continue
            row: dict[str, Any] = {"index": index, "label": _label(index, record)}
            entry = record.get("entry_price") or record.get("entry_range_start")
            gateway = SimulatedGateway(**settings)
            symbol = record.get("instrument")
            if not entry:  # e.g. a market signal: there is no price to simulate the quote from
                row.update(status="needs a price", reason="no entry to price the signal at; plan it on its own")
                counts["needs a price"] += 1
                rows.append(row)
                continue
            try:
                if symbol:
                    price = _decimal(entry, "entry")
                    gateway.quotes[str(symbol)] = Quote(bid=price, ask=price)
                plan = Trader(gateway).plan(record, risk)
                legs = plan.legs
                row.update(
                    status="sized",
                    order_type=legs[0].order_type.value,
                    legs=len(legs),
                    leg_volume=str(legs[0].volume),
                    total_volume=str(plan.total_volume),
                    planned_loss=_money(plan.planned_loss),
                )
                counts["sized"] += 1
            except StopLossRequiredError:
                row.update(status="needs Stop Loss")
                counts["needs Stop Loss"] += 1
            except (CalculatorError, KeyError, ValueError, BadRequest) as exc:
                row.update(status="refused", reason=_message(exc))
                counts[f"refused: {type(exc).__name__}"] += 1
            rows.append(row)
        return {"counts": dict(counts), "rows": rows, "quote_note": "each signal is priced at its own entry"}

    def reset(self) -> dict[str, Any]:
        self.gateway = SimulatedGateway()
        return self._after()

    def state(self) -> dict[str, Any]:
        return {
            "signals_path": str(self.signals_path),
            "default_specs": DEFAULT_SPECS,
            "positions": to_json(list(self.gateway.positions.values())),
        }

    # Helpers

    def _apply_settings(self, body: dict[str, Any]) -> None:
        settings = _settings(body)
        self.gateway.balance = settings["balance"]
        self.gateway.netting = settings["netting"]
        self.gateway.specs = dict(settings["specs"])

    def _after(self) -> dict[str, Any]:
        return {
            "calls": self.gateway.take_calls(),
            "positions": to_json(list(self.gateway.positions.values())),
        }


def _settings(body: dict[str, Any]) -> dict[str, Any]:
    raw_specs = body.get("specs")
    if not isinstance(raw_specs, dict):
        raise BadRequest("symbol settings must be a JSON object keyed by Symbol")
    specs = {}
    for symbol, spec in raw_specs.items():
        if not isinstance(spec, dict):
            raise BadRequest(f"settings for {symbol} must be an object")
        try:
            specs[str(symbol)] = SymbolSpec(
                **{name: _decimal(spec.get(name), f"{symbol}.{name}") for name in DEFAULT_SPECS["XAUUSD"]}
            )
        except ValueError as exc:
            raise BadRequest(str(exc)) from None
    return {"balance": _decimal(body.get("balance"), "balance"), "netting": bool(body.get("netting")), "specs": specs}


def _risk(body: dict[str, Any]) -> Risk:
    value = _decimal(body.get("risk_value"), "risk")
    try:
        return Risk(amount=value) if body.get("risk_kind") == "amount" else Risk(percent=value)
    except ValueError as exc:
        raise BadRequest(str(exc)) from None


def _tickets(body: dict[str, Any]) -> list[int]:
    tickets = body.get("tickets")
    if not isinstance(tickets, list) or not tickets or not all(_is_int(t) for t in tickets):
        raise BadRequest("tick at least one position")
    return tickets


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _decimal(value: Any, name: str) -> Decimal:
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError):
        raise BadRequest(f"{name} is not a number: {value!r}") from None
    if not number.is_finite():
        raise BadRequest(f"{name} is not a number: {value!r}")
    return number


def _optional_decimal(value: Any, name: str) -> Decimal | None:
    return None if value is None or str(value).strip() == "" else _decimal(value, name)


def _plan_json(plan: TradePlan) -> dict[str, Any]:
    data: dict[str, Any] = to_json(plan)
    data["planned_loss"] = _money(plan.planned_loss)
    data["risk_money"] = _money(plan.risk_money)
    data["loss_per_lot"] = _money(plan.loss_per_lot)
    return data


def _money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def _message(exc: Exception) -> str:
    return str(exc.args[0]) if isinstance(exc, KeyError) and exc.args else str(exc)


def _label(index: int, record: dict[str, Any]) -> str:
    entry = record.get("entry_price") or (
        f"{record.get('entry_range_start')}-{record.get('entry_range_end')}"
        if record.get("entry_range_start")
        else "?"
    )
    tps = "/".join(str(record[f"take_profit_{n}"]) for n in range(1, 7) if record.get(f"take_profit_{n}"))
    return (
        f"#{index} {record.get('instrument')} {record.get('direction')} {record.get('order_type') or ''} "
        f"@ {entry} | SL {record.get('stop_loss_1') or '—'} | TP {tps or '—'}"
    )


class _Handler(BaseHTTPRequestHandler):
    app: WebApp

    def do_GET(self) -> None:
        if self.path == "/":
            self._send(200, _PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/api/state":
            self._json(200, self.app.state())
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        routes: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "/api/signals": lambda b: self.app.load_signals(b.get("path")),
            "/api/plan": lambda b: self.app.plan(b, place=False),
            "/api/place": lambda b: self.app.plan(b, place=True),
            "/api/update": self.app.update_levels,
            "/api/break-even": self.app.break_even,
            "/api/plan-all": self.app.plan_all,
            "/api/reset": lambda b: self.app.reset(),
        }
        route = routes.get(self.path)
        if route is None:
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0:
                raise BadRequest("invalid Content-Length")
            if length > _MAX_REQUEST_BYTES:
                raise BadRequest("request too large")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise BadRequest("expected a JSON object")
            with self.app.lock:
                payload = route(body)
            self._json(200, payload)
        except (BadRequest, json.JSONDecodeError, ValueError) as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - a test UI must always answer, never drop the connection
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def _json(self, status: int, payload: Any) -> None:
        self._send(status, json.dumps(payload, indent=2).encode("utf-8"), "application/json")

    def _send(self, status: int, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def make_server(app: WebApp, host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    handler = type("Handler", (_Handler,), {"app": app})
    return ThreadingHTTPServer((host, port), handler)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="calculator_pip test UI (simulated broker)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--signals-path", type=Path, default=DEFAULT_SIGNALS_PATH)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    server = make_server(WebApp(args.signals_path), port=args.port)
    url = f"http://127.0.0.1:{args.port}"
    print(f"calculator_pip test UI at {url} (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>calculator_pip test UI</title>
<style>
  :root { color-scheme: light dark; font: 15px/1.5 system-ui, sans-serif; }
  body { max-width: 1200px; margin: 1.5rem auto; padding: 0 1rem; }
  h1 { margin-bottom: 0; } h2 { margin: 1.6rem 0 .5rem; font-size: 1.15rem; }
  .note { color: #888; margin-top: .2rem; }
  .row { display: flex; flex-wrap: wrap; gap: .8rem 1.2rem; align-items: end; }
  label { display: flex; flex-direction: column; font-weight: 600; font-size: .9rem; }
  label.inline { flex-direction: row; gap: .4rem; align-items: center; }
  input, select, textarea { font: inherit; padding: .35rem .5rem; }
  input[type=text] { width: 9rem; } input.wide { width: 32rem; }
  textarea { width: 100%; min-height: 9rem; font-family: ui-monospace, monospace; font-size: .85rem; }
  select#signals { width: 100%; font-family: ui-monospace, monospace; font-size: .85rem; }
  button { font: inherit; padding: .45rem .9rem; cursor: pointer; }
  pre { margin: 0; padding: .7rem; border: 1px solid #8886; border-radius: 6px; overflow: auto;
        max-height: 26rem; white-space: pre-wrap; font-size: .82rem; }
  table { border-collapse: collapse; width: 100%; font-size: .88rem; }
  th, td { border-bottom: 1px solid #8884; padding: .3rem .5rem; text-align: left; vertical-align: top; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 1rem; }
  .error { color: #d33; font-weight: 600; } .ask { color: #d90; font-weight: 600; }
  .ok { color: #2a2; font-weight: 600; }
  section { border-top: 1px solid #8884; }
</style>
</head>
<body>
<h1>calculator_pip test UI</h1>
<p class="note">Simulated broker: nothing reaches MT5. Orders fill at once (market at ask/bid, pending at their price). Every broker call is shown as JSON.
Netting is not simulated: the netting switch only affects sizing, and each order still opens its own position.</p>

<section>
<h2>1. Account and Risk</h2>
<div class="row">
  <label>Balance <input type="text" id="balance" value="10000"></label>
  <label>Risk <select id="risk_kind"><option value="percent">% of Balance</option><option value="amount">fixed amount</option></select></label>
  <label>Value <input type="text" id="risk_value" value="1"></label>
  <label class="inline"><input type="checkbox" id="netting"> netting account</label>
</div>
<label style="margin-top:.8rem">Symbol settings (JSON, per Symbol)
  <textarea id="specs"></textarea></label>
</section>

<section>
<h2>2. Signal</h2>
<div class="row">
  <label>parsed_results.json <input type="text" class="wide" id="path"></label>
  <button id="load">Load</button>
  <span id="loadStatus"></span>
</div>
<select id="signals" size="10" style="margin-top:.6rem"></select>
<div class="grid" style="margin-top:.6rem">
  <div>
    <div class="row">
      <label>Bid <input type="text" id="bid"></label>
      <label>Ask <input type="text" id="ask"></label>
      <label>Stop-limit price <input type="text" id="stop_limit_price" placeholder="stop_limit only"></label>
      <label>Stop Loss (manual) <input type="text" id="stop_loss" placeholder="if signal has none"></label>
    </div>
    <div class="row" style="margin-top:.6rem">
      <button id="plan">Plan</button>
      <button id="place">Place</button>
    </div>
    <p id="planStatus"></p>
  </div>
  <pre id="signalText">Select a signal.</pre>
</div>
</section>

<section>
<h2>3. Plan</h2>
<div id="planView" class="note">No plan yet.</div>
</section>

<section>
<h2>4. Positions</h2>
<div id="positions" class="note">No positions.</div>
<div class="row" style="margin-top:.6rem">
  <label>New Stop Loss <input type="text" id="new_sl"></label>
  <label>New Take Profit <input type="text" id="new_tp"></label>
  <button id="update">Update ticked</button>
  <button id="be">Move ticked to Break Even</button>
  <button id="reset">Reset broker</button>
</div>
<p id="posStatus"></p>
</section>

<section>
<h2>5. Broker calls (last action)</h2>
<pre id="calls">[]</pre>
</section>

<section>
<h2>6. Plan all signals in the file</h2>
<p class="note">Each signal is priced at its own entry, with the account and symbol settings above.</p>
<button id="planAll">Plan all</button>
<div id="batch" style="margin-top:.6rem"></div>
</section>

<script>
const $ = (id) => document.getElementById(id);
let signals = [];

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

async function post(url, body) {
  let data;
  try {
    const res = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})});
    data = await res.json();
  } catch (e) {
    return {error: "No answer from the server: " + e.message};
  }
  if (data.calls) $("calls").textContent = JSON.stringify(data.calls, null, 2);
  if (data.positions) showPositions(data.positions);
  return data;
}

function settings() {
  let specs;
  try { specs = JSON.parse($("specs").value); } catch (e) { throw new Error("Symbol settings are not valid JSON: " + e.message); }
  return {balance: $("balance").value, netting: $("netting").checked, specs,
          risk_kind: $("risk_kind").value, risk_value: $("risk_value").value};
}

function status(el, text, cls) { el.className = cls || ""; el.textContent = text; }

async function load() {
  const data = await post("/api/signals", {path: $("path").value});
  if (data.error) return status($("loadStatus"), data.error, "error");
  signals = data.signals;
  $("path").value = data.path;
  $("signals").innerHTML = signals.map((s, i) => `<option value="${i}">${esc(s.label)}</option>`).join("");
  status($("loadStatus"), `${signals.length} open signals of ${data.total} records`, "ok");
}

function selectSignal() {
  const s = signals[$("signals").value];
  if (!s) return;
  const r = s.record;
  $("signalText").textContent = (r.text || "") + "\n\n" + JSON.stringify(r, null, 2);
  const price = r.entry_price || r.entry_range_start || "";
  $("bid").value = price; $("ask").value = price;
  $("stop_loss").value = ""; $("stop_limit_price").value = "";
  status($("planStatus"), "");
}

async function plan(place) {
  const s = signals[$("signals").value];
  let body;
  try { body = settings(); } catch (e) { return status($("planStatus"), e.message, "error"); }
  Object.assign(body, {index: s ? s.index : null, bid: $("bid").value, ask: $("ask").value,
                       stop_loss: $("stop_loss").value, stop_limit_price: $("stop_limit_price").value});
  const data = await post(place ? "/api/place" : "/api/plan", body);
  if (data.error) return status($("planStatus"), data.error, "error");
  if (data.needs_stop_loss) { $("stop_loss").focus(); return status($("planStatus"), data.question, "ask"); }
  showPlan(data.plan);
  status($("planStatus"), place ? `Placed ${data.placed.length} Leg(s).` : "Planned (nothing sent).", "ok");
}

function showPlan(p) {
  const legs = p.legs.map((l, i) => `<tr><td>${i + 1}</td><td>${esc(l.direction)}</td><td>${esc(l.order_type)}</td>
    <td>${esc(l.price ?? "market")}</td><td>${esc(l.stop_limit_price ?? "")}</td><td>${esc(l.volume)}</td>
    <td>${esc(l.stop_loss)}</td><td>${esc(l.take_profit ?? "—")}</td></tr>`).join("");
  $("planView").className = "";
  $("planView").innerHTML = `<table>
    <tr><th>Balance</th><th>Risk money</th><th>Sizing Entry</th><th>Loss per 1.00 lot</th><th>Total Volume</th><th>Loss if all SL hit</th></tr>
    <tr><td>${esc(p.balance)}</td><td>${esc(p.risk_money)}</td><td>${esc(p.sizing_entry)}</td><td>${esc(p.loss_per_lot)}</td>
        <td>${esc(p.total_volume)}</td><td>${esc(p.planned_loss)}</td></tr></table>
    <table style="margin-top:.6rem"><tr><th>Leg</th><th>Side</th><th>Type</th><th>Price</th><th>Stop-limit</th><th>Volume</th><th>Stop Loss</th><th>Take Profit</th></tr>${legs}</table>`;
}

function showPositions(list) {
  if (!list.length) { $("positions").className = "note"; $("positions").textContent = "No positions."; return; }
  $("positions").className = "";
  $("positions").innerHTML = `<table><tr><th><input type="checkbox" id="all"></th><th>Ticket</th><th>Symbol</th><th>Side</th>
    <th>Type</th><th>Volume</th><th>Open price</th><th>Stop Loss</th><th>Take Profit</th></tr>` +
    list.map((p) => `<tr><td><input type="checkbox" class="tick" value="${esc(p.ticket)}"></td><td>${esc(p.ticket)}</td>
      <td>${esc(p.symbol)}</td><td>${esc(p.direction)}</td><td>${esc(p.order_type)}</td><td>${esc(p.volume)}</td>
      <td>${esc(p.price_open)}</td><td>${esc(p.stop_loss)}</td><td>${esc(p.take_profit ?? "—")}</td></tr>`).join("") + "</table>";
  $("all").onchange = (e) => document.querySelectorAll(".tick").forEach((c) => c.checked = e.target.checked);
}

function ticked() { return [...document.querySelectorAll(".tick:checked")].map((c) => Number(c.value)); }

async function posAction(url, extra) {
  const data = await post(url, Object.assign({tickets: ticked()}, extra || {}));
  if (data.error) return status($("posStatus"), data.error, "error");
  const bad = Object.entries(data.outcomes).filter(([, o]) => !o.accepted);
  status($("posStatus"), bad.length ? `Rejected: ${bad.map(([t, o]) => t + " " + o.message).join(", ")}` : "Done.", bad.length ? "error" : "ok");
}

async function planAll() {
  let body;
  try { body = settings(); } catch (e) { return $("batch").innerHTML = `<p class="error">${esc(e.message)}</p>`; }
  const data = await post("/api/plan-all", body);
  if (data.error) return $("batch").innerHTML = `<p class="error">${esc(data.error)}</p>`;
  const counts = Object.entries(data.counts).map(([k, v]) => `${esc(k)}: <b>${v}</b>`).join(" · ");
  $("batch").innerHTML = `<p>${counts}</p><table><tr><th>Signal</th><th>Status</th><th>Type</th><th>Legs</th>
    <th>Leg Volume</th><th>Total</th><th>Loss if all SL hit</th><th>Reason</th></tr>` +
    data.rows.map((r) => `<tr><td>${esc(r.label)}</td><td class="${r.status === "sized" ? "ok" : r.status === "refused" ? "error" : "ask"}">${esc(r.status)}</td>
      <td>${esc(r.order_type)}</td><td>${esc(r.legs)}</td><td>${esc(r.leg_volume)}</td><td>${esc(r.total_volume)}</td>
      <td>${esc(r.planned_loss)}</td><td>${esc(r.reason)}</td></tr>`).join("") + "</table>";
}

$("load").onclick = load;
$("signals").onchange = selectSignal;
$("plan").onclick = () => plan(false);
$("place").onclick = () => plan(true);
$("update").onclick = () => posAction("/api/update", {stop_loss: $("new_sl").value, take_profit: $("new_tp").value});
$("be").onclick = () => posAction("/api/break-even");
$("reset").onclick = () => post("/api/reset").then(() => status($("posStatus"), "Broker reset.", "ok"));
$("planAll").onclick = planAll;

fetch("/api/state").then((r) => r.json()).then((s) => {
  $("path").value = s.signals_path;
  $("specs").value = JSON.stringify(s.default_specs, null, 2);
  showPositions(s.positions);
  load();
});
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
