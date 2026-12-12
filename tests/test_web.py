import json
import threading
import urllib.error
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


@pytest.fixture
def server(app):
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def call(server, path, body=None, raw=None):
    """POST to the running server; return (status, parsed JSON)."""
    data = raw if raw is not None else json.dumps(body or {}).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_server_serves_the_page_and_the_api(server):
    page = urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/").read().decode()
    assert "calculator_pip test UI" in page

    status, data = call(server, "/api/plan", settings(index=1, bid="3660", ask="3660"))
    assert status == 200
    assert data["plan"]["total_volume"] == "0.09"


def test_unexpected_errors_still_get_a_json_answer(server, tmp_path):
    status, data = call(server, "/api/signals", {"path": str(tmp_path)})  # a directory
    assert status >= 400
    assert data["error"]


def test_negative_content_length_is_refused_at_once(server):
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=3)
    connection.putrequest("POST", "/api/plan")
    connection.putheader("Content-Length", "-1")
    connection.endheaders()
    response = connection.getresponse()  # would time out if the server waited for the body
    assert response.status == 400
    connection.close()


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/plan", settings(index=True, bid="3660", ask="3660")),
        ("/api/break-even", {"tickets": [True]}),
    ],
)
def test_booleans_are_not_taken_as_numbers(server, path, body):
    status, data = call(server, path, body)
    assert status == 400
    assert data["error"]


def test_break_even_reports_every_ticket_even_when_one_is_unknown(app):
    placed = app.plan(settings(index=1, bid="3660", ask="3660"), place=True)
    tickets = [p["ticket"] for p in placed["positions"]]

    data = app.break_even({"tickets": [*tickets, 999]})

    assert "error" not in data
    assert {t: data["outcomes"][str(t)]["accepted"] for t in tickets} == {t: True for t in tickets}
    assert data["outcomes"]["999"]["accepted"] is False
    assert "999" in data["outcomes"]["999"]["message"]
    assert {p["stop_loss"] for p in data["positions"]} == {"3655"}


def test_plan_all_refuses_only_the_rows_with_a_bad_symbol_setting(app):
    bad_eurusd = dict(DEFAULT_SPECS["XAUUSD"], tick_size="0")
    data = app.plan_all(settings(specs={**DEFAULT_SPECS, "EURUSD": bad_eurusd}))

    statuses = {row["index"]: row["status"] for row in data["rows"]}
    assert statuses == {1: "sized", 2: "needs Stop Loss", 3: "refused"}
    assert "tick_size" in data["rows"][2]["reason"]


def test_plan_all_flags_a_market_signal_without_entry_as_needing_a_price(tmp_path):
    path = tmp_path / "parsed_results.json"
    market = dict(GOLD_BUY, order_type="market", entry_price=None)
    path.write_text(json.dumps([market]))
    web = WebApp(path)
    web.load_signals(None)

    data = web.plan_all(settings())

    assert data["rows"][0]["status"] == "needs a price"
    assert data["counts"] == {"needs a price": 1}
