"""Local fixtures only. No live prices or model access."""
from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.deps.auth import get_current_user
from app.routers import decision_signals, tracking
from app.services import decision_signal_scorecard as scores, tracking_service
from app.services.market_time import SHANGHAI_TZ
from app.storage import kline_bundle_cache as cache, tracking_store

BASE = datetime(2025, 3, 3, 16, tzinfo=SHANGHAI_TZ)
END = BASE + timedelta(days=220)
SYMBOL = "600000.SS"


def opinion(sid="value_investing", direction="bullish", **changes):
    view = {"strategy_id": sid, "symbol": SYMBOL, "direction": direction, "as_of": None,
            "source": {"data_as_of": "2025-03-03", "mode": "rule_based_data_aligned"}, "knowledge_version": "original",
            "rag_config_version": 3, "model_version": "rules.v1", **changes}
    return {"symbol": SYMBOL, "reason": "测试原始观点", "evidence_refs": [
        {"kind": "strategy", "id": sid, "observed_at": 0, "snapshot": view}]}


def candles(opening=100, close=105):
    bars = []
    for i in range(205):
        day = BASE + timedelta(days=i)
        if day.weekday() < 5:
            bars.append(dict(t=day.replace(hour=0).timestamp(), o=opening, c=close, v=2500))
    return bars


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(tracking_store.time, "time", lambda: BASE.timestamp())
    entries = {}

    def save(symbol=SYMBOL, bars=None, saved=END, basis="qfq"):
        entries[symbol] = {"saved_at": saved.isoformat(), "payload": {"price_basis": basis,
                "kline_source": "test", "candles": candles() if bars is None else bars}}
    save()
    save("INDEX_HS300", candles(200, 202))
    monkeypatch.setattr(cache, "load_bundle", lambda key, window, _: entries.get(key) if window == "1y" else None)
    return save


def test_capture_is_atomic_original_opinion_and_deduplicated(local):
    saved = tracking_store.create_thesis(9, opinion())
    tracking_store.create_thesis(9, opinion(direction="bearish"))
    tracking_store.create_thesis(9, opinion(as_of="2025-01-01"))
    tracking_store.create_thesis(9, opinion(direction="neutral"))
    tracking_store.create_thesis(9, opinion(symbol="000001.SZ"))
    tracking_store.create_thesis(9, {"symbol": SYMBOL, "reason": "人工记录"})
    tracking_store.update_thesis(9, saved["id"], {"revision": 1, "status": "closed", "evidence_refs": []})
    report = scores.report(9)
    assert report["excluded"] == {"historical": 1, "neutral": 1, "duplicate": 1}
    assert report["total"] == report["pending"] == 1 and report["hit_rate_pct"] is None
    assert scores.report(8)["total"] == 0
    assert scores.refresh(9, END.timestamp()) == 1
    for period in scores.HORIZONS:
        result = scores.report(9, horizon_days=period)
        assert result["evaluated"] == result["hits"] == result["benchmark_count"] == 1
        assert result["mean_return_pct"] == 5 and result["mean_excess_pct"] == 4
        item = result["items"][0]
        assert item["created_at"] == BASE.timestamp()
        assert item["versions"]["knowledge_version"] == "original"
        assert item["thesis_id"] == saved["id"] and item["outcome"]["start_date"] == "2025-03-04"
    assert scores.report(9, horizon_days=5)["items"][0]["outcome"]["end_date"] == "2025-03-10"
    local(bars=candles(close=80))
    assert scores.refresh(9, END.timestamp()) == 0
    assert scores.report(9)["hit_rate_pct"] == 100


def test_benchmark_rounds_only_after_subtraction(local):
    local(bars=candles(100, 98.384735))
    local("INDEX_HS300", candles(100, 107.495974))
    tracking_store.create_thesis(9, opinion())
    scores.refresh(9, END.timestamp())
    outcome = scores.report(9, horizon_days=60)["items"][0]["outcome"]
    assert outcome["return_pct"] == -1.6153
    assert outcome["benchmark_return_pct"] == 7.496
    assert outcome["excess_return_pct"] == -9.1112


def test_session_boundary_suspension_and_no_unfinished_daily_prices(local):
    tracking_store.create_thesis(9, opinion("swing_trading", "bearish"))
    bars = candles(100, 99)
    bars[1]["suspended"] = True
    local(bars=bars, saved=BASE)
    local("INDEX_HS300", candles(200, 202), saved=BASE)
    assert scores.refresh(9, BASE.timestamp()) == 1
    assert scores.report(9, horizon_days=5)["pending"] == 1
    assert scores.report(9, horizon_days=60)["excluded"] == {"shorter": 1}
    early = (BASE + timedelta(days=8)).replace(hour=14)
    local(bars=bars, saved=early)
    local("INDEX_HS300", candles(200, 202), saved=early)
    scores.refresh(9, early.timestamp())
    assert scores.report(9, horizon_days=5)["pending"] == 1
    close = BASE + timedelta(days=8)
    local(bars=bars, saved=close)
    local("INDEX_HS300", candles(200, 202), saved=close)
    scores.refresh(9, close.timestamp())
    item = scores.report(9, horizon_days=5)["items"][0]
    assert item["outcome"]["direction_correct"] is True
    assert item["outcome"]["start_date"] == "2025-03-05"
    assert item["outcome"]["end_date"] == "2025-03-11"
    assert item["outcome"]["excess_return_pct"] == -2


@pytest.mark.parametrize("issue", ["raw", "mixed", "gap", "missing_start", "calendar_gap", "intraday_cache"])
def test_gaps_are_not_moved_or_zero_filled(local, issue):
    tracking_store.create_thesis(9, opinion())
    bars = candles()
    if issue == "raw":
        local(basis="raw")
    elif issue == "mixed":
        bars[2]["price_basis"] = "raw"
        local(bars=bars)
    elif issue == "intraday_cache":
        local(saved=(BASE + timedelta(days=7)).replace(hour=11))
    elif issue == "calendar_gap":
        local("INDEX_HS300", bars[:2] + bars[3:])
    else:
        bars.pop(1 if issue == "missing_start" else 3)
        local(bars=bars)
    scores.refresh(9, END.timestamp())
    result = scores.report(9, horizon_days=5)
    assert result["unavailable"] == 1
    assert result["hit_rate_pct"] is None and result["mean_return_pct"] is None


def test_manual_and_scheduled_local_scan_share_frozen_results(local):
    tracking_store.create_thesis(9, opinion())
    local("INDEX_SH_COMP", candles(100, 110))
    local("INDEX_HS300", [])
    assert tracking_service.refresh(9, now=END.timestamp())["scorecard_checked"] == 1
    report = scores.report(9)
    assert report["evaluated"] == 1 and report["benchmark_count"] == 0
    assert report["mean_excess_pct"] is None
    local(bars=candles(close=80))
    local("INDEX_HS300", candles(200, 202))
    tracking_service.refresh(9, now=END.timestamp() + 1)
    assert scores.report(9)["mean_excess_pct"] == 4


def test_authenticated_read_and_paginated_stats(local):
    app = FastAPI()
    app.include_router(tracking.router)
    app.include_router(decision_signals.router)
    account = SimpleNamespace(id=9)
    app.dependency_overrides[get_current_user] = lambda: account
    url = "/api/decision-signals/scorecard"
    with TestClient(app) as client:
        for sid, direction in (("swing_trading", "bullish"), ("value_investing", "bearish")):
            assert client.post("/api/tracking/theses", json=opinion(sid, direction)).status_code == 201
        scores.refresh(9, END.timestamp())
        first = client.get(url + "?limit=1").json()
        assert first["total"] == 2 and first["hit_rate_pct"] == 50 and len(first["items"]) == 1
        assert first["items"] != client.get(url + "?page=2&limit=1").json()["items"]
        assert client.get(url + "?strategy_id=swing_trading").json()["hit_rate_pct"] == 100
        assert client.get(url + "?horizon_days=6").status_code == 422
        account.id = 10
        assert client.get(url).json()["items"] == []


def test_explicit_auth_and_valid_saved_view_are_required(local, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "auth_required", True)
    app = FastAPI()
    app.include_router(tracking.router)
    app.include_router(decision_signals.router)
    with TestClient(app) as client:
        assert client.get("/api/decision-signals/scorecard").status_code == 401
        assert client.post("/api/tracking/theses", json=opinion()).status_code == 401
    tracking_store.create_thesis(9, opinion(source={"mode": "manual"}))
    tracking_store.create_thesis(9, opinion(source={"mode": "rule_based_data_aligned", "data_as_of": "2099-11-11"}))
    tracking_store.create_thesis(9, opinion(direction="unknown"))
    assert scores.report(9)["total"] == 0
    assert scores.refresh(9, END.timestamp()) == 0


def test_cache_identity_and_provider_basis(monkeypatch):
    payload = {"symbol": SYMBOL, "interval": "1d", "candles": candles(), "kline_source": "tencent"}
    entry = {"saved_at": END.isoformat(), "payload": payload}
    monkeypatch.setattr(cache, "load_bundle", lambda *_: entry)
    assert not scores._local_series((SYMBOL,), BASE.timestamp())[0]
    assert scores._local_series((SYMBOL,), END.timestamp())[1]["basis"] == "qfq"
    assert not scores._local_series(("000001.SZ",), END.timestamp())[0]
    for key, value in (("interval", "1wk"), ("adjustflag", "3"), ("price_basis", "unknown"), ("synthetic", True)):
        old = dict(payload)
        payload[key] = value
        assert not scores._local_series((SYMBOL,), END.timestamp())[0]
        payload.clear()
        payload.update(old)
    payload["index_key"] = "SH_COMP"
    assert not scores._local_series(("INDEX_HS300",), END.timestamp(), index=True)[0]


def test_existing_tracking_archive_upgrades_without_manufacturing_predictions(tmp_path):
    from app.storage import sqlite_bootstrap
    path = tmp_path / "tracking.sqlite3"
    schema_v1 = tracking_store._SCHEMA.split("CREATE TABLE IF NOT EXISTS saved_strategy_signals")[0]
    with sqlite_bootstrap.connection(path, schema_v1) as conn:
        conn.execute("INSERT INTO theses VALUES (?,?,?,?,?,?,?,?,?)",
                     (9, "old", SYMBOL, "active", 1, "2025-04-01", '{"reason":"original"}', 1, 1))
    assert scores.report(9)["items"] == []
    assert tracking_store.get_thesis(9, "old") == {"reason": "original"}
    with tracking_store.connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
