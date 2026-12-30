from datetime import date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.deps.auth import get_current_user
from app.routers.portfolio import router
from app.schemas.tracking import today
from app.services.market_time import SHANGHAI_TZ
from app.storage import kline_bundle_cache, stock_screener_store, tracking_store, watchlist_store


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)
    with TestClient(app) as test:
        yield test


def record(**changes):
    return {"symbol": "600001.SS", "price": "10", "shares": 100, "fee": "5.00",
            "traded_on": "2025-01-02", "reason": "测试", "side": "buy", "id": str(uuid4()), **changes}


def bars(symbol, gain=1):
    days = [date(2025, 1, 1) + timedelta(days=i) for i in range(46)]
    rows = [{"t": datetime(day.year,day.month,day.day,tzinfo=SHANGHAI_TZ).timestamp(),
             "o": 10 + gain*i/10, "c": 10 + gain*(i+1)/10, "v": 100}
            for i, day in enumerate(days) if day.weekday() < 5]
    kline_bundle_cache.save_bundle(symbol, "1y", "1d", {
        "symbol": symbol, "kline_source":"eastmoney", "candles": rows})


def test_journal_average_cost_fees_backdating_idempotency_and_isolation(client):
    api = "/api/portfolio/trades"
    first = record()
    for _ in range(2):
        assert client.post(api, json=first).status_code == 201
    assert client.post(api, json=dict(first, shares=50)).status_code == 409
    assert client.post(api, json=record(side="sell", price="11", shares=50)).status_code == 201
    assert client.post(api, json=record(side="sell", traded_on="2025-01-01")).status_code == 409
    assert client.delete(api + "/" + first["id"]).status_code == 409
    overview = client.get("/api/portfolio").json()
    assert len(overview["trades"]) == 2 and overview["realized"] == 42.5
    assert overview["positions"][0]["avg_cost"] == 10.05
    assert overview["value"] is None
    bars(first["symbol"])
    result = client.get("/api/portfolio").json()
    assert result["positions"][0]["weight_pct"] == 100
    assert result["value"] == 725 and result["pnl"] == 222.5
    assert result["risk"]["contributions"][first["symbol"]] == 100
    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=2)
    assert not client.get("/api/portfolio").json()["trades"]
    assert client.delete(api + "/" + first["id"]).status_code == 404


@pytest.mark.parametrize("bad", [{"shares": -1},{"shares": 2.5},{"symbol": "BAD"},{"reason": " "},
                                  {"price": "NaN"},{"fee": -1},{"traded_on":"2099-12-31"}])
def test_validate_trade(client,bad):
    assert client.post("/api/portfolio/trades", json=record(**bad)).status_code == 422


def test_watchlist_missing_stock_and_risk(client):
    watchlist_store.save_symbols(1, ["600001.SS", "600002.SS"])
    bars("600001.SS")
    url = "/api/portfolio?mode=watchlist"
    data = client.get(url).json()
    assert "reason" in data["risk"]
    assert [r["weight_pct"] for r in data["positions"]] == [50, 50]
    bars("600002.SS")
    data = client.get(url).json()
    assert data["risk"]["pairs"][0]["r"] == 1
    assert data["industries"] == [{"name":"行业未知","weight_pct":100}]
    assert not client.get("/api/portfolio").json()["positions"]


def test_daily_digest_deduplicates_and_uses_shanghai_boundary(client):
    stamp = datetime.combine(today(), datetime.min.time(), SHANGHAI_TZ).timestamp()
    rows = [{"id":str(i), "kind":"news", "title":title,"symbol":"600001.SS","created_at":when}
            for i,(when,title) in enumerate([(stamp,"本日"),(stamp+1,"本日"),(stamp-1,"昨日"),(stamp+1,"无关")])]
    tracking_store.put_changes(1, rows)
    tracking_store.put_changes(2, [dict(rows[0], title="其它账户")])
    tracking_store.update_change(1, "3", {"feedback":"irrelevant"})
    tracking_store.create_thesis(1, {"symbol":"600001.SS","reason":"复盘","review_at":today().isoformat()})
    assert [c["title"] for c in client.get("/api/portfolio/brief").json()["items"]] == ["复盘","本日"]
    assert [c["title"] for c in client.get("/api/portfolio/brief?offset=1").json()["items"]] == ["昨日"]


def test_real_screen_outcomes_exclude_unknown_and_isolate(client):
    definition = dict(name="动量", mode="all", pool="watchlist", scheduled=False,
                      conditions=[dict(field="change_5d", op=">", value=0)])
    screen = stock_screener_store.save(1, definition)
    for symbol, direction in [("600001.SS",1),("600002.SS",-1),("INDEX_HS300",1)]:
        bars(symbol,direction)
    stamp = datetime(2025,1,3,20,tzinfo=SHANGHAI_TZ).timestamp()
    rows = [dict(symbol=s, status=state, values={"change_5d": v}) for s,state,v in [
        ("600001.SS","selected",3), ("600002.SS","excluded",-2),("600003.SS","missing",None)]]
    for t in (stamp, stamp+1):
        stock_screener_store.record(1,screen,{"created_at":t, "scheduled_day":None, "rows":rows})
    path = "/api/portfolio/screens/" + screen["id"] + "/review"
    data = client.get(path,params={"horizon":5}).json()
    assert data["days"] == 1 and data["missing"] == 1
    assert len(data["items"]) == 4
    assert all(x["matched"] == x["excluded"] == 1 and x["spread_pct"] > 0 for x in data["items"])
    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=2)
    assert client.get(path).status_code == 404


def test_screen_brief_links_to_original_definition(client):
    now = datetime.now(SHANGHAI_TZ).timestamp()
    screen = stock_screener_store.save(1, dict(name="趋势", mode="all", pool="local", scheduled=False,
        conditions=[dict(field="above_ma20", op="=", value=1)]))
    for t, state in [(now, "excluded"), (now+1, "selected")]:
        stock_screener_store.record(1, screen, {"created_at": t, "scheduled_day": None,
            "rows": [{"symbol": "600001.SS", "status": state, "values": {"above_ma20": int(state == "selected")}}]})
    items = client.get("/api/portfolio/brief").json()["items"]
    assert len(items) == 1 and items[0]["screen"] == screen["id"]
    assert "新入选 1 只" in items[0]["summary"]
    client.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=2)
    assert client.get("/api/portfolio/brief").json()["items"] == []


@pytest.mark.parametrize("update,expected", [({"price_basis": "backward_adjusted"}, None),
    ({"price_basis": "raw"}, 1450), ({"synthetic": True}, None),
    ({"symbol": "600002.SS"}, None), ({"interval_effective": "5m"}, None)])
def test_safe_valuation_basis(client, update, expected):
    trade = record()
    assert client.post("/api/portfolio/trades", json=trade).status_code == 201
    bars(trade["symbol"])
    payload = kline_bundle_cache.load_bundle(trade["symbol"], "1y", "1d")["payload"]
    kline_bundle_cache.save_bundle(trade["symbol"], "1y", "1d", {**payload, **update})
    data = client.get("/api/portfolio").json()
    assert data["value"] == expected
    assert "reason" in data["risk"]
