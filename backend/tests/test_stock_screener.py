from datetime import datetime, timedelta
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pandas as pd
import pytest

from app.deps.auth import get_current_user
from app.routers import stock_picker_agents
from app.security.user_context import current_user_id
from app.services import stock_screener as screener, stock_picker_evidence as ev, transaction_agent_service as views
from app.services.market_time import SHANGHAI_TZ
from app.storage import stock_screener_store as store


SYMBOL = "600519.SS"
CODE = "600519.SH"
NOW = datetime(2026, 12, 29, 22, 0, tzinfo=SHANGHAI_TZ)
STAMP = NOW.timestamp()
BASE = "/api/stock-picker-agents"


def definition(**overrides):
    return screener.Definition.model_validate({
        "name": "红利质量", "conditions": [
            {"field": "profitable_3y", "op": "=", "value": 1},
            {"field": "cashflow", "op": ">", "value": 0},
            {"field": "dv_ttm", "op": ">", "value": 3},
            {"field": "cross_ma20", "op": "=", "value": 1},
        ], **overrides,
    }).model_dump()


def write_bars(tmp_path, rising=True):
    folder = tmp_path / "kline_bundle_cache"
    folder.mkdir(exist_ok=True)
    close = 11 if rising else 9
    dates = [NOW - timedelta(days=n) for n in range(45, -1, -1) if (NOW - timedelta(days=n)).weekday() < 5]
    bars = [{"t": d.timestamp(), "c": c} for d, c in zip(dates[-27:], [10] * 25 + [close, 1000])]
    path = folder / (SYMBOL + "_1y_1d.json")
    path.write_text(json.dumps({"saved_at": (NOW - timedelta(days=1)).isoformat(),
                                "payload": {"metrics": {"name": "甲"}, "candles": bars}}))
    return path


def evidence():
    return {
        "daily_basic": {"status": "ok", "date": "2026-12-28", "rows": [
            {"pe_ttm": 20, "pb": 3, "dv_ttm": 3.5, "total_mv": 5}]},
        "income": {"status": "ok", "date": "2025-12-31",
                   "rows": [{"end_date": f"{year}-12-31", "n_income_attr_p": 1000000} for year in (2023, 2024, 2025)]},
        "cashflow": {"status": "ok", "date": "2026-09-30", "rows": [{"n_cashflow_act": 500000}]},
        "dividend": {"status": "ok", "date": "2025-12-31", "rows": [
            {"end_date": "2025-12-31", "ex_date": "2026-05-01", "cash_div_tax": 0.5, "base_share": 100}]},
    }


def test_screen_uses_observed_data_and_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(screener.watchlist_store, "load_symbols", lambda uid: [SYMBOL, "AAPL"])
    screen = store.save(7, definition())
    path = write_bars(tmp_path)
    store.save_evidence(7, SYMBOL, evidence(), STAMP-1)
    before = screener.scan(7, screen, cutoff=STAMP-5)
    assert before["baseline"] and before["rows"][0]["status"] == "missing"
    after = screener.scan(7, screen, cutoff=STAMP)
    row = after["rows"][0]
    assert row["values"] == {"profitable_3y": 1, "cashflow": 500000, "dv_ttm": 3.5, "cross_ma20": 1}
    assert row["data_as_of"] == "2026-12-28" and after["entered"] == [SYMBOL]
    path.unlink()
    unknown = screener.scan(7, screen, cutoff=STAMP+1)
    assert not unknown["exited"] and unknown["rows"][0]["status"] == "missing"
    write_bars(tmp_path, rising=False)
    last = screener.scan(7, screen, cutoff=STAMP+2)
    assert last["exited"] == [SYMBOL] and last["rows"][0]["status"] == "excluded"
    assert len(store.runs(7, screen["id"])) == 4 and not store.runs(8, screen["id"])
    assert not store.evidence(8, STAMP)
    changed = store.save(7, definition(mode="any", pool="local"), screen["id"])
    reset = screener.scan(7, changed, cutoff=STAMP+3)
    assert reset["baseline"] and not reset["entered"] and reset["rows"][0]["status"] == "selected"
    with pytest.raises(ValueError):
        screener.scan(7, screen, cutoff=STAMP+4)


def test_schedule_local_only_once_per_weekday(tmp_path, monkeypatch):
    write_bars(tmp_path)
    screen = store.save(11, definition(scheduled=True, pool="local"))
    monkeypatch.setattr(ev.tushare_service, "_get_pro", lambda: pytest.fail("no external calls"))
    now = datetime.fromtimestamp(screen["updated_at"], SHANGHAI_TZ) + timedelta(days=1)
    while now.weekday() >= 5:
        now += timedelta(days=1)
    now = now.replace(hour=22)
    assert screener.run_due(now) == 1 and screener.run_due(now) == 0
    assert store.runs(11, screen["id"])[0]["scheduled_day"] == now.date().isoformat()


class FakePro:
    def __getattr__(self, api):
        def fetch(**params):
            if api == "daily_basic":
                raise RuntimeError("积分不足 SECRET")
            if api == "top_inst":
                raise RuntimeError("每分钟限制 SECRET")
            if api == "top_list":
                return pd.DataFrame([{"ts_code": CODE, "trade_date": params["trade_date"], "net_amount": 12500,
                                      "reason": "异常波动", "future_return": 999}])
            if api == "dividend":
                row = dict(ts_code=CODE, imp_ann_date="20260515", ann_date="20260415", end_date="20251231",
                           ex_date="20260522", cash_div_tax=0.5, base_share=100, div_proc="实施")
                return pd.DataFrame([row, {**row, "div_proc": "预案"}, {**row, "ex_date": "20301231"},
                                     {**row, "ann_date": "20310101"}, {**row, "ts_code": "999999.SH"}])
            if api == "fund_portfolio":
                q = params["period"]
                row = dict(ts_code="00001.OF", symbol=CODE, end_date=q, ann_date="20261001",
                           amount=100 if q == "20260930" else 70)
                return pd.DataFrame([row, {**row, "amount": 90, "ann_date": "20300101"},
                                     {**row, "ts_code": q+".OF", "amount": 5000}])
            if api == "index_member_all":
                return pd.DataFrame([dict(l1_code="801120.SI", l1_name="食品饮料", ts_code=CODE, in_date="20220101")])
            if api in ("sw_daily", "index_daily"):
                return pd.DataFrame([dict(ts_code=params["ts_code"], trade_date=(NOW - timedelta(days=20-i)).date(),
                                          close=100+i if api=="sw_daily" else 100) for i in range(21)])
            return pd.DataFrame([])
        return fetch


def test_authorized_queries_filter_reports_and_keep_actual_observations(monkeypatch):
    pro = FakePro()
    dividend = ev._packet(pro, "dividend", CODE, NOW.date(), NOW.date())
    assert len(dividend["rows"]) == 1
    facts = ev._fund(pro, CODE, NOW.date())
    assert facts["values"] == {"fund_count": 2, "fund_shares": 5100, "fund_change": 30}
    monkeypatch.setattr(ev.market_history_cache, "load_series", lambda *args: {"items": [
        dict(sector_code="BK", sector_name="食品饮料", main_net_inflow=i, rank=6, trade_date=(NOW - timedelta(days=i)).date())
        for i in range(5)]})
    sector = ev._industry(pro, CODE, NOW.date())
    assert sector["values"] == {"industry_relative": 20, "industry_rank": 6, "industry_positive_days": 4}
    monkeypatch.setattr(ev.tushare_service, "_get_pro", lambda: pro)
    token = current_user_id.set(8)
    try:
        with pytest.raises(ValueError):
            ev.refresh(9, SYMBOL, ["daily"])
        update = ev.refresh(8, SYMBOL, ["daily", "list"])
        assert "SECRET" not in str(update) and update["status"] == "partial"
        current = ev.for_strategy(SYMBOL)
        assert current["values"]["lhb_net"] == 12500
        assert "future_return" not in str(current) and "SECRET" not in str(current)
        assert not ev.for_strategy(SYMBOL, "2001-01-01")["sources"]
        monkeypatch.setattr(ev.tushare_service, "_get_pro", lambda: None)
        assert ev.refresh(8, SYMBOL, ["daily"])["status"] == "unconfigured"
    finally:
        current_user_id.reset(token)


def test_strategy_evidence_payout_and_missing_year(monkeypatch):
    records = {k: {**v, "observed_at": STAMP, "revision_id": 1} for k, v in evidence().items()}
    data = ev.summarize(records, STAMP)
    assert data["values"]["payout"] == 50 and data["values"]["market_cap"] == 50000
    monkeypatch.setattr(views.strategy_workspace_service, "retrieve_strategy_knowledge", lambda *a, **k: {})
    scored = views._score_views({"symbol": SYMBOL, "technical": {}, "flow": {}, "fundamentals": {}, "stock_evidence": data})
    red = next(v for v in scored if v["strategy_id"] == "dividend_yield")
    assert "3.50%" in red["viewpoint"] and "50.00%" in red["viewpoint"]
    assert "daily_basic" in red["metadata"]["evidence_versions"]
    del records["income"]["rows"][1]
    assert "profitable_3y" not in ev.summarize(records, STAMP)["values"]
    assert not ev.summarize(records, STAMP-1)["values"]


def test_authenticated_crud_and_agent_limits(tmp_path):
    app = FastAPI()
    app.include_router(stock_picker_agents.router)
    user = SimpleNamespace(id=10)
    app.dependency_overrides[get_current_user] = lambda: user
    with TestClient(app) as client:
        payload = definition(pool="local")
        bad = {**payload, "conditions": [{"field": "bogus", "op": ">", "value": 1}]}
        assert client.post(BASE + "/screens", json=bad).status_code == 422
        repeated = {**payload, "conditions": payload["conditions"] * 2}
        assert client.post(BASE + "/screens", json=repeated).status_code == 422
        sid = client.post(BASE + "/screens", json=payload).json()["id"]
        assert client.put(BASE + "/screens/" + sid, json=repeated).status_code == 422
        url = BASE + "/screens/" + sid
        assert client.get(BASE + "/screens").json()["items"][0]["id"] == sid
        assert client.post(url + "/scan").json()["baseline"]
        assert len(client.get(url + "/runs").json()["items"]) == 1
        assert client.post(BASE + "/abc/run", json={"symbols": [SYMBOL] * 31}).status_code == 422
        user.id = 2
        assert client.put(url, json=payload).status_code == 404
        assert client.delete(url).status_code == 404
        assert client.post(url + "/scan").status_code == 404
        user.id = 10
        assert client.delete(url).status_code == 200
        assert not store.runs(user.id, sid)


@pytest.mark.parametrize("update", [{"synthetic": True}, {"example_only": True},
                                    {"interval": "5m"}, {"symbol": "600002.SS"}])
def test_screener_ignores_examples_and_other_instruments(tmp_path, update):
    path = write_bars(tmp_path)
    entry = json.loads(path.read_text())
    entry["payload"].update(update)
    path.write_text(json.dumps(entry))
    assert screener._bars(SYMBOL, ["1y"], STAMP) == ({}, {})


def test_no_model_dispatch_or_provider_error_leak_when_all_quotes_fail(monkeypatch):
    import asyncio
    from app.services import stock_picker_agent_service as picker
    from app.storage import stock_picker_agent_store

    async def unavailable(symbol):
        raise RuntimeError("https://upstream.invalid/private?token=secret")

    monkeypatch.setattr(picker.transaction_agent_service, "generate_strategy_views", unavailable)
    monkeypatch.setattr(picker.llm_client, "chat_completion_json_array",
                        lambda *a, **kw: pytest.fail("No candidates with evidence"))
    agent = stock_picker_agent_store.list_agents(1)[0]
    result = asyncio.run(picker.run_agent(1, agent["id"], [SYMBOL]))["result"]
    assert result["execution_mode"] == "rule_fallback"
    assert result["excluded_stocks"][0]["stock_code"] == SYMBOL
    assert "secret" not in json.dumps(result)
