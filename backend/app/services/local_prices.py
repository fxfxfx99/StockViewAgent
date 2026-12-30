"""Read completed sessions from one coherent local daily bundle per instrument."""
from datetime import datetime, time
from math import isfinite

from app.services.market_time import SHANGHAI_TZ, market_date
from app.storage import kline_bundle_cache


def _basis(row, default):
    tag = row.get("price_basis") or row.get("adjustment") or row.get("adjust") or default
    if tag in ("forward_adjusted", "前复权"):
        tag = "qfq"
    if tag in ("backward_adjusted", "后复权"):
        tag = "hfq"
    if tag in ("unadjusted", "不复权"):
        tag = "raw"
    if str(row.get("adjustflag")) == "3" and tag and tag != "raw":
        raise ValueError("conflicting adjustment flag")
    if tag and tag not in ("raw", "qfq", "hfq"):
        raise ValueError("unknown adjustment")
    return tag


def session_time(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), SHANGHAI_TZ).timestamp()


def load_daily_series(keys, now, *, index=False, allow_raw=False):
    """Choose one cache, never stitch differently adjusted prices across files."""
    best = None
    for key in keys:
        for window in ("1y", "2y", "5y", "6mo", "3mo", "max"):
            try:
                entry = kline_bundle_cache.load_bundle(key, window, "1d")
                if not entry:
                    continue
                saved = datetime.fromisoformat(entry["saved_at"])
                if saved.tzinfo is None or saved.timestamp() > now:
                    continue
                cutoff = saved.timestamp()
                bundle = entry["payload"]
                if (bundle.get("interval_effective", bundle.get("interval", "1d")) != "1d"
                        or bundle.get("synthetic") or bundle.get("example_only")):
                    continue
                if not index and bundle.get("symbol", key) != key:
                    continue
                index_key = key.removeprefix("INDEX_").removeprefix("GLOBAL_DAILY_")
                if index and bundle.get("index_key", index_key) != index_key:
                    continue
                provider = str(bundle.get("kline_source") or "unknown")
                # The two built-in daily adapters explicitly request fqt=1 / qfqday.
                implied = "qfq" if provider in ("eastmoney", "tencent_fallback", "tencent") else None
                if provider in ("baostock_fallback", "tushare_pro_fallback", "pytdx_fallback"):
                    implied = "raw"
                basis = _basis(bundle, implied)
                rows = {}
                for bar in bundle["candles"]:
                    day = market_date(float(bar["t"]))
                    if day.weekday() >= 5 or session_time(day, 15) > cutoff:
                        continue
                    if day in rows or bar.get("synthetic") or bar.get("example_only"):
                        raise ValueError("ambiguous or example bar")
                    if not index:
                        row_basis = _basis(bar, basis)
                        if not row_basis or (row_basis == "raw" and not allow_raw):
                            raise ValueError("missing adjusted prices")
                        if basis and basis != row_basis:
                            raise ValueError("mixed adjustments")
                        basis = row_basis
                    rows[day] = bar
                if rows and (best is None or (max(rows), len(rows), cutoff) > best[:3]):
                    best = (max(rows), len(rows), cutoff, rows, {
                        "source": provider, "basis": "index" if index else basis,
                        "saved_at": entry["saved_at"], "cache_key": f"{key}_{window}_1d",
                    })
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
    return (best[3], best[4]) if best else ({}, {})


def halted(row):
    return row.get("suspended") is True or row.get("tradable") is False or row.get("v") == 0


def local_daily(symbol):
    rows, info = load_daily_series((symbol,), datetime.now(SHANGHAI_TZ).timestamp(), allow_raw=True)
    days = {}
    for day in sorted(rows, reverse=True):
        row = rows[day]
        close = row.get("c")
        if (not halted(row) and type(close) in (int, float)
                and 0.0001 <= close <= 10_000_000 and isfinite(close)):
            days[day.isoformat()] = close
            if len(days) == 121:
                break
    return {"source": info.get("source"), "adjustment": info.get("basis"), "days": days,
            "as_of": next(iter(days), None)}
