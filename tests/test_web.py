import json
import threading
import urllib.request

import pytest

from calculator_pip import TradingGateway
from calculator_pip.simulated import SimulatedGateway
from calculator_pip.web import DEFAULT_SPECS, WebApp, make_server

GOLD_BUY = {
    "event_type": "open_signal",
    "instrument": "XAUUSD",
    "direction": "BUY",
    "order_type": None,
    "entry_price": "3655",
    "text": "$XAUUSD - BUY",
    "stop_loss_1": "3649",
    "take_profit_1": "3657",
    "take_profit_2": "3661",
    "take_profit_3": "3665",
}


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "parsed_results.json"
    records = [
        {"event_type": "information", "text": "hello"},
        GOLD_BUY,
        dict(GOLD_BUY, stop_loss_1=None),
        dict(GOLD_BUY, instrument="EURUSD"),
    ]
    path.write_text(json.dumps(records))
    web = WebApp(path)
    web.load_signals(None)
    return web


def settings(**overrides):
    body = {"balance": "5400", "netting": False, "specs": DEFAULT_SPECS, "risk_kind": "percent", "risk_value": "1"}
    body.update(overrides)
    return body


def test_simulated_gateway_matches_the_interface():
    assert isinstance(SimulatedGateway(), TradingGateway)


def test_load_lists_only_open_signals(app):
    data = app.load_signals(None)
    assert [s["index"] for s in data["signals"]] == [1, 2, 3]
    assert data["total"] == 4


def test_plan_sends_nothing_and_shows_the_read_calls(app):
    data = app.plan(settings(index=1, bid="3660", ask="3660"), place=False)
    assert data["plan"]["total_volume"] == "0.09"
    assert [c["call"] for c in data["calls"]] == [
        "get_balance", "get_symbol_spec", "get_quote", "is_netting_account"
    ]
    assert data["positions"] == []


def test_place_records_one_order_call_per_leg_then_break_even(app):
    data = app.plan(settings(index=1, bid="3660", ask="3660"), place=True)
    orders = [c for c in data["calls"] if c["call"] == "place_order"]
    assert [c["args"]["order"]["take_profit"] for c in orders] == ["3657", "3661", "3665"]
    assert [c["args"]["order"]["volume"] for c in orders] == ["0.03"] * 3
    tickets = [p["ticket"] for p in data["positions"]]

    data = app.break_even({"tickets": tickets})
    assert all(o["accepted"] for o in data["outcomes"].values())
    assert {p["stop_loss"] for p in data["positions"]} == {"3655"}  # buy limit filled at its price


def test_missing_stop_loss_returns_the_question(app):
    data = app.plan(settings(index=2, bid="3660", ask="3660"), place=False)
    assert data["needs_stop_loss"] is True
    data = app.plan(settings(index=2, bid="3660", ask="3660", stop_loss="3649"), place=False)
    assert data["plan"]["total_volume"] == "0.09"


def test_unknown_symbol_is_reported_not_crashed(app):
    data = app.plan(settings(index=3, bid="1.1", ask="1.1"), place=False)
    assert "EURUSD" in data["error"]


def test_plan_all_counts_sized_and_refused(app):
    data = app.plan_all(settings())
    assert data["counts"] == {"sized": 1, "needs Stop Loss": 1, "refused: KeyError": 1}


def test_server_serves_the_page_and_the_api(app):
    server = make_server(app, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/").read().decode()
        assert "calculator_pip test UI" in page

        request = urllib.request.Request(
            base + "/api/plan",
            data=json.dumps(settings(index=1, bid="3660", ask="3660")).encode(),
            headers={"Content-Type": "application/json"},
        )
        data = json.loads(urllib.request.urlopen(request).read())
        assert data["plan"]["total_volume"] == "0.09"
    finally:
        server.shutdown()
        server.server_close()
