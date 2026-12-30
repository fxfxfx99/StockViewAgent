"""A date-scoped local digest. Never trigger collection, screening or model calls."""
from datetime import datetime, time, timedelta
import json

from app.services.market_time import SHANGHAI_TZ
from app.storage import monitoring_store, tracking_store, stock_screener_store


def build(uid: int, day):
    start = datetime.combine(day, time.min, SHANGHAI_TZ)
    bounds = (uid, start.timestamp(), (start + timedelta(days=1)).timestamp())
    cards = []
    seen = set()
    with tracking_store.connection() as db:
        # Filter by day before ranking so previous unread days cannot starve today's brief.
        rows = db.execute("""SELECT * FROM tracking_changes WHERE user_id=? AND created_at>=? AND created_at<?
                AND COALESCE(feedback,'')!='irrelevant' AND kind!='review_due'
                ORDER BY priority DESC,created_at DESC""", bounds)
        for row in rows:
            item = json.loads(row["payload"])
            tag = item.get("change_type", item["kind"])
            identity = (row["symbol"], tag, item.get("title") or row["id"])
            if identity in seen:
                continue
            seen.add(identity)
            cards.append({"type": tag, "title": item.get("title"), "symbol": row["symbol"],
                          "summary": item.get("summary"), "time": row["created_at"],
                          "priority": row["priority"], "thesis": next(iter(item.get("thesis_ids") or []), None)})
    with monitoring_store.connection() as db:
        for row in db.execute("""SELECT * FROM monitoring_notifications
            WHERE user_id=? AND created_at>=? AND created_at<? ORDER BY created_at DESC""", bounds):
            cards.append({"type": "monitor", "title": row["title"], "summary": row["summary"],
                          "time": row["created_at"], "priority": 100, "plan": row["plan_id"]})
    for run in stock_screener_store.changes(*bounds):
        entered, exited = run["entered"], run["exited"]
        if not entered and not exited:
            continue
        changes = [f"{name} {len(items)} 只（{'、'.join(items[:5])}{'…' if len(items)>5 else ''}）"
                   for name, items in (("新入选", entered), ("退出", exited)) if items]
        cards.append({"type": "screen", "title": run["name"], "summary": "，".join(changes),
                      "time": run["created_at"], "priority": 60, "screen": run["screen_id"]})
    due = [item for item in tracking_store.list_active_theses(uid) if item["review_at"] <= day.isoformat()]
    # Historical days describe events, never project today's open decisions into the past.
    if day == datetime.now(SHANGHAI_TZ).date():
        for thesis in due:
            cards.append({"type": "review_due", "title": thesis["reason"], "summary": f"原定 {thesis['review_at']} 复盘",
                          "symbol": thesis["symbol"], "thesis": thesis["id"], "priority": 110, "time": None})
    cards.sort(key=lambda c: (-c["priority"], -(c["time"] or 0)))
    return {"date": day.isoformat(), "count": len(cards), "items": cards[:50],
            "symbols": len({c["symbol"] for c in cards if c.get("symbol")})}
