"""Historical practice uses isolated local stores and deterministic provider doubles."""
import asyncio
from datetime import date, datetime, timedelta
import json
import subprocess

import httpx
import pytest

from app.config import settings
from app.services import a_share_stocks, data_collection as collection, training_history as training
from app.services.market_time import market_timestamp
from app.storage import data_asset_manager, data_collection_store as queue, training_history_store as history

SYM = "600519.SS"
OTHER = "000001.SZ"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    async def unexpected_http(*args, **kwargs):
        pytest.fail("history tests must use offline providers")
    monkeypatch.setattr(training.kline_baostock, "is_baostock_installed", lambda: False)
    monkeypatch.setattr(httpx.AsyncClient, "get", unexpected_http)


def weekdays(count, start="2025-03-03"):
    day = date.fromisoformat(start)
    result = []
    while len(result) < count:
        if day.weekday() < 5:
            result.append(day)
        day += timedelta(days=1)
    return result


def bars(days, minute=False):
    stamps = list(range(575, 691, 5)) + list(range(785, 901, 5)) if minute else [0]
    return [dict(t=market_timestamp(datetime.combine(day, datetime.min.time())) + m*60,
                 o=10, c=11, l=9, h=12, v=300, amount=1000) for day in days for m in stamps]


def test_empty_coverage_does_not_start_or_create_a_database(tmp_path):
    report = training.coverage()
    assert not report["running"] and not report["enabled"] and report["size_bytes"] == 0
    assert report["items"][0]["samples"] == {"20": 0, "60": 0, "120": 0}
    with pytest.raises(ValueError, match="暂无符合"):
        training.sample("5m", 1)
    assert not history.path().exists() and not (tmp_path / "data_center.sqlite3").exists()


def test_raw_daily_history_exact_start_warmup_idempotent_update_and_statistics():
    days = weekdays(190)
    daily = bars(days)
    daily[60].update(pre_close=10.3, metrics={"unrelated": "private"})
    assert history.save_bars(SYM, "1d", daily, name="名称", source="公开") == 190
    assert history.save_bars(SYM, "1d", daily, source="公开") == 0
    item = training.coverage("600519")["items"][0]
    assert item["bars"] == 190 and item["samples"] == {"20": 111, "60": 71, "120": 11}
    assert training.coverage(OTHER)["items"][0]["bars"] == 0
    result = training.sample("1d", 120, "600519.SH", days[60].isoformat())
    assert result["name"] == "名称" and result["source"] == "公开"
    assert len(result["candles"]) == 180 and result["candles"][60]["pre_close"] == 10.3
    assert "metrics" not in result["candles"][60]
    with pytest.raises(ValueError):
        training.sample("1d", 60, SYM, days[59].isoformat())
    with pytest.raises(ValueError):
        training.sample("1d", 20, SYM, (days[60] - timedelta(days=1)).isoformat())  # Sunday
    with pytest.raises(ValueError):
        training.sample("1d", 120, SYM, days[71].isoformat())


def test_draws_stock_before_choosing_window(monkeypatch):
    history.save_bars(SYM, "1d", bars(weekdays(80)))
    history.save_bars(OTHER, "1d", bars(weekdays(200)))
    def choose(stocks):
        assert sorted(stocks) == [OTHER, SYM]
        return SYM
    monkeypatch.setattr(history.random, "choice", choose)
    result = training.sample("1d", 20)
    assert result["symbol"] == SYM and len(result["candles"]) == 80


def test_bad_rows_and_separate_windows():
    days = weekdays(80)
    daily = bars(days)
    for invalid in (daily[::-1], daily + daily[-1:], [{**daily[0], "o": float("nan")}],
                    [{**daily[0], "l": 13}], [{**daily[0], "v": -1}]):
        with pytest.raises(ValueError):
            history.save_bars(SYM, "1d", invalid)
    history.save_bars(SYM, "1d", daily[:50])
    history.save_bars(SYM, "1d", bars(weekdays(50, "2025-09-01")))
    with pytest.raises(ValueError):
        training.sample("1d", 20)


def test_minute_missing_day_malformed_session_and_repair():
    days = weekdays(7)
    minute = bars(days, True)
    # Neither a missing minute nor an entire missing weekday can be spliced away.
    history.save_bars(SYM, "5m", minute[:96] + minute[97:192] + minute[240:])
    item = training.coverage()["items"][1]
    assert item["bars"] == 5 * 48
    assert item["samples"] == {"1": 0, "2": 0, "5": 0}
    with pytest.raises(ValueError):
        training.sample("5m", 1)
    history.save_bars(SYM, "5m", minute)
    history.save_bars(SYM, "5m", minute[:-1])
    item = training.coverage()["items"][1]
    assert item["samples"] == {"1": 5, "2": 4, "5": 1}
    result = training.sample("5m", 5, "600519", days[2].isoformat())
    actual = result["candles"]
    assert [r["t"] for r in actual] == [r["t"] for r in minute]
    assert actual[96]["pre_close"] == actual[143]["pre_close"] == 11
    with pytest.raises(ValueError, match="交易时段"):
        history.save_bars(SYM, "5m", [{**minute[0], "t": minute[0]["t"]-300}])


def universe(n):
    return [{"symbol": f"{600000 + index}.SS", "name": "股票"} for index in range(n)]


def test_first_visit_seeds_only_raw_public_history_and_respects_disable(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "enable_data_collection", True)
    monkeypatch.setattr(a_share_stocks, "load_stocks", lambda: universe(5000))
    collection.update_config({"symbols": [SYM], "use_watchlists": False})
    cache = tmp_path / "kline_bundle_cache"
    cache.mkdir()
    for i, (symbol, source, basis) in enumerate([(SYM, "东方财富历史日线", "raw"),
                                                (OTHER, "东方财富历史日线", "qfq"),
                                                (OTHER, "Tushare daily", "raw")]):
        data = {"symbol": symbol, "source": source, "interval": "1d", "price_basis": basis,
                "volume_unit": "shares", "candles": bars(weekdays(90))}
        (cache / f"REPLAY_{i}_1d.json").write_text(json.dumps({"payload": data}))
    assert not collection.get_config()["sources"]["training_daily"]["enabled"]
    first = training.ensure_enabled()
    assert first["enabled"] and first["running"]
    assert training.sample("1d", 20)["symbol"] == SYM
    assert training.coverage(OTHER)["items"][0]["bars"] == 0
    for sid in training.SOURCES:
        assert collection.get_config()["sources"][sid]["daily_at"] == "18:30"
        frozen = queue.active_round_symbols(sid)
        assert frozen[0] == SYM and len(frozen) == 31
    assert queue.active_round_symbols("training_daily") == queue.active_round_symbols("training_5m")
    collection.update_config({"sources": {sid: {"enabled": False} for sid in training.SOURCES}})
    assert not training.ensure_enabled()["enabled"]
    assert len(queue.list_jobs()) == 2
    assert data_asset_manager._category(history.path().name) == "research"
    assert data_asset_manager._category("training_sessions.sqlite3-wal") == "research"


def test_priority_request_survives_running_job_and_uses_default_context(monkeypatch):
    monkeypatch.setattr(settings, "enable_data_collection", True)
    monkeypatch.setattr(collection, "_symbol_pool", lambda: [])
    monkeypatch.setattr(a_share_stocks, "load_stocks", lambda: universe(100))
    collection.update_config({"enabled": False, "max_symbols_per_cycle": 1})
    first = collection.enqueue(["training_daily"])["jobs"][0]
    active = queue.claim_job(100)
    assert active["id"] == first["id"]
    assert training.request_symbol("000001", "1d")["status"] == "running"
    assert history.pending("1d", 1) == [OTHER]
    queue.checkpoint_symbol(active["id"], active["payload"]["symbols"][0])
    queue.finish_job(first["id"], {"status": "success"})
    collection._continue_rounds()
    request = queue.claim_job(100)
    assert request["payload"]["training_request"]
    async def fake(symbol, interval, start, end):
        assert symbol == OTHER and interval == "1d"
        return bars(weekdays(100))
    monkeypatch.setattr(training, "_eastmoney", fake)
    result = asyncio.run(training.collect("training_daily", request))
    assert result["records_added"] == 100 and result["status"] == "success"
    queue.finish_job(request["id"], result)
    assert not history.pending("1d", 1)
    assert training.sample("1d", 20, OTHER)["symbol"] == OTHER


def test_backfill_persists_recent_minutes_before_throttle_then_resumes(monkeypatch):
    monkeypatch.setattr(settings, "enable_data_collection", True)
    monkeypatch.setattr(history, "last_complete_date", lambda: date(2025, 12, 30))
    async def no_wait(seconds):
        pass
    monkeypatch.setattr(training.asyncio, "sleep", no_wait)
    windows = []
    async def fake(symbol, interval, start, end):
        windows.append((start, end))
        if len(windows) == 2:
            raise httpx.HTTPStatusError("sensitive", request=httpx.Request("GET", "https://example.org"),
                                        response=httpx.Response(429))
        return bars([d for d in weekdays(7, start.isoformat()) if d <= end], True)
    monkeypatch.setattr(training, "_eastmoney", fake)
    training.request_symbol(SYM, "5m")
    job = queue.claim_job(100)
    outcome = asyncio.run(training.collect("training_5m", job))
    assert outcome["status"] == "partial" and outcome["error_code"] == "http_429"
    assert training.sample("5m", 1)["symbol"] == SYM
    assert history.pending("5m", 1) == [SYM]
    assert training.coverage()["items"][1]["failed"] == 1
    result = asyncio.run(training.collect("training_5m", job))
    assert result["status"] == "success"
    assert windows[1] == windows[2] and windows[-1][0] == date(2023, 12, 30)
    assert not history.pending("5m", 1)
    assert training.coverage()["items"][1]["failed"] == 0
    queue.finish_job(job["id"], result)


def test_invalid_requests():
    for args in (("1m", 1), ("1d", 1), ("5m", 1, "ABC"), ("1d", 20, "000001.SS"),
                 ("5m", 1, SYM, "2024-15-44")):
        with pytest.raises(ValueError):
            training.sample(*args)


def test_recent_refresh_precedes_retry_of_older_gap_and_updates_bj_name(monkeypatch):
    monkeypatch.setattr(settings, "enable_data_collection", True)
    monkeypatch.setattr(history, "last_complete_date", lambda: date(2025, 10, 15))
    monkeypatch.setattr(a_share_stocks, "load_stocks",
                        lambda: [{"code": "920001", "symbol": "920001.SS", "name": "示例"}])
    assert training.pool([]) == ["920001.BJ"]
    history.checkpoint("920001.BJ", "5m", target="2025-10-01", next_end="2024-07-01",
                       error="history_unavailable", done=True)
    windows = []
    async def no_wait(seconds):
        pass
    monkeypatch.setattr(training.asyncio, "sleep", no_wait)
    async def fetch(symbol, interval, start, end):
        windows.append((start, end))
        if end < date(2025, 1, 1):
            raise ValueError("unavailable")
        return "公开", history.prepare("5m", bars(weekdays(3, "2025-10-13"), True))
    monkeypatch.setattr(training, "_fetch", fetch)
    training.request_symbol("920001", "5m")
    outcome = asyncio.run(training.collect("training_5m", queue.claim_job(100)))
    assert outcome["status"] == "partial" and outcome["retry_after_seconds"] == 30
    assert [end for _, end in windows] == [date(2025, 10, 15), date(2024, 7, 1)]
    assert training.sample("5m", 1)["name"] == "示例"
    progress = history.progress("920001.BJ", "5m")
    assert progress["target"] == "2025-10-15" and progress["next_end"] == "2024-07-01"


def test_sdk_fallback_and_exact_provider_range(monkeypatch):
    async def unavailable(*args):
        raise TimeoutError
    monkeypatch.setattr(training, "_eastmoney", unavailable)
    monkeypatch.setattr(training, "kline_sdk_enabled", lambda name: True)
    monkeypatch.setattr(training.kline_baostock, "is_baostock_installed", lambda: True)
    monkeypatch.setattr(training, "_baostock", lambda *args: bars(weekdays(5), True))
    provider, days = asyncio.run(training._fetch(SYM, "5m", date(2025, 3, 4), date(2025, 3, 5)))
    assert provider == "Baostock"
    assert list(days) == ["2025-03-04", "2025-03-05"]


def test_truncated_response_uses_complete_backup_without_mixing(monkeypatch):
    async def truncated(*args):
        return bars(weekdays(2, "2025-03-25"), True)
    monkeypatch.setattr(training, "_eastmoney", truncated)
    monkeypatch.setattr(training, "kline_sdk_enabled", lambda name: True)
    monkeypatch.setattr(training.kline_baostock, "is_baostock_installed", lambda: True)
    monkeypatch.setattr(training, "_baostock", lambda *args: bars(weekdays(20), True))
    provider, days = asyncio.run(training._fetch(SYM, "5m", date(2025, 3, 1), date(2025, 3, 31)))
    assert provider == "Baostock" and len(days) == 20


def test_stalled_sdk_is_bounded_and_does_not_drop_valid_primary_days(monkeypatch):
    async def truncated(*args):
        return bars(weekdays(2, "2025-03-25"), True)

    calls = []

    def stall(command, **kwargs):
        calls.append((command, kwargs))
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(training, "_eastmoney", truncated)
    monkeypatch.setattr(training, "kline_sdk_enabled", lambda name: True)
    monkeypatch.setattr(training.kline_baostock, "is_baostock_installed", lambda: True)
    monkeypatch.setattr(training.subprocess, "run", stall)
    provider, days = asyncio.run(training._fetch(SYM, "5m", date(2025, 3, 1), date(2025, 3, 31)))
    assert provider == "东方财富" and len(days) == 2
    assert len(calls) == 1 and calls[0][1]["timeout"] == 40
    assert calls[0][0][-4:] == [SYM, "5m", "2025-03-01", "2025-03-31"]


def test_initial_queue_and_first_batch_are_independent_of_other_stock_sources(monkeypatch):
    monkeypatch.setattr(settings, "enable_data_collection", True)
    monkeypatch.setattr(a_share_stocks, "load_stocks", lambda: universe(2))
    monkeypatch.setattr(history, "last_complete_date", lambda: date(2025, 10, 15))
    monkeypatch.setattr("app.services.collector_resources.snapshot", lambda _: {"pressure": False})
    monkeypatch.setattr("app.services.runtime_telemetry.record_collection", lambda *a, **kw: None)
    collection.update_config({"use_watchlists": False, "max_symbols_per_cycle": 1,
                              "sources": {s["id"]: {"enabled": False}
                                          for s in collection.catalog() if s["id"] not in training.SOURCES}})
    training.ensure_enabled()
    collection.update_config({"sources": {"training_5m": {"enabled": False}}})
    async def fetch(symbol, interval, start, end):
        assert interval == "1d"
        return "公开", history.prepare("1d", bars(weekdays(90)))
    monkeypatch.setattr(training, "_fetch", fetch)
    result = asyncio.run(collection.run_cycle())
    assert result["jobs_processed"] == 2
    summary = training.coverage()["items"][0]
    assert summary["symbols"] == 2
    assert summary["completed_symbols"] == summary["total_symbols"] == 2
    assert queue.round_states()["training_daily"]["round_status"] == "complete"
    assert queue.round_states()["training_5m"]["completed_symbols"] == 0


def test_minute_batch_cap_initial_resumed_and_manual_requests(monkeypatch):
    monkeypatch.setattr(settings, "enable_data_collection", True)
    monkeypatch.setattr(a_share_stocks, "load_stocks", lambda: universe(6))
    collection.update_config({"enabled": False, "max_symbols_per_cycle": 10})
    job = collection.enqueue(["training_5m"])["jobs"][0]
    assert len(job["payload"]["symbols"]) == 2
    claimed = queue.claim_job(100)
    queue.checkpoint_symbol(claimed["id"], claimed["payload"]["symbols"][0])
    queue.recover_interrupted()
    resumed = queue.claim_job(100)
    assert queue.pending_job_symbols(resumed["id"]) == claimed["payload"]["symbols"][1:]
    queue.checkpoint_symbol(resumed["id"], resumed["payload"]["symbols"][1])
    queue.finish_job(resumed["id"], {"status": "success"})
    collection._continue_rounds()
    second = queue.claim_job(100)
    assert len(second["payload"]["symbols"]) == 2
    for symbol in second["payload"]["symbols"]:
        queue.checkpoint_symbol(second["id"], symbol)
    queue.finish_job(second["id"], {"status": "success"})
    collection.update_config({"max_symbols_per_cycle": 1})
    collection._continue_rounds()
    third = queue.claim_job(100)
    assert len(third["payload"]["symbols"]) == 1
    queue.checkpoint_symbol(third["id"], third["payload"]["symbols"][0])
    queue.finish_job(third["id"], {"status": "success"})
    collection.update_config({"max_symbols_per_cycle": 20})
    for sym in ["000001", "000002", "000003"]:
        training.request_symbol(sym, "5m")
    processed = []
    async def no_wait(seconds):
        pass
    async def collect_symbol(symbol, *args):
        processed.append(symbol)
    monkeypatch.setattr(training.asyncio, "sleep", no_wait)
    monkeypatch.setattr(training, "_backfill", collect_symbol)
    manual = queue.claim_job(100)
    assert manual["payload"]["training_request"] is True
    asyncio.run(training.collect("training_5m", manual))
    assert processed == ["000001.SZ", "000002.SZ"]


def test_slow_backfill_leaves_next_stock_for_following_job(monkeypatch):
    monkeypatch.setattr(a_share_stocks, "load_stocks", lambda: universe(2))
    collection.update_config({"use_watchlists": False, "job_timeout_seconds": 240})
    collection.enqueue(["training_5m"])
    job = queue.claim_job(100)
    first, second = job["payload"]["symbols"]
    clock = iter((0, 130))
    monkeypatch.setattr(training, "monotonic", lambda: next(clock))

    async def collect_symbol(symbol, *args):
        assert symbol == first

    monkeypatch.setattr(training, "_backfill", collect_symbol)
    result = asyncio.run(training.collect("training_5m", job))
    queue.finish_job(job["id"], result)
    collection._continue_rounds()
    assert queue.claim_job(100)["payload"]["symbols"] == [second]


def test_universe_refresh_failure_still_allows_frozen_watchlist(monkeypatch):
    monkeypatch.setattr(settings, "enable_data_collection", True)
    monkeypatch.setattr(a_share_stocks, "load_stocks", lambda: [])
    def unavailable():
        raise RuntimeError("no network")
    monkeypatch.setattr(a_share_stocks, "fetch_and_save", unavailable)
    collection.update_config({"use_watchlists": False, "symbols": [SYM, OTHER],
                              "sources": {s["id"]: {"enabled": s["id"] == "training_daily"}
                                          for s in collection.catalog()}})
    collection.enqueue(scheduled=True)
    first = queue.claim_job(100)
    result = asyncio.run(training.collect("training_daily", first))
    assert result["error_code"] == "stock_universe_unavailable"
    queue.finish_job(first["id"], result)
    second = collection.enqueue(scheduled=True)["jobs"][0]
    assert second["payload"]["round_id"]
    assert second["payload"]["symbols"] == [SYM, OTHER]


def test_explicit_gap_repair_revisits_older_completed_windows(monkeypatch):
    monkeypatch.setattr(history, "last_complete_date", lambda: date(2025, 10, 15))
    ranges = []

    async def fetch(symbol, interval, start, end):
        ranges.append((start, end))
        return "公开", history.prepare("1d", bars(weekdays(1, "2025-10-10")))

    monkeypatch.setattr(training, "_fetch", fetch)
    history.checkpoint(SYM, "1d", target="2025-10-14", done=True)
    counts = {"records_received": 0, "records_added": 0}
    asyncio.run(training._backfill(SYM, "1d", "", counts))
    history.request(SYM, "1d")
    asyncio.run(training._backfill(SYM, "1d", "", counts))
    assert [start for start, end in ranges] == [date(2025, 10, 4), date(2015, 10, 15)]
    assert history.pending("1d", 1) == []
