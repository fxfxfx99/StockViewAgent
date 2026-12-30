"""Local-only, deterministic screens. Refreshing sources and running a model are separate actions."""
from __future__ import annotations

import logging
import operator
import re
import sqlite3
import time
from datetime import datetime, timedelta
from typing import Literal

from pydantic import Field, FiniteFloat, model_validator

from app.config import settings
from app.schemas.tracking import StrictModel, canonical_symbol
from app.services import stock_picker_evidence as evidence
from app.services.local_prices import halted
from app.services.market_time import SHANGHAI_TZ, market_date
from app.services.stock_picker_evidence import number
from app.storage import kline_bundle_cache, market_history_cache, stock_screener_store as store, watchlist_store

logger = logging.getLogger(__name__)


def _field(label, group, unit="", binary=False):
    return {"label": label, "group": group, "unit": unit, "binary": binary}


FIELDS = {
    "profitable_3y": _field("连续三年归母净利润为正", "基本面", binary=True),
    "cashflow": _field("经营现金流净额", "基本面", "元"),
    "roe": _field("净资产收益率", "基本面", "%"),
    "revenue_yoy": _field("营收同比", "基本面", "%"),
    "profit_yoy": _field("归母净利润同比", "基本面", "%"),
    "payout": _field("年报对应已实施派息率", "基本面", "%"),
    "dv_ttm": _field("股息率 TTM", "估值", "%"),
    "pe_ttm": _field("市盈率 TTM", "估值", "倍"),
    "pb": _field("市净率", "估值", "倍"),
    "market_cap": _field("总市值", "估值", "元"),
    "cross_ma20": _field("近五日上穿且仍在 MA20 上方", "技术", binary=True),
    "above_ma20": _field("收盘站上 MA20", "技术", binary=True),
    "change_5d": _field("5 日涨跌幅", "技术", "%"),
    "change_20d": _field("20 日涨跌幅", "技术", "%"),
    "industry_relative": _field("申万一级行业 20 日超沪深 300", "技术", "个百分点"),
    "flow_5d": _field("主力 5 日净流入", "资金", "元"),
    "industry_rank": _field("同名行业资金排名", "资金", "名"),
    "industry_positive_days": _field("同名行业近 5 日净流入天数", "资金", "天"),
    "fund_count": _field("披露持股基金数", "资金", "只"),
    "fund_change": _field("可比公募季度持股变化", "资金", "股"),
    "lhb_event": _field("近期有龙虎榜披露", "事件", binary=True),
    "lhb_net": _field("龙虎榜净买入额", "事件", "元"),
}
OPS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt, "=": operator.eq}
CACHE_NAME = re.compile(r"^(\d{6}\.(?:SS|SZ|BJ))_([a-z0-9]+)_1d\.json$")


class Condition(StrictModel):
    field: str
    op: Literal[">=", ">", "<=", "<", "="]
    value: FiniteFloat

    @model_validator(mode="after")
    def valid_condition(self):
        if self.field not in FIELDS:
            raise ValueError("未知筛选字段")
        if FIELDS[self.field]["binary"] and (self.op != "=" or self.value not in (0, 1)):
            raise ValueError("是非条件仅支持等于 0 或 1")
        return self


class Definition(StrictModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"\S")
    pool: Literal["watchlist", "local"] = "watchlist"
    conditions: list[Condition] = Field(min_length=1, max_length=20)
    mode: Literal["all", "any"] = "all"
    scheduled: bool = False

    @model_validator(mode="after")
    def unique_conditions(self):
        keys = {(c.field, c.op, c.value) for c in self.conditions}
        if len(keys) != len(self.conditions):
            raise ValueError("请合并完全相同的筛选条件")
        return self


def _files():
    result = {}
    for path in (settings.data_dir / "kline_bundle_cache").glob("*_1d.json"):
        matched = CACHE_NAME.fullmatch(path.name)
        if matched and not path.is_symlink() and path.is_file():
            result.setdefault(matched[1], []).append(matched[2])
    return result


def _watchlist(uid):
    out = []
    for symbol in watchlist_store.load_symbols(uid):
        try:
            out.append(canonical_symbol(symbol))
        except ValueError:
            continue
    return list(dict.fromkeys(out))


def describe(uid):
    return {"items": store.screens(uid), "watchlist": _watchlist(uid), "local_count": len(_files()),
            "fields": FIELDS, "groups": evidence.GROUPS}


def _bars(symbol, windows, cutoff):
    best, metrics = {}, {}
    today = market_date(cutoff)
    for window in windows:
        entry = kline_bundle_cache.load_bundle(symbol, window, "1d")
        if not entry or not isinstance(entry["payload"], dict):
            continue
        try:
            bundle = entry["payload"]
            if (bundle.get("interval_effective", bundle.get("interval", "1d")) != "1d"
                    or bundle.get("symbol", symbol) != symbol or bundle.get("synthetic") or bundle.get("example_only")):
                continue
            saved = datetime.fromisoformat(entry["saved_at"])
            if saved.tzinfo is None or saved.timestamp() > cutoff:
                continue
            saved = saved.astimezone(SHANGHAI_TZ)
            prices = {}
            basis = bundle.get("price_basis") or bundle.get("adjustment") or bundle.get("adjust")
            for bar in (bundle.get("candles") or [])[-90:]:
                stamp = market_date(float(bar["t"]))
                if (stamp.weekday() >= 5 or stamp > today or stamp > saved.date()
                        or stamp == saved.date() and saved.hour < 15):
                    continue
                row_basis = bar.get("price_basis") or bar.get("adjustment") or bar.get("adjust") or basis
                if (stamp.isoformat() in prices or bar.get("synthetic") or bar.get("example_only")
                        or basis and basis != row_basis):
                    raise ValueError("inconsistent daily data")
                basis = row_basis
                if halted(bar):
                    continue
                close = number(bar.get("c"))
                if close is None or not 0.0001 <= close <= 10_000_000:
                    prices.clear()
                    continue
                prices[stamp.isoformat()] = close
            if prices and (max(prices), len(prices)) > (max(best, default=""), len(best)):
                best = prices
                metrics = entry["payload"].get("metrics") or {}
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
            continue
    return dict(sorted(best.items())), metrics if isinstance(metrics, dict) else {}


def _market_values(symbol, bars, metrics, cutoff, include_flow):
    values = {}
    if not bars or (market_date(cutoff) - datetime.fromisoformat(max(bars)).date()).days > 7:
        return values
    prices = list(bars.values())
    for n in (5, 20):
        if len(prices) > n:
            values[f"change_{n}d"] = (prices[-1] / prices[-1-n] - 1) * 100
    if len(prices) >= 20:
        above = [prices[i] > sum(prices[i-19:i+1]) / 20 for i in range(max(19, len(prices)-6), len(prices))]
        values["above_ma20"] = int(above[-1])
        if len(above) == 6:
            values["cross_ma20"] = int(above[-1] and not all(above))
    for key, name in (("pe_ttm", "pe_ttm"), ("pb", "pb"), ("total_market_cap_yuan", "market_cap")):
        if number(metrics.get(key)) is not None:
            values[name] = number(metrics[key])
    if include_flow and len(prices) >= 5:
        cache = market_history_cache.load_series("stock_capital_flow", symbol) or {}
        series = {evidence.day(r.get("trade_date") or r.get("date")): number(r.get("main_net_inflow"))
                  for r in cache.get("items", []) if isinstance(r, dict)}
        amounts = [series.get(d) for d in list(bars)[-5:]]
        if None not in amounts:
            values["flow_5d"] = sum(amounts)
    return values


def classify(definition, values):
    results, reasons = [], []
    for condition in definition["conditions"]:
        field, op, target = condition["field"], condition["op"], condition["value"]
        meta = FIELDS[field]
        actual = number(values.get(field))
        if actual is None:
            results.append(None)
            reasons.append(meta["label"] + " · 缺数据")
            continue
        passed = OPS[op](actual, target)
        results.append(passed)
        if meta["binary"]:
            reason = f"{meta['label']} · {'是' if actual else '否'}"
        else:
            reason = f"{meta['label']} {actual:,.4f}".rstrip("0").rstrip(".") + f"{meta['unit']}（条件 {op} {target:g}）"
        reasons.append(reason + (" ✓" if passed else " ✗"))
    if definition["mode"] == "any":
        status = "selected" if True in results else "missing" if None in results else "excluded"
    else:
        status = "excluded" if False in results else "missing" if None in results else "selected"
    return status, reasons


def scan(uid: int, screen: dict, *, scheduled_day=None, cutoff=None):
    cutoff = time.time() if cutoff is None else cutoff
    definition = screen["definition"]
    files = _files()
    symbols = _watchlist(uid) if definition["pool"] == "watchlist" else sorted(files)
    snapshots = store.evidence(uid, cutoff)
    fields = {c["field"] for c in definition["conditions"]}
    rows = []
    for symbol in symbols:
        bars, metrics = _bars(symbol, files.get(symbol, []), cutoff)
        values = _market_values(symbol, bars, metrics, cutoff, "flow_5d" in fields)
        facts = evidence.summarize(snapshots.get(symbol, {}), cutoff)
        values.update(facts["values"])
        selected = {k: values[k] for k in fields if k in values and number(values[k]) is not None}
        status, reasons = classify(definition, selected)
        source_dates = {k: {"date": v["date"], "revision_id": v["revision_id"]} for k, v in facts["sources"].items()}
        rows.append({"symbol": symbol, "name": metrics.get("name") or symbol, "status": status,
                     "reasons": reasons, "values": selected, "data_as_of": max(bars, default=None),
                     "sources": source_dates, "issues": facts["issues"]})
    return store.record(uid, screen, {"rows": rows, "created_at": cutoff, "scheduled_day": scheduled_day})


def run_due(now=None):
    now = (now or datetime.now(SHANGHAI_TZ)).astimezone(SHANGHAI_TZ)
    # A morning restart can still complete the preceding weekday's scheduled scan.
    if (now.hour, now.minute) < (21, 30):
        target = now.date() - timedelta(days=1)
    else:
        target = now.date()
    while target.weekday() > 4:
        target -= timedelta(days=1)
    completed = 0
    for uid, screen in store.pending(target.isoformat()):
        if screen["updated_at"] > datetime.combine(target, datetime.min.time(), SHANGHAI_TZ).replace(hour=21, minute=30).timestamp():
            continue
        try:
            scan(uid, screen, scheduled_day=target.isoformat(), cutoff=now.timestamp())
            completed += 1
        except sqlite3.IntegrityError:
            continue  # another worker has already committed the same scheduled day
        except Exception:
            logger.exception("Scheduled screen failed for %s", screen["id"])
    return completed
