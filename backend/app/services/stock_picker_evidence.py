"""Explicit, account-local Tushare queries. Strategy reads never refresh evidence."""
from __future__ import annotations

import math
import time
from datetime import date, datetime, time as daytime, timedelta

from app.schemas.tracking import canonical_symbol
from app.security.user_context import current_user_id
from app.services import tushare_service
from app.services.market_time import SHANGHAI_TZ, market_date
from app.storage import market_history_cache, stock_screener_store as store

GROUPS = {
    "daily": "每日估值与股息率", "financial": "利润、现金流与成长", "dividend": "实施分红",
    "fund": "公募持仓", "list": "龙虎榜与机构席位", "industry": "行业相对强弱",
}
STATUS = {
    **tushare_service.ERROR_LABELS,
    "ok": "已更新", "empty": "未返回可用记录", "denied": "无此接口权限或凭据无效",
    "limited": "请求受限，稍后再试", "failed": "获取失败", "unconfigured": "未配置 Tushare",
    "stale": "数据已过期", "truncated": "返回条数触及上限，未采用",
}
# Fields are deliberately projected before saving. Provider errors can contain credentials.
FIELDS = {
    "daily_basic": "ts_code,trade_date,pe_ttm,pb,dv_ttm,total_mv",
    "fina_indicator": "ts_code,ann_date,end_date,roe,or_yoy,netprofit_yoy",
    "income": "ts_code,end_date,ann_date,f_ann_date,report_type,n_income_attr_p",
    "cashflow": "ts_code,end_date,ann_date,f_ann_date,report_type,n_cashflow_act",
    "dividend": "ts_code,end_date,ann_date,imp_ann_date,div_proc,ex_date,pay_date,cash_div_tax,base_share",
    "fund_portfolio": "ts_code,symbol,ann_date,end_date,amount,mkv",
    "top_list": "trade_date,ts_code,reason,net_amount,l_buy,l_sell",
    "top_inst": "trade_date,ts_code,exalter,side,buy,sell,net_buy,reason",
    "index_member_all": "ts_code,l1_code,l1_name,in_date,out_date",
    "sw_daily": "ts_code,trade_date,close",
    "index_daily": "ts_code,trade_date,close",
}
TEXT = {"ts_code", "symbol", "l1_code", "l1_name", "exalter", "side", "reason", "div_proc", "report_type"}


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and not isinstance(value, bool) else None
    except (TypeError, ValueError, OverflowError):
        return None


def day(value):
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def _query(pro, api, cutoff: date, **params):
    fields = FIELDS[api]
    frame = getattr(pro, api)(fields=fields, **params)
    if frame is None:
        raise ValueError("empty response")
    rows = []
    for raw in frame.to_dict("records"):
        row = {}
        for key in fields.split(","):
            value = raw.get(key)
            if key.endswith("_date"):
                row[key] = day(value)
            elif key in TEXT:
                row[key] = str(value)[:180] if value is not None and str(value) not in ("nan", "NaT") else ""
            else:
                row[key] = number(value)
        if any(row.get(k) != params[k] for k in ("symbol", "ts_code") if k in params):
            continue
        if any(row.get(k) and row[k] > cutoff.isoformat()
               for k in ("ann_date", "imp_ann_date", "f_ann_date", "trade_date", "end_date", "in_date")):
            continue
        if api in {"income", "cashflow", "fina_indicator", "fund_portfolio", "dividend"}:
            if not row["end_date"] or not (row.get("f_ann_date") or row.get("imp_ann_date") or row.get("ann_date")):
                continue
            if api in {"income", "cashflow"} and row["report_type"] != "1":
                continue
        if "trade_date" in row:
            if not row["trade_date"] or ("trade_date" in params and row["trade_date"] != day(params["trade_date"])):
                continue
        rows.append(row)
    return rows


def _status(exc):
    if isinstance(exc, tushare_service.TushareError):
        return exc.status
    message = str(exc).lower()
    if any(word in message for word in ("频率", "次/分钟", "每分钟", "每小时", "每天", "429", "限流")):
        return "limited"
    if any(word in message for word in ("权限", "积分", "token", "无权", "授权", "403", "401")):
        return "denied"
    return "failed"


def _prior_quarters(today):
    current_start = today.replace(month=((today.month - 1) // 3) * 3 + 1, day=1)
    for _ in range(3):
        last = current_start - timedelta(days=1)
        yield last
        current_start = last.replace(month=last.month - 2, day=1)


def _latest(rows, key="end_date"):
    # Multiple announcements may restate a report. Keep the latest visible revision per period.
    return sorted(rows, key=lambda r: (r[key], r.get("f_ann_date") or r.get("ann_date") or ""), reverse=True)


def _fund(pro, code, today):
    periods = []
    for period in _prior_quarters(today):
        rows = _query(pro, "fund_portfolio", today, symbol=code, period=period.strftime("%Y%m%d"))
        if len(rows) >= 10000:
            return {"status": "truncated"}
        funds = {}
        for row in _latest(rows):
            if row["ts_code"] and row["end_date"] == period.isoformat() and row["amount"] is not None:
                funds.setdefault(row["ts_code"], row)
        periods.append({"period": period.isoformat(), "funds": list(funds.values())})
        if len(periods) == 2 and periods[0]["funds"]:
            break
    if not periods[0]["funds"]:
        periods = periods[1:]
    if not periods[0]["funds"]:
        return {"status": "empty"}
    current, previous = periods
    prev_shares = {r["ts_code"]: r["amount"] for r in previous["funds"]}
    changes = [r["amount"] - prev_shares[r["ts_code"]] for r in current["funds"] if r["ts_code"] in prev_shares]
    return {"status": "ok", "date": current["period"], "periods": periods, "common_funds": len(changes),
            "values": {"fund_count": len(current["funds"]),
                       "fund_shares": sum(r["amount"] for r in current["funds"]),
                       "fund_change": sum(changes) if changes else None}}


def _industry(pro, code, today):
    members = _query(pro, "index_member_all", today, ts_code=code)
    current = [row for row in members if row["in_date"] and row["l1_code"] and not row["out_date"]]
    if len(current) != 1:
        return {"status": "empty"}
    member = current[0]
    series = []
    for api, index in (("sw_daily", member["l1_code"]), ("index_daily", "000300.SH")):
        bars = _query(pro, api, today, ts_code=index, start_date=(today - timedelta(days=65)).strftime("%Y%m%d"),
                      end_date=today.strftime("%Y%m%d"))
        series.append({r["trade_date"]: r["close"] for r in bars if (r.get("close") or 0) > 0})
    sw, market = series
    dates = sorted(market)[-21:]
    if len(dates) < 21 or not set(dates).issubset(sw):
        return {"status": "empty"}
    first, last = dates[0], dates[-1]
    relative = 100 * (sw[last] / sw[first] - market[last] / market[first])
    values = {"industry_relative": round(relative, 4)}
    result = {"status": "ok", "date": last, "start": first, "industry": member, "values": values,
              "endpoints": {"sw": [sw[first], sw[last]], "hs300": [market[first], market[last]]}}
    # Eastmoney and SW use different taxonomies. Keep the exact-name comparator separately identified.
    cache = market_history_cache.load_series("sector_fund_flow_rank", "industry:1d") or {}
    comparable = {day(row.get("trade_date")): row for row in cache.get("items", []) if isinstance(row, dict)
                  and row.get("sector_name") == member["l1_name"] and row.get("sector_code")}
    if last in comparable:
        result["flow_source"] = "东方财富同名行业，本地排名"
        values["industry_rank"] = number(comparable[last].get("rank"))
        recent = [number(comparable.get(d, {}).get("main_net_inflow")) for d in dates[-5:]]
        if None not in recent and len({comparable[d]["sector_code"] for d in dates[-5:]}) == 1:
            values["industry_positive_days"] = sum(v > 0 for v in recent)
    return result


def _packet(pro, api, code, today, trading):
    if api == "fund_portfolio":
        return _fund(pro, code, today)
    if api == "sw_daily":
        return _industry(pro, code, today)
    args = {"ts_code": code}
    if api in {"top_inst", "top_list"}:
        args["trade_date"] = trading.strftime("%Y%m%d")
    elif api == "daily_basic":
        args.update(start_date=(today - timedelta(days=14)).strftime("%Y%m%d"), end_date=today.strftime("%Y%m%d"))
    elif api in {"income", "cashflow", "fina_indicator"}:
        args.update(start_date=f"{today.year-5}0101", end_date=today.strftime("%Y%m%d"))
        if api != "fina_indicator":
            args["report_type"] = "1"
    rows = _query(pro, api, today, **args)
    if api == "dividend":
        rows = [r for r in rows if r["div_proc"] == "实施" and r["imp_ann_date"] and r["ex_date"]
                and r["ex_date"] <= today.isoformat() and r["cash_div_tax"] is not None]
    if not rows:
        return {"status": "empty", "date": trading.isoformat() if "trade_date" in args else None}
    key = "trade_date" if "trade_date" in rows[0] else "end_date"
    rows = _latest(rows, key)
    if api in ("daily_basic", "fina_indicator", "cashflow"):
        rows = rows[:1]
    return {"status": "ok", "date": rows[0][key], "rows": rows}


def refresh(uid: int, symbol: str, groups: list[str]):
    symbol = canonical_symbol(symbol)
    if current_user_id.get() != uid:
        raise ValueError("当前账户不可用")
    code = tushare_service.yahoo_symbol_to_ts_code(symbol)
    now = datetime.now(SHANGHAI_TZ)
    today = now.date()
    trading = today - timedelta(days=int(now.hour < 15))
    while trading.weekday() > 4:
        trading -= timedelta(days=1)
    pro = tushare_service._get_pro()
    if pro is None:
        return {"symbol": symbol, "status": "unconfigured", "messages": [STATUS["unconfigured"]]}
    apis = {"daily": ("daily_basic",), "financial": ("income", "fina_indicator", "cashflow"),
            "dividend": ("dividend",), "fund": ("fund_portfolio",),
            "list": ("top_list", "top_inst"), "industry": ("sw_daily",)}
    updates = {}
    halt = False
    for group in dict.fromkeys(groups):
        for api in apis[group]:
            try:
                updates[api] = _packet(pro, api, code, today, trading)
            except Exception as exc:
                updates[api] = {"status": _status(exc)}
                if updates[api]["status"] in {"not_found", "gateway", "network", "timeout", "credentials"}:
                    halt = True
                    break
        if halt:
            break
    store.save_evidence(uid, symbol, updates, time.time())
    return {"symbol": symbol, "stop_batch": halt,
            "status": "ok" if all(r["status"] == "ok" for r in updates.values()) else "partial",
            "messages": [f"{api} · {STATUS[r['status']]}" for api, r in updates.items()]}


def summarize(snapshots, cutoff):
    """Snapshots have already been filtered by observation time. Guard freshness and sparse samples."""
    values, sources, issues = {}, {}, []
    for kind, doc in snapshots.items():
        if doc["observed_at"] > cutoff:
            continue
        status = doc["status"]
        if status == "ok":
            age = (market_date(cutoff) - date.fromisoformat(doc["date"])).days
            threshold = {"daily_basic": 7, "top_list": 7, "top_inst": 7, "sw_daily": 7,
                         "fund_portfolio": 200, "dividend": 550, "income": 550}.get(kind, 210)
            if age < 0 or age > threshold:
                status = "stale"
        if doc.get("refresh_error"):
            cache_note = f"沿用 {doc['date']} 的缓存" if status == "ok" else "旧缓存已过期"
            issues.append(f"{kind} · {STATUS[doc['refresh_error']]}，{cache_note}")
        if status != "ok":
            issues.append(f"{kind} · {STATUS[status]}")
            continue
        sources[kind] = doc
        values.update(doc.get("values", {}))
    basic = sources.get("daily_basic")
    if basic:
        row = basic["rows"][0]
        values.update(pe_ttm=row["pe_ttm"], pb=row["pb"], dv_ttm=row["dv_ttm"])
        if row["total_mv"] is not None:
            values["market_cap"] = row["total_mv"] * 10000
    if "fina_indicator" in sources:
        row = sources["fina_indicator"]["rows"][0]
        values.update(roe=row["roe"], revenue_yoy=row["or_yoy"], profit_yoy=row["netprofit_yoy"])
    if "cashflow" in sources:
        values["cashflow"] = sources["cashflow"]["rows"][0]["n_cashflow_act"]
    annual = {}
    for r in sources.get("income", {}).get("rows", []):
        if r["end_date"].endswith("12-31") and r["n_income_attr_p"] is not None:
            annual.setdefault(int(r["end_date"][:4]), r["n_income_attr_p"])
    if annual:
        year = max(annual)
        if all(y in annual for y in range(year - 2, year + 1)):
            values["profitable_3y"] = int(all(annual[y] > 0 for y in range(year - 2, year + 1)))
        paid = {r["ex_date"]: r for r in sources.get("dividend", {}).get("rows", [])
                if int(r["end_date"][:4]) == year and r["cash_div_tax"] > 0}
        if paid and annual[year] > 0 and all((r["base_share"] or 0) > 0 for r in paid.values()):
            values["payout"] = sum(r["cash_div_tax"] * r["base_share"] * 10000 for r in paid.values()) / annual[year] * 100
    if "top_list" in sources:
        values["lhb_event"] = 1
        rows = sources["top_list"]["rows"]
        # Several listing reasons may represent overlapping trading periods.
        if len(rows) == 1:
            values["lhb_net"] = rows[0]["net_amount"]
    return {"values": {k: v for k, v in values.items() if number(v) is not None}, "sources": sources, "issues": issues}


def for_strategy(symbol, as_of=None):
    uid = current_user_id.get()
    if not uid:
        return {}
    cutoff = time.time()
    if as_of:
        cutoff = min(cutoff, datetime.combine(date.fromisoformat(as_of), daytime.max, SHANGHAI_TZ).timestamp())
    snapshots = store.evidence(uid, cutoff, symbol).get(symbol, {})
    return summarize(snapshots, cutoff)
