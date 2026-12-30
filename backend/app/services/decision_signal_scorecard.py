"""Forward observations of user-saved, individual rule opinions.

The immutable first thesis event is the evidence. Never regenerate the view,
infer a direction from notes, or mix these observations with aggregate signals.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date
import json
import math

from app.services.local_prices import halted as _halted, load_daily_series as _local_series, session_time as _timestamp
from app.services.market_time import market_date
from app.storage import tracking_store

HORIZONS = (5, 10, 20, 60, 120)
ENGINE = "saved-opinion-v1"


def _strategies():
    from app.services.transaction_agent_service import STRATEGIES
    return {s["id"]: s for s in STRATEGIES}


def capture(conn, user_id, thesis):
    """Called only on initial save, inside the tracking transaction."""
    refs = [ref for ref in thesis["evidence_refs"] if ref["kind"] == "strategy"]
    if not user_id or len(refs) != 1:
        return
    snapshot = refs[0].get("snapshot") or {}
    sid, direction = snapshot.get("strategy_id"), snapshot.get("direction")
    if not isinstance(sid, str) or sid != refs[0]["id"] or snapshot.get("symbol") != thesis["symbol"]:
        return
    profile = _strategies().get(sid)
    if not profile or direction not in ("bullish", "bearish", "neutral"):
        return
    created = thesis["created_at"]
    day = market_date(created)
    source = snapshot.get("source")
    if not isinstance(source, dict) or source.get("mode") != "rule_based_data_aligned":
        return
    if source.get("data_as_of"):
        try:
            observed = date.fromisoformat(str(source["data_as_of"])[:10])
        except ValueError:
            return
        if observed > day:
            return
        day = observed
    excluded = "historical" if snapshot.get("as_of") else "neutral" if direction == "neutral" else None
    if not excluded and conn.execute("""
        SELECT 1 FROM saved_strategy_signals
        WHERE user_id=? AND symbol=? AND strategy_id=? AND data_day=? AND excluded IS NULL
    """, (user_id, thesis["symbol"], sid, day.isoformat())).fetchone():
        excluded = "duplicate"
    versions = {key: str(snapshot[key])[:150] for key in ("knowledge_version", "rag_config_version", "model_version")
                if isinstance(snapshot.get(key), (str, int))}
    conn.execute("""
        INSERT INTO saved_strategy_signals
        (user_id, thesis_id, symbol, strategy_id, created_at, data_day, direction, horizon_max, versions, excluded)
        VALUES (?,?,?,?,?,?,?,?,?,?)
    """, (user_id, thesis["id"], thesis["symbol"], sid, created, day.isoformat(), direction,
          120 if "个月" in profile["timeframe"] else 20, json.dumps(versions), excluded))


def _positive(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < math.inf


def _benchmark(result, benchmark):
    rows, meta = benchmark
    start = rows.get(date.fromisoformat(result["start_date"]), {}).get("o")
    end = rows.get(date.fromisoformat(result["end_date"]), {}).get("c")
    if _positive(start) and _positive(end) and math.isfinite((end / start - 1) * 100):
        change = (end / start - 1) * 100
        # Use the frozen prices even if the benchmark only becomes available
        # later. The displayed stock return has already been rounded.
        stock_change = (result["end_price"] / result["base_price"] - 1) * 100
        result.update(benchmark_return_pct=round(change, 4),
                      excess_return_pct=round(stock_change - change, 4),
                      benchmark=meta, benchmark_open=start, benchmark_close=end)
    return result


def _observe(signal, days, calendar, stock, benchmark, now):
    rows, meta = stock
    created = signal["created_at"]
    def missing(reason):
        return {"status": "unavailable", "reason": reason}

    if signal["direction"] not in ("bullish", "bearish"):
        return missing("没有明确方向")
    if days < 1:
        return missing("观察期无效")
    pending = {"status": "pending", "reason": "尚未积累足够的已收盘交易日"}
    if not calendar or calendar[0] > market_date(created):
        return missing("本地指数日线未覆盖保存日，无法确认起点")
    saved_day = market_date(created)
    if (market_date(now) - calendar[-1]).days > 7:
        pending = missing("本地指数日线已超过 7 天未更新，无法确认观察期")
    pos = bisect_left(calendar, saved_day)
    if pos < len(calendar) and _timestamp(calendar[pos], 9, 30) <= created:
        pos += 1
    future = calendar[pos:]
    if not future:
        return pending
    if not rows:
        return missing("缺少同一复权口径的本地日线")
    # Do not silently advance a window past a hole in either calendar.
    start_index = 0
    for day in future:
        if day not in rows:
            return missing(f"{day} 缺少个股日线，无法确认下一次开盘")
        if not _halted(rows[day]):
            break
        start_index += 1
    interval = future[start_index:start_index + days]
    if len(interval) < days:
        return pending
    start, end = interval[0], interval[-1]
    if any(d not in rows for d in interval):
        return missing("个股日线不连续，等待补齐")
    known = set(future[:start_index + days])
    if any(saved_day <= d <= end and d not in known and _timestamp(d, 9, 30) > created for d in rows):
        return missing("个股与指数交易日期不一致")
    opening, close = rows[start].get("o"), rows[end].get("c")
    if not _positive(opening) or not _positive(close) or _halted(rows[end]):
        return missing("起止日停牌或价格无效")
    change = (close / opening - 1) * 100
    if not math.isfinite(change):
        return missing("起止日涨跌幅无效")
    sign = 1 if signal["direction"] == "bullish" else -1
    return _benchmark({
        "status": "evaluated", "engine_version": ENGINE, "evaluated_at": now, "source": meta,
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "base_price": opening, "end_price": close, "return_pct": round(change, 4),
        "direction_correct": change * sign > 0,
        "benchmark_return_pct": None, "excess_return_pct": None,
    }, benchmark)


def refresh(user_id, now, limit=500):
    """Use the existing bounded local watch-review job, including manual runs."""
    with tracking_store.connection() as conn:
        signals = conn.execute("""
            SELECT thesis_id, symbol, created_at, direction, horizon_max, outcomes, checked_at
            FROM saved_strategy_signals
            WHERE user_id=? AND excluded IS NULL AND complete=0
            ORDER BY checked_at, created_at LIMIT ?
        """, (user_id, limit)).fetchall()
    if not signals:
        return 0
    benchmark = _local_series(("INDEX_HS300", "GLOBAL_DAILY_HS300"), now, index=True)
    index, _ = _local_series(("INDEX_SH_COMP", "GLOBAL_DAILY_SH_COMP"), now, index=True)
    calendar = sorted(set(index) | set(benchmark[0]))
    grouped = defaultdict(list)
    for signal in signals:
        grouped[signal["symbol"]].append(signal)
    updates = []
    for symbol, entries in grouped.items():
        stock = _local_series((symbol,), now)
        for signal in entries:
            outcomes = json.loads(signal["outcomes"])
            for days in HORIZONS:
                if days > signal["horizon_max"]:
                    continue
                key = str(days)
                old = outcomes.get(key, {})
                if old.get("status") == "evaluated":
                    if old["excess_return_pct"] is None:
                        _benchmark(old, benchmark)
                    continue
                outcomes[key] = _observe(signal, days, calendar, stock, benchmark, now)
            complete = all(item.get("excess_return_pct") is not None for item in outcomes.values())
            updates.append((json.dumps(outcomes, ensure_ascii=False, allow_nan=False), now, int(complete),
                            user_id, signal["thesis_id"], signal["checked_at"]))
    with tracking_store.connection() as conn:
        # A slower concurrent scan cannot replace results already frozen by the winner.
        conn.executemany("""
            UPDATE saved_strategy_signals SET outcomes=?, checked_at=?, complete=?
            WHERE user_id=? AND thesis_id=? AND checked_at IS ?
        """, updates)
    return len(updates)


def report(user_id, *, strategy_id=None, horizon_days=20, page=1, limit=10):
    if horizon_days not in HORIZONS:
        raise ValueError("观察期须为 5、10、20、60 或 120 个交易日")
    # Read one horizon per record and paginate the evidence separately from totals.
    with tracking_store.connection() as conn:
        rows = conn.execute("""
            SELECT thesis_id, symbol, strategy_id, created_at, direction, versions, data_day, checked_at,
                   excluded, horizon_max, json_extract(outcomes, ?) AS result
            FROM saved_strategy_signals WHERE user_id=?
            ORDER BY created_at DESC, thesis_id
        """, (f'$."{horizon_days}"', user_id)).fetchall()
    strategies = _strategies()
    options = sorted({row["strategy_id"] for row in rows})
    excluded = Counter()
    items = []
    total = evaluated = pending = hits = paired = 0
    returns = excess = 0.0
    offset = (page - 1) * limit
    for row in rows:
        if strategy_id and row["strategy_id"] != strategy_id:
            continue
        if row["excluded"]:
            excluded[row["excluded"]] += 1
            continue
        if row["horizon_max"] < horizon_days:
            excluded["shorter"] += 1
            continue
        result = json.loads(row["result"]) if row["result"] else {"status": "pending", "reason": "等待首次检查"}
        if result["status"] == "evaluated":
            evaluated += 1
            hits += int(result["direction_correct"])
            returns += result["return_pct"]
            if result["excess_return_pct"] is not None:
                paired += 1
                excess += result["excess_return_pct"]
        elif result["status"] == "pending":
            pending += 1
        if offset <= total < offset + limit:
            sid = row["strategy_id"]
            items.append({**{k: row[k] for k in ("thesis_id", "symbol", "strategy_id", "direction", "data_day", "created_at", "checked_at")},
                          "strategy": strategies.get(sid, {}).get("name", sid), "versions": json.loads(row["versions"]),
                          "outcome": result})
        total += 1
    return {
        "horizon_days": horizon_days, "page": page, "limit": limit, "total": total, "items": items,
        "strategies": [{"id": sid, "name": strategies.get(sid, {}).get("name", sid)} for sid in options],
        "excluded": dict(excluded), "evaluated": evaluated, "pending": pending, "unavailable": total - evaluated - pending,
        "hits": hits, "hit_rate_pct": round(hits / evaluated * 100, 2) if evaluated else None,
        "mean_return_pct": round(returns / evaluated, 4) if evaluated else None,
        "benchmark_count": paired, "mean_excess_pct": round(excess / paired, 4) if paired else None,
    }
