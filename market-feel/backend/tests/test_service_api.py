from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.domain import make_snapshot
from app.main import create_app
from app.service import MarketFeelService, market_state, should_collect
from app.store import SnapshotStore


SHANGHAI = ZoneInfo("Asia/Shanghai")


def seeded_service(tmp_path: Path) -> MarketFeelService:
    now = datetime(2026, 11, 23, 11, 30, tzinfo=SHANGHAI)
    store = SnapshotStore(tmp_path / "market.sqlite3")
    snapshot, distribution = make_snapshot(
        snapshot_id="20261123-1130",
        trade_date="2026-11-23",
        as_of=now,
        market_state="trading",
        final=False,
        benchmark_pct=0.5,
        returns_pct=[-1, -0.5, -0.2, 0.1, 0.3],
        expected_count=5,
        source="test",
        source_time=now,
        received_at=now,
        stale=False,
    )
    store.save(snapshot, distribution)
    return MarketFeelService(store, clock=lambda: now)


def test_public_endpoints(tmp_path):
    app = create_app(seeded_service(tmp_path), enable_scheduler=False)
    with TestClient(app) as client:
        latest = client.get("/api/v1/market-feel/latest")
        assert latest.status_code == 200
        assert latest.json()["snapshot_id"] == "20261123-1130"

        history = client.get("/api/v1/market-feel/history?limit=10")
        assert history.status_code == 200
        assert [item["snapshot_id"] for item in history.json()] == ["20261123-1130"]

        snapshot = client.get("/api/v1/market-feel/snapshots/20261123-1130")
        assert snapshot.status_code == 200

        distribution = client.get("/api/v1/market-feel/snapshots/20261123-1130/distribution")
        assert distribution.status_code == 200
        assert distribution.json()["sample_count"] == 5

        assert client.get("/api/v1/market-feel/snapshots/missing").status_code == 404


def test_empty_store_returns_no_snapshot_or_distribution(tmp_path):
    now = datetime(2026, 11, 23, 10, 0, tzinfo=SHANGHAI)
    service = MarketFeelService(SnapshotStore(tmp_path / "empty.sqlite3"), clock=lambda: now)
    app = create_app(service, enable_scheduler=False)
    with TestClient(app) as client:
        assert client.get("/api/v1/market-feel/latest").status_code == 404
        assert client.get("/api/v1/market-feel/snapshots/demo").status_code == 404
        assert client.get("/api/v1/market-feel/snapshots/demo/distribution").status_code == 404
        assert client.get("/api/v1/market-feel/history").json() == []


def test_market_clock_states_and_collection_window():
    base = datetime(2026, 11, 23, tzinfo=SHANGHAI)
    assert market_state(base.replace(hour=9, minute=0)) == "preopen"
    assert market_state(base.replace(hour=10, minute=0)) == "trading"
    assert market_state(base.replace(hour=12, minute=0)) == "lunch"
    assert market_state(base.replace(hour=14, minute=0)) == "trading"
    assert market_state(base.replace(hour=15, minute=6)) == "closed"
    assert should_collect(base.replace(hour=9, minute=31)) is True
    assert should_collect(base.replace(hour=15, minute=6)) is True
    assert should_collect(base.replace(hour=15, minute=16)) is False
    assert should_collect(base.replace(hour=10, minute=0), has_final_today=True) is False


def test_final_snapshot_is_immutable(tmp_path):
    store = SnapshotStore(tmp_path / "final.sqlite3")
    now = datetime(2026, 11, 23, 15, 6, tzinfo=SHANGHAI)
    first, distribution = make_snapshot(
        snapshot_id="20261123-1506",
        trade_date="2026-11-23",
        as_of=now,
        market_state="closed",
        final=True,
        benchmark_pct=0.3,
        returns_pct=[-1, 0, 1],
        expected_count=3,
        source="test",
        source_time=now.replace(hour=15),
        received_at=now,
        stale=False,
    )
    store.save(first, distribution)
    changed = first.model_copy(update={"snapshot_id": "20261123-1507", "gap_pp": 99})
    saved = store.save(changed, distribution)
    assert saved.snapshot_id == "20261123-1506"
    assert saved.gap_pp != 99


def test_unfinalized_intraday_snapshot_cannot_remain_shareable_after_close(tmp_path):
    store = SnapshotStore(tmp_path / "unfinalized.sqlite3")
    snapshot_time = datetime(2026, 11, 23, 15, 0, tzinfo=SHANGHAI)
    snapshot, distribution = make_snapshot(
        snapshot_id="20261123-1500",
        trade_date="2026-11-23",
        as_of=snapshot_time,
        market_state="trading",
        final=False,
        benchmark_pct=0.3,
        returns_pct=[-1, 0, 1],
        expected_count=3,
        source="test",
        source_time=snapshot_time,
        received_at=snapshot_time,
        stale=False,
    )
    assert snapshot.data_quality.share_allowed is True
    store.save(snapshot, distribution)
    service = MarketFeelService(
        store,
        clock=lambda: snapshot_time.replace(hour=15, minute=6),
    )

    latest = service.latest()

    assert latest.verdict.code == "data_pending"
    assert "收盘数据" in latest.verdict.reason
    assert latest.data_quality.stale is True
    assert latest.data_quality.share_allowed is False


def test_1130_snapshot_remains_current_through_lunch(tmp_path):
    store = SnapshotStore(tmp_path / "lunch.sqlite3")
    snapshot_time = datetime(2026, 11, 23, 11, 30, tzinfo=SHANGHAI)
    snapshot, distribution = make_snapshot(
        snapshot_id="20261123-1130",
        trade_date="2026-11-23",
        as_of=snapshot_time,
        market_state="trading",
        final=False,
        benchmark_pct=0.3,
        returns_pct=[-1, 0, 1],
        expected_count=3,
        source="test",
        source_time=snapshot_time,
        received_at=snapshot_time,
        stale=False,
    )
    store.save(snapshot, distribution)
    service = MarketFeelService(
        store,
        clock=lambda: snapshot_time.replace(hour=12, minute=20),
    )

    latest = service.latest()

    assert latest.data_quality.stale is False
    assert latest.data_quality.share_allowed is True


def test_built_frontend_and_share_metadata(tmp_path, monkeypatch):
    frontend = tmp_path / "dist"
    frontend.mkdir()
    (frontend / "index.html").write_text(
        '<!doctype html><meta property="og:title" content="A股体感卡" />'
        '<meta property="og:description" content="中证全指与全 A 个股涨跌分布" />'
        '<title>A股体感卡</title><div id="root"></div>',
        encoding="utf-8",
    )
    monkeypatch.setenv("MARKET_FEEL_FRONTEND_DIST", str(frontend))
    app = create_app(seeded_service(tmp_path), enable_scheduler=False)
    with TestClient(app) as client:
        home = client.get("/")
        share = client.get("/s/20261123-1130")
    assert home.status_code == 200
    assert "A股体感卡" in home.text
    assert share.status_code == 200
    assert "指数上涨，个股中位数下跌｜A股体感卡" in share.text
    assert "全A中位数" in share.text
