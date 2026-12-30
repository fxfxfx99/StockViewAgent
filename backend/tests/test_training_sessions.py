"""Contract tests using the real history store, execution model and account-scoped routes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.deps.auth import get_current_user
from app.routers import training as api
from app.services.market_time import market_timestamp
from app.storage import training_history_store as history

BASE = "/api/training"
SESSIONS = BASE + "/sessions"
BLIND = {"mode": "blind", "interval": "1d", "days": 20}


def prices(interval, count, close=10.1):
    day = datetime(2024, 3, 4)
    rows = []
    while count:
        if day.weekday() < 5:
            for minute in ([0] if interval == "1d" else [*range(575, 691, 5), *range(785, 901, 5)]):
                rows.append(dict(t=market_timestamp(day + timedelta(minutes=minute)), o=10, h=11,
                                 l=9, c=close, v=1_000_000))
            count -= 1
        day += timedelta(days=1)
    return rows


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(api.router)
    user = SimpleNamespace(id=7, role="user")
    app.dependency_overrides[get_current_user] = lambda: user
    history.save_bars("000001.SZ", "1d", prices("1d", 80), name="平安银行")
    history.save_bars("000001.SZ", "5m", prices("5m", 4), name="平安银行")
    with TestClient(app) as browser:
        browser.account = user
        yield browser


def create(client, payload=None):
    response = client.post(SESSIONS, json=payload or BLIND)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    session = response.json()
    return f"{SESSIONS}/{session['id']}", session


def test_blind_session_and_frozen_prices(client):
    url, initial = create(client)
    assert len(initial["candles"]) == 60 and initial["step"] == 0
    assert initial["total_steps"] == 20
    assert set(initial["candles"][0]) == {"label", "day", "week", "month", "o", "h", "l", "c", "v"}
    assert not ({"symbol", "name", "source", "start_date", "end_date", "state"} & initial.keys())
    history.save_bars("000001.SZ", "1d", prices("1d", 80, close=9.5), name="替换")
    decision = {"version": 0, "target": 0.5, "note": "观察突破"}
    current = client.post(url + "/step", json=decision).json()
    assert len(current["candles"]) == 61
    assert current["candles"][:-1] == initial["candles"]
    assert current["candles"][-1]["c"] == 10.1
    assert current["events"][0]["note"] == "观察突破"
    assert current["events"][0]["trade"]["side"] == "buy"
    assert current["account"]["shares"] == 5000
    for text in [client.get(url).text, client.get(SESSIONS).text]:
        for secret in ["000001.SZ", "平安银行", "2024-03-04", "fixture", "last_trade_date", "pre_close"]:
            assert secret not in text
    assert client.post(url + "/step", json=decision).status_code == 409
    assert client.post(url + "/finish", json={"version": 0}).status_code == 409
    assert client.get(url).json() == current
    finished = client.post(url + "/finish", json={"version": 1}).json()
    assert finished["name"] == "平安银行" and finished["step"] == 1
    assert finished["events"][0]["label"] == finished["start_date"] == finished["end_date"]
    assert len(finished["candles"]) == 61
    assert client.post(url + "/step", json={"version": 2, "target": None}).status_code == 409
    second_url, retry = create(client, {"retry_id": initial["id"]})
    assert second_url != url and retry["candles"] == initial["candles"]
    assert retry["events"] == [] and retry["account"]["cash"] == 100000
    assert client.get(SESSIONS).json()["stats"][0]["count"] == 1


def test_custom_exact_open_and_automatic_finish(client):
    config = {**BLIND, "mode": "custom", "symbol": "000001", "initial_cash": 1000000}
    assert client.post(SESSIONS, json={**config, "start_date": "2024-03-10"}).status_code == 400
    url, session = create(client, {**config, "start_date": "2024-05-27"})
    assert session["symbol"] == "000001.SZ" and session["start_date"] == "2024-05-27"
    assert "end_date" not in session
    for step in range(20):
        session = client.post(url + "/step", json={"target": None, "version": step}).json()
        assert session["step"] == step + 1
        assert (session["status"] == "finished") == (step == 19)
    assert session["account"]["equity"] == 1000000
    assert session["events"][0]["label"] == "2024-05-27"
    assert session["events"][-1]["label"] == session["end_date"]


def test_only_public_indicator_fields_are_exposed(client):
    bars = prices("1d", 80)
    bars[59].update(amount=321_000, turnover_rate=0.51, is_st=True, pre_close=10)
    bars[60].update(amount=876_000, turnover_rate=1.25)
    history.save_bars("000001.SZ", "1d", bars)
    url, session = create(client)
    last = session["candles"][-1]
    assert (last["amount"], last["turnover_rate"]) == (321_000, 0.51)
    assert "is_st" not in last and "pre_close" not in last
    assert all(row.get("amount") != 876_000 for row in session["candles"])
    next_bar = client.post(url + "/step", json={"target": None, "version": 0}).json()["candles"][-1]
    assert next_bar["amount"] == 876_000


@pytest.mark.parametrize("t1", [True, False])
def test_5m_lunch_and_rollover(client, t1):
    url, initial = create(client, {**BLIND, "interval": "5m", "days": 2, "t_plus_one": t1})
    assert len(initial["candles"]) == 96 and initial["total_steps"] == 96
    for i in range(49):
        session = client.post(url + "/step", json={"target": 0.25 if not i else None, "version": i}).json()
        if not i:
            assert session["account"]["available"] == (0 if t1 else 2500)
    assert session["events"][23]["close_label"] == "第1日 11:30"
    assert session["events"][24]["label"] == "第1日 13:00"
    assert session["events"][48]["label"] == "第2日 09:30"
    assert session["account"]["available"] == 2500
    assert "symbol" not in session
    assert client.post(url + "/finish", json={"version": 49}).json()["end_date"] == "2024-03-07"


def test_sessions_and_actions_are_private(client):
    url, session = create(client)
    client.account.id = 8
    assert client.get(SESSIONS).json() == {"items": [], "stats": []}
    assert client.get(url).status_code == 404
    assert client.post(url + "/step", json={"version": 0, "target": 1}).status_code == 404
    assert client.post(url + "/finish", json={"version": 0}).status_code == 404
    assert client.post(SESSIONS, json={"retry_id": session["id"]}).status_code == 404
    assert client.post(BASE + "/enable").status_code == 403
    assert client.post(BASE + "/collect", json={"interval": "1d", "symbol": "000001"}).status_code == 403
    coverage = client.get(BASE + "/coverage").json()
    assert coverage["items"][0]["samples"]["20"] == 1
    assert "000001.SZ" not in str(coverage)


def test_reject_invalid_requests_and_racing_decisions(client):
    for invalid in [{"symbol": "000001"}, {"mode": "custom"}, {"days": 3}, {"t_plus_one": False},
                    {"initial_cash": 1}, {"interval": "1m"}, {"days": True}, {"step": 1}]:
        assert client.post(SESSIONS, json={**BLIND, **invalid}).status_code in (400, 422)
    url, _ = create(client)
    for invalid in [{"version": 0, "target": True}, {"version": 0, "target": 0.6},
                    {"version": 0, "target": 1, "price": 1}, {"version": 0, "target": 0, "note": "x" * 501}]:
        assert client.post(url + "/step", json=invalid).status_code in (400, 422)

    def advance(_):
        return client.post(url + "/step", json={"version": 0, "target": 1}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(advance, range(2))) == [200, 409]
    assert client.get(url).json()["step"] == 1


def test_trade_review_is_private_frozen_and_uses_the_real_end(client, monkeypatch):
    from app.services import training_execution
    url, original = create(client)
    assert client.get(url + "/review").status_code == 400
    client.post(url + "/step", json={"target": 0.5, "version": 0})
    client.post(url + "/step", json={"target": None, "version": 1})
    finished = client.post(url + "/finish", json={"version": 2}).json()
    history.save_bars("000001.SZ", "1d", prices("1d", 80, close=9.5))
    calls = []
    simulate = training_execution.advance

    def counted(**kwargs):
        calls.append(kwargs["bar"]["t"])
        return simulate(**kwargs)

    monkeypatch.setattr(training_execution, "advance", counted)
    response = client.get(url + "/review")
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    result = response.json()
    assert result["actual_equity"] == finished["account"]["equity"]
    assert result["items"] == [{"step": 1, "hold_equity": original["initial_cash"],
                                "difference": round(result["actual_equity"] - original["initial_cash"], 4)}]
    assert result["items"][0]["difference"] > 0
    assert max(calls) == prices("1d", 62)[-1]["t"]
    assert client.get(url).json() == finished
    client.account.id = 8
    assert client.get(url + "/review").status_code == 404


@pytest.mark.parametrize("t1", [False, True])
def test_hold_comparison_reuses_later_targets_and_trade_constraints(client, t1):
    url, original = create(client, {**BLIND, "interval": "5m", "days": 1, "t_plus_one": t1})
    for version, target in enumerate([1, 0, 0.5, None]):
        client.post(url + "/step", json={"version": version, "target": target})
    finished = client.post(url + "/finish", json={"version": 4}).json()
    result = client.get(url + "/review").json()
    assert len(result["items"]) == finished["account"]["trade_count"]
    assert result["items"] == sorted(result["items"], key=lambda x: x["difference"])
    assert (2 in [item["step"] for item in result["items"]]) is (not t1)
    second, _ = create(client, {"retry_id": original["id"]})
    for version, target in enumerate([None, 0, 0.5, None]):
        client.post(second + "/step", json={"version": version, "target": target})
    retried = client.post(second + "/finish", json={"version": 4}).json()
    assert next(row for row in result["items"] if row["step"] == 1)["hold_equity"] == retried["account"]["equity"]
    stats = client.get(SESSIONS).json()["stats"]
    assert {(s["is_retry"], s["early_finish"], s["count"]) for s in stats} == {(True, True, 1), (False, True, 1)}


def test_review_without_fills_and_changed_engine(client, monkeypatch):
    from app.services import training_execution
    url, _ = create(client)
    client.post(url + "/step", json={"target": None, "version": 0})
    client.post(url + "/finish", json={"version": 1})
    assert client.get(url + "/review").json()["items"] == []
    monkeypatch.setattr(training_execution, "advance", lambda **kw: {"trade": None, "account": {"equity": 0}})
    assert client.get(url + "/review").status_code == 400
