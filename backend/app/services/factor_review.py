"""Forward comparisons on frozen daily screens, never on a reconstructed universe."""
from collections import defaultdict
import time
from statistics import fmean

from app.services import decision_signal_scorecard as scorecard
from app.services.market_time import market_date
from app.storage import stock_screener_store


def _regime(created, benchmark):
    closed = sorted(d for d in benchmark if scorecard._timestamp(d, 15) <= created)
    if len(closed) < 21 or (market_date(created) - closed[-1]).days > 7:
        return "指数样本不足"
    first, last = (benchmark[closed[i]].get("c") for i in (-21, -1))
    if not all(scorecard._positive(p) for p in (first, last)):
        return "指数样本不足"
    change = last / first - 1
    return "上行" if change > .03 else "下行" if change < -.03 else "震荡"


def review(uid, screen_id, horizon):
    from app.services.stock_screener import FIELDS, OPS
    definition = stock_screener_store.get_screen(uid, screen_id)["definition"]
    runs = stock_screener_store.iter_runs(uid, screen_id)
    samples, dates = defaultdict(list), set()
    pending = missing = 0
    for run in runs:  # newest saved scan per Shanghai day, same rule and pool only
        day = market_date(run["created_at"])
        if day in dates or any(run["definition"][key] != definition[key] for key in ("pool","mode","conditions")):
            continue
        dates.add(day)
        for row in run["rows"]:
            if row["status"] == "missing":
                missing += 1
            else:
                samples[row["symbol"]].append((run["created_at"], row["status"], row["values"]))
    now = time.time()
    benchmark = scorecard._local_series(("INDEX_HS300", "GLOBAL_DAILY_HS300"), now, index=True)
    index, _ = scorecard._local_series(("INDEX_SH_COMP", "GLOBAL_DAILY_SH_COMP"), now, index=True)
    calendar = sorted(set(index) | set(benchmark[0]))
    periods = {}
    groups = defaultdict(lambda: defaultdict(list))
    for symbol, records in samples.items():
        prices = scorecard._local_series((symbol,), now)
        for stamp, status, values in records:
            result = scorecard._observe({"direction": "bullish", "created_at": stamp}, horizon, calendar, prices, benchmark, now)
            if result["status"] == "pending":
                pending += 1
                continue
            if result["status"] != "evaluated":
                missing += 1
                continue
            if stamp not in periods:
                periods[stamp] = _regime(stamp, benchmark[0])
            for condition in [None, *definition["conditions"]]:
                if condition is None:
                    field, passed = "all", status == "selected"
                else:
                    field = condition["field"]
                    value = values.get(field)
                    if value is None:
                        continue
                    passed = OPS[condition["op"]](value, condition["value"])
                    field = f"{FIELDS[field]['label']} {condition['op']} {condition['value']}"
                for regime in ("全部", periods[stamp]):
                    groups[(field, regime)][passed].append(result["return_pct"])

    items = []
    for (field, period), group in groups.items():
        hit, other = group[True], group[False]
        items.append({"label": "组合条件" if field == "all" else field, "period": period,
                      "matched": len(hit), "excluded": len(other),
                      "mean_pct": round(fmean(hit), 2) if hit else None,
                      "spread_pct": round(fmean(hit) - fmean(other), 2) if hit and other else None})
    return {"days": len(dates), "pending": pending, "missing": missing, "items": items}
