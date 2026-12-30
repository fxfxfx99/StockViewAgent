"""Build and sample an offline training library via the public collection worker."""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import time
from time import monotonic

import httpx

from app.config import settings
from app.services import a_share_stocks, data_collection, eastmoney_market, kline_baostock, kline_replay
from app.services.market_time import market_date
from app.storage import data_collection_store as queue, training_history_store as history
from app.storage.platform_store import kline_sdk_enabled

SOURCES = {"training_daily": "1d", "training_5m": "5m"}
_ONE_DAY = timedelta(days=1)


def _symbol(value):
    raw = str(value).upper().strip().replace(".SH", ".SS")
    if not re.fullmatch(r"(?:[03648]\d|92)\d{4}(?:\.(?:SS|SZ|BJ))?", raw):
        raise ValueError("请填写有效的 A 股代码")
    code = raw[:6]
    suffix = ".SS" if code.startswith("6") else ".SZ" if code[0] in "03" else ".BJ"
    if len(raw) > 6 and not raw.endswith(suffix):
        raise ValueError("股票代码与交易所不符")
    return code + suffix


def sample(interval, days, symbol=None, start_date=None):
    if interval not in history.INTERVALS:
        raise ValueError("仅支持日线或 5 分钟训练")
    if start_date is not None:
        try:
            if date.fromisoformat(start_date).isoformat() != start_date:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("起点日期格式应为 YYYY-MM-DD") from None
    return history.draw(interval, days, _symbol(symbol) if symbol is not None else None, start_date)


def coverage(symbol=None):
    """Small local summary. Polling does not enqueue work or contact providers."""
    items = history.stats(_symbol(symbol) if symbol else None)
    rounds = {}
    if (settings.data_dir / "data_center.sqlite3").is_file():
        config = data_collection.get_config()
        states = queue.source_states()
        if not symbol:
            rounds = queue.round_states()
        with queue.connection() as db:
            active = dict(db.execute("""SELECT source_id,status FROM dc_jobs
                WHERE status IN ('queued','running') AND source_id IN (?,?)""", tuple(SOURCES)))
    else:
        config, active, states = data_collection.default_config(), {}, {}
    for item, sid in zip(items, SOURCES, strict=True):
        state = states.get(sid, {})
        if sid in rounds:
            item.update({key: rounds[sid][key] for key in ("total_symbols", "completed_symbols")})
        item.update(source_id=sid, enabled=bool(settings.enable_data_collection and config["enabled"]
                                                and config["sources"][sid]["enabled"]),
                    status=active.get(sid, state.get("status", "idle")), error_code=state.get("error_code"),
                    retry_at=state.get("retry_at"), last_success_at=state.get("last_success_at"))
    size = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            size += history.path().with_name(history.path().name + suffix).stat().st_size
        except FileNotFoundError:
            pass
    return {"enabled": any(row["enabled"] for row in items), "running": bool(active),
            "items": items, "size_bytes": size}


def _seed_public_history():
    # Import only explicitly raw public market fields. Never copy account metadata,
    # paid-provider data, valuations, papers or current quote snapshots.
    directory = settings.data_dir / "kline_bundle_cache"
    floor = _floor("1d", history.last_complete_date())
    for path in sorted(directory.glob("REPLAY_*_1d.json"))[:10]:
        try:
            if path.is_symlink() or path.stat().st_size > 12 * 1024 * 1024:
                continue
            data = json.loads(path.read_text(encoding="utf8"))["payload"]
            if (data.get("source") not in {"东方财富历史日线", "Baostock 历史日线"}
                    or data.get("interval") != "1d" or data.get("price_basis") != "raw"
                    or data.get("volume_unit") != "shares"):
                continue
            symbol = _symbol(data["symbol"])
            candles = [bar for bar in data["candles"] if market_date(bar["t"]) >= floor]
            history.save_bars(symbol, "1d", candles, source=data["source"], name=data.get("name") or "")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue


def ensure_enabled():
    """First admin visit opts in once. A later source/global pause remains authoritative."""
    with queue.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        first = db.execute("INSERT OR IGNORE INTO dc_settings VALUES('training_initialized','true')").rowcount
        if first:
            saved = db.execute("SELECT payload FROM dc_settings WHERE key='config'").fetchone()
            config = data_collection._merged_config(json.loads(saved[0]) if saved else {})
            for sid in SOURCES:
                config["sources"][sid]["enabled"] = True
            db.execute("INSERT OR REPLACE INTO dc_settings VALUES('config',?)", (queue.canonical(config),))
    if first and settings.enable_data_collection and config["enabled"]:
        _seed_public_history()
        # Separate enqueue times let the small daily backfill run before the
        # much longer minute batch, even on a single-worker installation.
        for sid in SOURCES:
            data_collection.enqueue([sid], scheduled=True)
    return coverage()


def request_symbol(symbol, interval):
    symbol = _symbol(symbol)
    sid = next((sid for sid, value in SOURCES.items() if value == interval), None)
    if not sid:
        raise ValueError("仅支持日线或 5 分钟训练")
    if not settings.enable_data_collection:
        raise ValueError("后台采集服务未启用")
    history.request(symbol, interval)
    job = queue.enqueue(sid, {"training_request": True}, minimum_interval=0)
    return {"status": job["status"], "source_id": sid, "symbol": symbol, "interval": interval}


def resume_requests():
    # A request may arrive after a worker has already frozen its batch. Preserve
    # it across restarts and do not turn a scheduled round into a manual one.
    if history.path().is_file():
        for sid, interval in SOURCES.items():
            if history.pending(interval, 1):
                queue.enqueue(sid, {"training_request": True}, minimum_interval=0)


def _universe():
    # Old versions of the stock catalogue assigned the SS suffix to Beijing's
    # 92xxxx codes. Re-derive the exchange from the six digit code locally.
    names = {}
    for stock in a_share_stocks.load_stocks():
        try:
            symbol = _symbol(stock.get("code") or stock["symbol"][:6])
        except (ValueError, KeyError, TypeError):
            continue
        names[symbol] = stock.get("name") or ""
    return names


def pool(base):
    """Both intervals use the same daily lottery, preferring unvisited tickers."""
    today = market_date(time.time()).isoformat()
    base = [_symbol(item[:6]) for item in base if re.match(r"(?:[03648]\d|92)\d{4}", item)]
    saved = queue.get_state("training_lottery", {})
    if saved.get("day") == today:
        return list(dict.fromkeys([*base, *saved["symbols"]]))
    candidates = set(_universe())
    if not candidates:
        if queue.get_state("training_universe_failed") == today:
            return list(dict.fromkeys(base))
        return []
    attempted = history.attempted()
    choices = sorted(candidates.difference(base))
    random.Random(today).shuffle(choices)
    choices.sort(key=lambda sym: market_date(attempted.get(sym) or 0))
    chosen = choices[:30]
    queue.set_state("training_lottery", {"day": today, "symbols": chosen})
    return list(dict.fromkeys([*base, *chosen]))


def _floor(interval, end):
    years = 10 if interval == "1d" else 2
    try:
        return end.replace(year=end.year - years)
    except ValueError:
        return end.replace(year=end.year - years, day=28)


async def _eastmoney(symbol, interval, start, end):
    if interval == "1d":
        return (await kline_replay._eastmoney_history(symbol, start, end))["candles"]
    params = {"secid": eastmoney_market.yahoo_symbol_to_secid(symbol), "ut": eastmoney_market.UT,
              "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
              "klt": "5", "fqt": "0", "beg": start.strftime("%Y%m%d"), "end": end.strftime("%Y%m%d"), "lmt": "5000"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=5), headers=eastmoney_market._EM_HEADERS) as client:
        response = await eastmoney_market._get_with_retry(client, eastmoney_market.KLINE_URL, params, attempts=1)
    data = response.json().get("data") or {}
    if data.get("code") and data["code"] != symbol[:6]:
        raise ValueError("返回的股票代码不匹配")
    return eastmoney_market._parse_kline_lines(data.get("klines") or [], None)


def _baostock(symbol, interval, start, end):
    # The SDK has a process-global socket and can block indefinitely on recv.
    # Bound a single page independently of the worker's cancellable job timer.
    result = subprocess.run(
        [sys.executable, "-m", "app.services.training_baostock", symbol, interval, start.isoformat(), end.isoformat()],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, check=True, timeout=40,
    )
    return json.loads(result.stdout)


class RateLimited(Exception):
    def __init__(self, status):
        self.error_code = f"http_{status}"


async def _fetch(symbol, interval, start, end):
    best = None
    for provider in ("东方财富", "Baostock"):
        try:
            if provider == "东方财富":
                bars = await _eastmoney(symbol, interval, start, end)
            elif kline_baostock.is_baostock_installed() and kline_sdk_enabled("baostock"):
                bars = await data_collection.durable_call(_baostock, symbol, interval, start, end)
            else:
                continue
            selected = [bar for bar in bars if start <= market_date(bar["t"]) <= end]
            days = await data_collection.durable_call(history.prepare, interval, selected)
            if best is None or sum(map(bool, days.values())) > sum(map(bool, best[1].values())):
                best = provider, days
            # An endpoint may silently cap older history. Prefer a more complete
            # response if available, without splicing providers within a page.
            if (all(days.values()) and (date.fromisoformat(min(days)) - start).days <= 14
                    and (end - date.fromisoformat(max(days))).days <= 14):
                break
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403, 429):
                raise RateLimited(exc.response.status_code) from None
        except Exception:
            # Public providers vary in depth and support. Do not return their raw
            # failure messages, host details or SDK tracebacks to the browser.
            continue
    if best:
        return best
    raise ValueError("所选区间缺少有效的不复权行情")


async def _backfill(symbol, interval, name, counts):
    call = data_collection.durable_call
    progress = await call(history.progress, symbol, interval)
    target = history.last_complete_date()
    floor = _floor(interval, target)
    prior = date.fromisoformat(progress["target"]) if progress.get("target") else None
    cursor = date.fromisoformat(progress["next_end"]) if progress.get("next_end") else None
    ranges = []
    # Always refresh the recent end before retrying a failed or interrupted
    # backfill. An unavailable pre-IPO window must never block a newer close.
    # Explicit gap repair must also revisit older pages when the last scheduled
    # update finished. An interrupted request continues at its saved cursor.
    if not prior or (progress.get("requested") and not cursor):
        ranges.append((floor, target))
    else:
        if prior < target or not cursor:
            ranges.append((max(floor, prior - timedelta(days=10)), target))
        if cursor and cursor >= floor:
            ranges.append((floor, cursor))
    windows = []
    for first, end in ranges:
        while end >= first:
            start = first if interval == "1d" else max(first, end - timedelta(days=89))
            if (start - first).days < 12:
                start = first
            windows.append((start, end))
            end = start - _ONE_DAY
    for index, (start, end) in enumerate(windows):
        try:
            provider, days = await _fetch(symbol, interval, start, end)
        except (RateLimited, ValueError) as exc:
            limited = isinstance(exc, RateLimited)
            # A failed refresh leaves the previous cursor intact. Completed
            # chunks are independently durable, even if a later request fails.
            saved_end = cursor if not index and target == end else end
            saved_target = prior if not index and target == end else target
            await call(history.checkpoint, symbol, interval, next_end=saved_end.isoformat() if saved_end else None,
                       target=saved_target.isoformat() if saved_target else None,
                       error=exc.error_code if limited else "history_unavailable", done=not limited)
            raise
        counts["records_received"] += sum(bool(value) for value in days.values()) * (48 if interval == "5m" else 1)
        counts["records_added"] += await call(history.save_days, symbol, interval, days, name=name, source=provider)
        done = index == len(windows) - 1
        await call(history.checkpoint, symbol, interval, target=target.isoformat(),
                   next_end=None if done else windows[index + 1][1].isoformat(), done=done)
        if not done:
            await asyncio.sleep(1)


async def collect(sid, job):
    started = monotonic()
    interval = SOURCES[sid]
    payload = job["payload"]
    call = data_collection.durable_call
    config = await call(data_collection.get_config)
    batch_size = data_collection.batch_size_for(sid, config)
    if payload.get("round_id"):
        symbols = (await call(queue.pending_job_symbols, job["id"]))[:batch_size]
    elif payload.get("training_request"):
        symbols = await call(history.pending, interval, batch_size)
    else:
        # Fresh installation without a local universe. Only the worker may fetch
        # it. The next scheduled cycle will freeze the normal full round.
        base = await call(data_collection._symbol_pool)
        if not a_share_stocks.load_stocks():
            try:
                await call(a_share_stocks.fetch_and_save)
            except Exception:
                if not base:
                    raise
                # An unavailable full-market list must not prevent a normal,
                # resumable watchlist round. Retry the universe the next day.
                await call(queue.set_state, "training_universe_failed", market_date(time.time()).isoformat())
                if payload.get("scheduled"):
                    return {"status": "skipped", "error_code": "stock_universe_unavailable"}
        if payload.get("scheduled"):
            return {"status": "skipped", "error_code": "stock_universe_loaded"}
        symbols = await call(pool, base)
        for symbol in symbols[batch_size:]:
            await call(history.request, symbol, interval)
        symbols = symbols[:batch_size]
    names = await call(_universe)
    counts = {"records_received": 0, "records_added": 0}
    failures = 0
    for index, symbol in enumerate(symbols):
        if index:
            # An initial minute backfill can take most of a job's deadline.
            # Leave the next stock pending if another similar fetch won't fit.
            if payload.get("round_id") or payload.get("training_request"):
                elapsed = monotonic() - started
                if elapsed + elapsed / index + 1 >= config["job_timeout_seconds"]:
                    break
            await asyncio.sleep(1)
        try:
            await _backfill(symbol, interval, names.get(symbol, ""), counts)
        except RateLimited as exc:
            return {**counts, "status": "partial" if counts["records_received"] else "failed",
                    "error_code": exc.error_code}
        except ValueError:
            # Record unavailable instruments separately so one unsupported stock
            # never occupies the first slot of every future batch.
            failures += 1
        if payload.get("round_id"):
            await call(queue.checkpoint_symbol, job["id"], symbol)
    if not failures:
        return {**counts, "status": "success"}
    if counts["records_received"]:
        return {**counts, "status": "partial", "error_code": "history_unavailable", "retry_after_seconds": 30}
    return {**counts, "status": "failed", "error_code": "history_unavailable"}
