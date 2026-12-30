"""Tushare Pro：stock_basic（doc_id=25）、daily（doc_id=27）。"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from functools import partial
from typing import Any
from urllib.parse import urlsplit

import httpx
import pandas as pd

from app.config import settings
from app.services.market_time import SHANGHAI_TZ, market_timestamp

_OFFICIAL_API = "https://api.tushare.pro"
ERROR_LABELS = {
    "gateway": "Tushare 接口地址无效或网关不可用，请检查 TUSHARE_DATA_API_URL",
    "not_found": "Tushare 网关返回 HTTP 404，请检查 TUSHARE_DATA_API_URL",
    "timeout": "Tushare 请求超时",
    "network": "Tushare 网络请求失败",
    "denied": "Tushare 接口权限或积分不足",
    "credentials": "Tushare 凭据或请求参数无效",
    "limited": "Tushare 请求频次或 IP 数量受限",
    "failed": "Tushare 请求失败或响应格式无效",
}


class TushareError(RuntimeError):
    """An allowlisted provider error safe to return to clients."""

    def __init__(self, status: str):
        self.status = status
        super().__init__(ERROR_LABELS[status])


def _error_kind(payload):
    code = str(payload.get("code"))
    msg = str(payload.get("msg", "")).lower()
    if code == "40204" or any(s in msg for s in ("每分钟", "每小时", "每天", "频率", "频次", "分钟最多", "限流")):
        return "limited"
    if code in {"40203", "2002"} or any(s in msg for s in ("权限", "积分", "permission")):
        return "denied"
    if code == "40101" or "token" in msg:
        return "credentials"
    return "failed"


class _Pro:
    """Keep the existing pro.daily(...) API, including SDK-style custom gateways.

    The SDK turns an HTTP 404 into an empty table. Inspect the status before
    constructing a DataFrame so a broken endpoint cannot mimic absent records.
    A custom gateway credential is never retried at another destination.
    """

    def __init__(self, token: str, data_url: str):
        self._token = token
        self._url = data_url.rstrip("/") if data_url else _OFFICIAL_API

    def __getattr__(self, name):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            raise AttributeError(name)
        return partial(self.query, name)

    def query(self, api_name: str, fields: str = "", **params):
        try:
            parts = urlsplit(self._url)
            port = parts.port
        except ValueError:
            raise TushareError("gateway") from None
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or not re.fullmatch(r"[a-z][a-z0-9_]*", api_name)):
            raise TushareError("gateway")
        url = self._url
        if parts.hostname == "api.tushare.pro" and not parts.path and not port:
            url = _OFFICIAL_API
        else:
            # Match the installed Tushare SDK's /dataapi/<name> request format.
            params.setdefault("ts_type_name", self._url)
            url = f"{self._url}/{api_name}"
        try:
            response = httpx.post(url, json={"api_name": api_name, "token": self._token, "params": params, "fields": fields},
                                  timeout=httpx.Timeout(30, connect=8), follow_redirects=False)
        except httpx.TimeoutException:
            raise TushareError("timeout") from None
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            raise TushareError("network") from None
        if not response.is_success:
            category = {401: "credentials", 403: "denied", 404: "not_found", 429: "limited"}
            raise TushareError(category.get(response.status_code, "gateway"))
        try:
            result = response.json()
            if not isinstance(result, dict):
                raise TushareError("failed")
            if str(result.get("code")) != "0":
                raise TushareError(_error_kind(result))
            rows, columns = result["data"]["items"], result["data"]["fields"]
            if not isinstance(columns, list) or not isinstance(rows, list) or not all(isinstance(x, str) for x in columns):
                raise TushareError("failed")
            if any(not isinstance(row, list) or len(row) != len(columns) for row in rows):
                raise TushareError("failed")
            return pd.DataFrame(rows, columns=columns)
        except (KeyError, TypeError, ValueError):
            raise TushareError("failed") from None


def _get_pro():
    token = (settings.effective_tushare_token or "").strip()
    return _Pro(token, (settings.tushare_data_api_url or "").strip()) if token else None


def is_configured() -> bool:
    return bool((settings.effective_tushare_token or "").strip())


def yahoo_symbol_to_ts_code(symbol: str) -> str | None:
    """600519.SS -> 600519.SH；000001.SZ -> 000001.SZ；920xxx.BJ -> 920xxx.BJ。"""
    s = (symbol or "").strip().upper()
    if "." not in s:
        return None
    code, suf = s.rsplit(".", 1)
    code = code.zfill(6)
    if not code.isdigit():
        return None
    if suf == "SS":
        return f"{code}.SH"
    if suf == "SZ":
        return f"{code}.SZ"
    if suf == "BJ":
        return f"{code}.BJ"
    return None


def _cell(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if hasattr(v, "item"):
        try:
            return v.item()
        except Exception:  # noqa: BLE001
            return str(v)
    return v


def _row_to_json(row: pd.Series) -> dict[str, Any]:
    return {str(k): _cell(v) for k, v in row.items()}


def fetch_stock_basic(ts_code: str) -> tuple[dict[str, Any] | None, str | None]:
    pro = _get_pro()
    if not pro:
        return None, "未配置 TUSHARE_TOKEN"
    try:
        df = pro.stock_basic(ts_code=ts_code, list_status="L")
        if df is None or df.empty:
            df = pro.stock_basic(ts_code=ts_code)
        if df is None or df.empty:
            return None, "stock_basic 无返回"
        return _row_to_json(df.iloc[0]), None
    except Exception as e:  # noqa: BLE001
        return None, str(e) if isinstance(e, TushareError) else ERROR_LABELS["failed"]


def fetch_daily_bars(ts_code: str, max_rows: int = 60) -> tuple[list[dict[str, Any]], str | None]:
    pro = _get_pro()
    if not pro:
        return [], "未配置 TUSHARE_TOKEN"
    end = datetime.now(SHANGHAI_TZ).strftime("%Y%m%d")
    start = (datetime.now(SHANGHAI_TZ) - timedelta(days=max(400, int(max_rows * 1.65)))).strftime("%Y%m%d")
    try:
        df = pro.daily(ts_code=ts_code, start_date=start, end_date=end)
        if df is None or df.empty:
            return [], None
        df = df.sort_values("trade_date", ascending=False).head(max_rows)
        out: list[dict[str, Any]] = []
        for _, row in df.iterrows():
            out.append(_row_to_json(row))
        return out, None
    except Exception as e:  # noqa: BLE001
        return [], str(e) if isinstance(e, TushareError) else ERROR_LABELS["failed"]


def fetch_kline_bundle(yahoo_symbol: str, range_param: str = "1y", interval: str = "1d") -> dict[str, Any]:
    """把 Tushare Pro daily 标准化为本系统 K 线格式，仅用于公开源失败后的日线兜底。"""
    if interval not in {"1d", "daily", "day"}:
        raise ValueError("Tushare 兜底当前仅支持日线")
    code = yahoo_symbol_to_ts_code(yahoo_symbol)
    if not code:
        raise ValueError("无法转换为 Tushare 股票代码")
    rows_by_range = {"3mo": 80, "6mo": 150, "1y": 280, "2y": 550, "5y": 1300, "10y": 2600, "max": 5000}
    max_rows = rows_by_range.get(range_param, 550)
    bars, err = fetch_daily_bars(code, max_rows=max_rows)
    if err:
        raise RuntimeError(err)
    if not bars:
        raise ValueError("Tushare daily 无返回")
    candles = []
    for row in reversed(bars):
        date_text = str(row.get("trade_date") or "")
        if len(date_text) != 8:
            continue
        ts = market_timestamp(datetime.strptime(date_text, "%Y%m%d"))
        candles.append({"t": ts, "o": _cell(row.get("open")), "h": _cell(row.get("high")), "l": _cell(row.get("low")), "c": _cell(row.get("close")), "v": _cell(row.get("vol")), "amount": _cell(row.get("amount"))})
    if len(candles) < 2:
        raise ValueError("Tushare 可用 K 线不足")
    return {"symbol": yahoo_symbol.upper(), "interval": "1d", "range": range_param, "candles": candles,
            "kline_source": "tushare_pro_fallback", "data_as_of": candles[-1]["t"]}


def fetch_and_pack_for_yahoo_symbol(yahoo_sym: str) -> tuple[dict[str, Any] | None, str | None]:
    """拉取 basic + 日线，写入 profile_store 用的结构。"""
    ts_code = yahoo_symbol_to_ts_code(yahoo_sym)
    if not ts_code:
        return None, "无法解析 Tushare ts_code（需形如 600519.SS）"

    basic, err_b = fetch_stock_basic(ts_code)
    bars, err_d = fetch_daily_bars(ts_code, max_rows=60)

    errs = [x for x in (err_b, err_d) if x]
    err_msg = "；".join(errs) if errs else None
    if basic is None and not bars:
        return None, err_msg or "无数据"

    payload: dict[str, Any] = {
        "ts_code": ts_code,
        "basic": basic,
        "daily_bars": bars,
        "daily_recent": bars[:5] if bars else [],
    }
    return payload, err_msg
