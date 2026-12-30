"""Bounded, offline verification of official REST and SDK-style custom gateways."""
import json

import httpx
import pytest

from app.config import settings
from app.security.user_context import current_user_id
from app.services import stock_picker_evidence as evidence, tushare_service as ts
from app.storage import user_credentials_store


@pytest.fixture
def transport(monkeypatch):
    calls = []
    replies = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(ts.httpx, "post", post)
    monkeypatch.setattr(settings, "tushare_data_api_url", "")
    monkeypatch.setattr(settings, "tushare_token", "test-environment")
    return calls, replies


def test_official_https_no_key_reuse_between_accounts(transport):
    calls, replies = transport
    replies.extend([httpx.Response(200, json={"code": 0, "data": {"fields": ["ts_code"], "items": [["600519.SH"]]}}),
                    httpx.Response(200, json={"code": 0, "data": {"fields": ["ts_code"], "items": []}})])
    user_credentials_store.merge_user_credentials(7, {"tushare_token": "test-personal"})
    context = current_user_id.set(7)
    try:
        personal = ts._get_pro()
    finally:
        current_user_id.reset(context)
    platform = ts._get_pro()
    assert personal.daily(ts_code="600519.SH", fields="ts_code").to_dict("records") == [{"ts_code": "600519.SH"}]
    assert platform.top_list(trade_date="20261228").empty
    assert [url for url, _ in calls] == ["https://api.tushare.pro"] * 2
    assert calls[0][1]["json"] == {"api_name": "daily", "params": {"ts_code": "600519.SH"},
                                   "token": "test-personal", "fields": "ts_code"}
    assert calls[1][1]["json"]["token"] == "test-environment"


@pytest.mark.parametrize("response, status", [
    (httpx.Response(404, text="secret"), "not_found"),
    (httpx.Response(307, headers={"Location": "https://third-party.invalid/"}), "gateway"),
    (httpx.Response(403), "denied"),
    (httpx.Response(429), "limited"),
    (httpx.Response(200, json={"code": 40101, "msg": "invalid token secret"}), "credentials"),
    (httpx.Response(200, json={"code": 40203, "msg": "每分钟次数已达上限 secret"}), "limited"),
    (httpx.Response(200, json={"code": 40203, "msg": "积分不足 secret"}), "denied"),
    (httpx.Response(200, json={"code": 40204}), "limited"),
    (httpx.Response(200, json={"code": 0, "data": {"fields": ["trade_date"], "items": [[]]}}), "failed"),
    (httpx.Response(200, text="secret"), "failed"),
    (httpx.ReadTimeout("secret"), "timeout"),
    (httpx.ConnectError("secret"), "network"),
])
def test_provider_errors_do_not_disappear_or_expose_credentials(transport, response, status, monkeypatch):
    calls, replies = transport
    replies.append(response)
    monkeypatch.setattr(settings, "tushare_data_api_url", "https://custom.invalid/dataapi/")
    data, error = ts.fetch_daily_bars("600519.SH")
    assert data == [] and error == ts.ERROR_LABELS[status]
    assert "secret" not in error and "custom.invalid" not in error
    assert len(calls) == 1 and calls[0][0] == "https://custom.invalid/dataapi/daily"
    assert calls[0][1]["follow_redirects"] is False


def test_broken_gateway_stops_batch_but_permission_is_per_dataset(transport):
    calls, replies = transport
    replies.extend([httpx.Response(200, json={"code": 40203, "msg": "权限不足 secret"}),
                    httpx.Response(404, text="secret")])
    token = current_user_id.set(3)
    try:
        result = evidence.refresh(3, "600519.SS", ["daily", "financial", "industry"])
        local = evidence.for_strategy("600519.SS")
    finally:
        current_user_id.reset(token)
    assert result["stop_batch"] and len(calls) == 2
    assert not local["sources"] and len(local["issues"]) == 2
    assert "HTTP 404" in local["issues"][1]
    assert "secret" not in json.dumps([result, local])


@pytest.mark.parametrize("error", ["network", "timeout", "not_found", "limited", "gateway", "failed"])
def test_transient_failures_keep_last_good_observation_with_its_original_age(error):
    from datetime import datetime
    from app.services.market_time import SHANGHAI_TZ
    from app.storage import stock_screener_store as store

    stamp = datetime(2026, 12, 28, 17, tzinfo=SHANGHAI_TZ).timestamp()
    symbol = "600519.SS"
    record = {"status": "ok", "date": "2026-12-28", "rows": [
        {"pe_ttm": 25, "dv_ttm": 4, "pb": 2, "total_mv": 9999}]}
    store.save_evidence(1, symbol, {"daily_basic": record}, stamp)
    store.save_evidence(1, symbol, {"daily_basic": {"status": error}}, stamp+5)
    store.save_evidence(1, symbol, {"daily_basic": {"status": error}}, stamp+10)
    def view(at):
        return evidence.summarize(store.evidence(1, at, symbol)[symbol], at)
    before = view(stamp)
    current = view(stamp+10)
    assert not before["issues"] and before["values"] == current["values"]
    assert current["sources"]["daily_basic"]["revision_id"] == before["sources"]["daily_basic"]["revision_id"]
    assert current["sources"]["daily_basic"]["observed_at"] == stamp
    assert "沿用 2026-12-28" in current["issues"][0]
    assert not store.evidence(2, stamp+10, symbol)
    assert not view(stamp+86400*8)["values"]
    store.save_evidence(1, symbol, {"daily_basic": {"status": "denied"}}, stamp+15)
    store.save_evidence(1, symbol, {"daily_basic": {"status": error}}, stamp+20)
    assert not view(stamp+20)["values"]
    assert view(stamp+10)["values"] == before["values"]


def test_malformed_custom_url_never_routes_to_official(transport, monkeypatch):
    calls, _ = transport
    for raw in ("/", "https://user:key@invalid.test", "https://example.test:bad", "https://example.test?token=secret"):
        monkeypatch.setattr(settings, "tushare_data_api_url", raw)
        rows, error = ts.fetch_daily_bars("600519.SH")
        assert rows == [] and error == ts.ERROR_LABELS["gateway"]
    assert not calls
