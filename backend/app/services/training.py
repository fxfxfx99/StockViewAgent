"""Forward-only historical trading. The full sample and execution state stay on the server."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from app.services import training_execution, training_history
from app.services.market_time import SHANGHAI_TZ
from app.storage import training_session_store as store


def _moment(candle):
    return datetime.fromtimestamp(candle["t"], SHANGHAI_TZ)


def _warmup(interval):
    return 60 if interval == "1d" else 96


def _identity(market):
    return {key: market.get(key) or "" for key in ("symbol", "name", "source")}


def create(user_id, *, retry_id=None, **config):
    if retry_id:
        prior, market, _, _ = store.load(user_id, retry_id)
        if prior["status"] != "finished":
            raise store.SessionConflict
        config = {key: prior[key] for key in ("mode", "interval", "days", "initial_cash", "t_plus_one")}
    else:
        symbol, date = config.pop("symbol", None), config.pop("start_date", None)
        try:
            market = training_history.sample(config["interval"], config["days"], symbol=symbol, start_date=date)
        except ValueError:
            if config["mode"] == "blind":
                raise ValueError("该周期暂时没有足够的连续行情，请缩短训练时长或等待采集。") from None
            raise

    interval = config["interval"]
    total = config["days"] * (48 if interval == "5m" else 1)
    warmup = _warmup(interval)
    bars = market["candles"]
    if len(bars) != warmup + total or _moment(bars[warmup]).date().isoformat() < "2015-08-01":
        raise ValueError("这段行情缺少训练所需的数据，请选择其他区间。")
    summary = {**config, "is_retry": bool(retry_id), "status": "active", "step": 0, "total_steps": total,
               "account": training_execution.initial_account(config["initial_cash"])}
    if config["mode"] == "custom":
        summary.update(_identity(market), start_date=_moment(bars[warmup]).date().isoformat())
    identifier = store.create(user_id, summary, market)
    return get(user_id, identifier)


def _visible_bars(summary, market):
    """Anonymous bucket ordinals preserve calendar aggregation without exposing timestamps."""
    blind = summary["mode"] == "blind" and summary["status"] == "active"
    minute = summary["interval"] == "5m"
    warmup = _warmup(summary["interval"])
    weeks, months = {}, {}
    result = []
    for index, bar in enumerate(market["candles"][:warmup + summary["step"]]):
        moment = _moment(bar)
        day = (index - warmup) // (48 if minute else 1) + 1
        if blind:
            label = f"第{day}日" if day > 0 else f"前{1 - day}日"
        else:
            label = moment.date().isoformat()
        visible = {key: bar[key] for key in ("o", "h", "l", "c", "v", "amount", "turnover_rate") if key in bar}
        if minute:
            label += moment.strftime(" %H:%M")
        else:
            visible["week"] = weeks.setdefault(moment.isocalendar()[:2], len(weeks))
            visible["month"] = months.setdefault((moment.year, moment.month), len(months))
        result.append({**visible, "day": day, "label": label})
    return result


def _view(summary, market, events):
    bars = _visible_bars(summary, market)
    base = _warmup(summary["interval"]) - 1
    visible = []
    for event in events:
        index = base + event["step"]
        close = bars[index]["label"]
        opening = close
        if summary["interval"] == "5m":
            # Providers label a bar by its close. The order filled five minutes
            # earlier, including for the first bar after the midday break.
            at = _moment(market["candles"][index]) - timedelta(minutes=5)
            opening = close.split(" ")[0] + at.strftime(" %H:%M")
        visible.append({**event, "label": opening, "close_label": close})
    return {**summary, "candles": bars, "events": visible}


def get(user_id, session_id):
    summary, market, _, events = store.load(user_id, session_id)
    return _view(summary, market, events)


def play(user_id, session_id, *, version, finish=False, target=None, note=""):
    summary, market, state, events = store.load(user_id, session_id)
    if summary["status"] != "active" or summary["version"] != version:
        raise store.SessionConflict
    bars = market["candles"]
    warmup = _warmup(summary["interval"])
    index = warmup + summary["step"]
    event = None
    if not finish:
        step = training_execution.advance(
            symbol=market["symbol"], interval=summary["interval"], t_plus_one=summary["t_plus_one"],
            initial_cash=summary["initial_cash"], state=state, previous=bars[index - 1], bar=bars[index],
            target=target,
        )
        state = step["state"]
        summary["account"] = step["account"]
        summary["step"] += 1
        event = {"step": summary["step"], "note": note.strip(), "target": target, "trade": step["trade"],
                 "message": step["message"], "account": summary["account"]}
        events.append(event)
    if finish or summary["step"] == summary["total_steps"]:
        summary.update(_identity(market), status="finished")
        if summary["step"]:
            summary["start_date"] = _moment(bars[warmup]).date().isoformat()
            summary["end_date"] = _moment(bars[warmup + summary["step"] - 1]).date().isoformat()
    summary = store.commit(user_id, summary, state, event)
    return _view(summary, market, events)


def review(user_id, session_id):
    """Replay each filled decision as hold. Never read beyond the actual end."""
    summary, market, _, events = store.load(user_id, session_id)
    if summary["status"] != "finished":
        raise ValueError("请先结算本局，再查看调仓复盘。")
    warmup = _warmup(summary["interval"])
    bars = market["candles"][:warmup + summary["step"]]
    if len(events) != summary["step"] or len(bars) != warmup + summary["step"]:
        raise ValueError("本局记录不完整，无法复算。")

    def advance(index, state, target):
        return training_execution.advance(
            symbol=market["symbol"], interval=summary["interval"], t_plus_one=summary["t_plus_one"],
            initial_cash=summary["initial_cash"], state=state, previous=bars[warmup + index - 1],
            bar=bars[warmup + index], target=target,
        )

    # Reconstruct the original states once. Older games may have used different
    # rules. Refuse comparisons if replay no longer reproduces the saved fills.
    state, before = None, {}
    for i, event in enumerate(events):
        if event["trade"]:
            before[i] = state
        step = advance(i, state, event["target"])
        if (event["step"] != i + 1 or step["trade"] != event["trade"]
                or step["account"]["equity"] != event["account"]["equity"]):
            raise ValueError("当前撮合结果与原记录不一致，本局暂不比较。")
        state = step["state"]
    actual = summary["account"]["equity"]
    comparisons = []
    for index, original in before.items():
        replay = advance(index, original, None)
        for i in range(index + 1, len(events)):
            replay = advance(i, replay["state"], events[i]["target"])
        alternative = replay["account"]["equity"]
        comparisons.append({"step": index + 1, "hold_equity": alternative,
                            "difference": round(actual - alternative, 4)})
    return {"actual_equity": actual, "items": sorted(comparisons, key=lambda row: row["difference"])}


def history(user_id):
    items = store.list_summaries(user_id)
    groups = defaultdict(list)
    for item in items:
        if item["status"] == "finished" and item["step"] > 0:
            groups[item["mode"], item["interval"], item["t_plus_one"],
                   item["is_retry"], item["step"] < item["total_steps"]].append(item["account"])
    stats = []
    for (mode, interval, t_plus_one, is_retry, early_finish), accounts in groups.items():
        count = len(accounts)
        stats.append({
            "mode": mode, "interval": interval, "t_plus_one": t_plus_one, "count": count,
            "is_retry": is_retry, "early_finish": early_finish,
            "avg_return_pct": round(sum(a["return_pct"] for a in accounts) / count, 4),
            "win_rate_pct": round(100 * sum(a["excess_pct"] > 0 for a in accounts) / count, 2),
            "avg_drawdown_pct": round(sum(a["max_drawdown_pct"] for a in accounts) / count, 4),
        })
    return {"items": items, "stats": stats}
