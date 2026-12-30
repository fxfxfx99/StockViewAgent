"""TransactionAgent 融合层：用本系统数据接口生成多策略交易观点。

采用可解释的规则化评分，并按账户与策略检索版本化知识，补充分析依据。
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.config import settings
from app.security.user_context import current_user_id
from app.services import stock_picker_evidence, event_calendar_context, public_data_context, kline_pipeline, market_extra_http, strategy_workspace_service
from app.storage import company_fundamentals_store, kline_bundle_cache, market_history_cache

STRATEGIES: list[dict[str, str]] = [
    {"id": "trend_following_mid", "name": "中期趋势（右侧）", "timeframe": "1-8周", "style": "趋势跟踪派"},
    {"id": "short_term_trading", "name": "短线交易", "timeframe": "1-5天", "style": "快枪手"},
    {"id": "swing_trading", "name": "波段交易", "timeframe": "1-4周", "style": "波段猎人"},
    {"id": "mean_reversion", "name": "均值回归", "timeframe": "2-10天", "style": "统计套利派"},
    {"id": "value_investing", "name": "价值投资", "timeframe": "6-24个月", "style": "价值投资者"},
    {"id": "quality_growth", "name": "质量成长", "timeframe": "3-12个月", "style": "质量成长派"},
    {"id": "dividend_yield", "name": "高股息红利", "timeframe": "6-24个月", "style": "现金流投资者"},
    {"id": "event_driven", "name": "事件驱动", "timeframe": "1天-3周", "style": "事件套利者"},
    {"id": "flow_confluence", "name": "资金共振", "timeframe": "3天-4周", "style": "资金跟踪者"},
    {"id": "sector_rotation", "name": "行业轮动", "timeframe": "1-8周", "style": "中观配置者"},
    {"id": "thematic_growth", "name": "产业趋势（主题成长）", "timeframe": "2周-6个月", "style": "主题趋势研究员"},
    {"id": "mutual_fund_crowding", "name": "公募基金抱团", "timeframe": "1-6个月", "style": "机构抱团观察者"},
    {"id": "national_team_policy", "name": "国家队/政策资金", "timeframe": "1-12个月", "style": "政策资金跟踪者"},
    {"id": "hot_money_dragon_tiger", "name": "游资龙头", "timeframe": "1-10天", "style": "情绪龙头交易者"},
    {"id": "quant_liquidity", "name": "量化流动性", "timeframe": "1-15天", "style": "微观结构观察者"},
    {"id": "northbound_institution", "name": "北向机构配置", "timeframe": "2周-6个月", "style": "外资配置跟踪者"},
]

_STRATEGY_BY_ID = {s["id"]: s for s in STRATEGIES}
_STRATEGY_BY_NAME = {s["name"]: s for s in STRATEGIES}
_MARKET_TZ = ZoneInfo("Asia/Shanghai")


def transaction_agent_resource_root() -> Path:
    return settings.data_dir.parent / "app" / "resources" / "transaction_agent"


def resources_status() -> dict[str, Any]:
    root = transaction_agent_resource_root()
    notes = root / "notes" / "strategy_kb_notes.md"
    return {
        "root": str(root),
        "exists": root.exists(),
        "merged": True,
        "notes": str(notes),
        "notes_exists": notes.exists(),
        "mode": "integrated_rule_based_data_aligned",
        "prompt_count": 0,
        "strategies": STRATEGIES,
    }


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(x) or math.isinf(x):
        return None
    return x


def _avg(vals: list[float]) -> float | None:
    vals = [x for x in vals if x is not None]
    return sum(vals) / len(vals) if vals else None


def _pct(a: float | None, b: float | None) -> float | None:
    if a is None or b in (None, 0):
        return None
    return (a - b) / abs(b) * 100.0


def _direction(score: int) -> str:
    if score >= 60:
        return "bullish"
    if score <= 40:
        return "bearish"
    return "neutral"


def _clamp_score(score: float) -> int:
    return int(max(0, min(100, round(score))))


def _safe_json_loads(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except json.JSONDecodeError:
        return {}


def _compact_record(row: dict[str, Any] | None, *, text_limit: int = 800) -> dict[str, Any] | None:
    if not row:
        return None
    out = dict(row)
    out.pop("raw_json", None)
    text = out.get("mana_disc_anal")
    if isinstance(text, str) and len(text) > text_limit:
        out["mana_disc_anal"] = text[:text_limit] + "…"
    return out


def _latest_flow_summary(flow_items: list[dict[str, Any]]) -> dict[str, Any]:
    if not flow_items:
        return {"rows": 0}
    latest = flow_items[0] if isinstance(flow_items[0], dict) else {}
    main = _num(latest.get("main_net_inflow"))
    window = flow_items[:5]
    main_5d = sum((_num(r.get("main_net_inflow")) or 0.0) for r in window if isinstance(r, dict))
    sm_5d = sum((_num(r.get("sm_net_inflow")) or 0.0) for r in window if isinstance(r, dict))
    mid_5d = sum((_num(r.get("mid_net_inflow")) or 0.0) for r in window if isinstance(r, dict))
    lg_5d = sum((_num(r.get("lg_net_inflow")) or 0.0) for r in window if isinstance(r, dict))
    max_5d = sum((_num(r.get("max_net_inflow")) or 0.0) for r in window if isinstance(r, dict))
    return {
        "rows": len(flow_items),
        "latest_date": latest.get("date") or latest.get("trade_date"),
        "main_net_inflow": main,
        "main_net_inflow_5d": round(main_5d, 2),
        "small_net_inflow_5d": round(sm_5d, 2),
        "medium_net_inflow_5d": round(mid_5d, 2),
        "large_net_inflow_5d": round(lg_5d, 2),
        "super_large_net_inflow_5d": round(max_5d, 2),
        "small_net_inflow": _num(latest.get("sm_net_inflow")),
        "medium_net_inflow": _num(latest.get("mid_net_inflow")),
        "large_net_inflow": _num(latest.get("lg_net_inflow")),
        "super_large_net_inflow": _num(latest.get("max_net_inflow")),
        "latest": latest,
    }


def _dated_rows(rows: list[dict[str, Any]], as_of: str | None) -> list[dict[str, Any]]:
    """资金序列统一日期格式，历史节点排除缺少日期或晚于节点的记录。"""
    dated = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw = str(row.get("date") or row.get("trade_date") or "")[:10]
        try:
            day = date.fromisoformat(raw).isoformat()
        except ValueError:
            if not as_of:
                dated.append(("", row))
            continue
        if not as_of or day <= as_of:
            dated.append((day, row))
    return [row for _, row in sorted(dated, key=lambda item: item[0], reverse=True)]


def _latest_market_institution_summary(as_of: str | None = None) -> dict[str, Any]:
    north = market_history_cache.load_series("north_flow", "history") or {}
    margin = market_history_cache.load_series("margin", "market") or {}
    north_rows = _dated_rows(north.get("items") or [], as_of)
    margin_rows = _dated_rows(margin.get("items") or [], as_of)
    latest_north = north_rows[0] if north_rows else {}
    latest_margin = margin_rows[0] if margin_rows else {}
    return {
        "north_rows": len(north_rows),
        "north_latest_date": latest_north.get("trade_date"),
        "north_net_tgt": _num(latest_north.get("net_tgt")),
        "north_net_hgt": _num(latest_north.get("net_hgt")),
        "north_net_sgt": _num(latest_north.get("net_sgt")),
        "margin_rows": len(margin_rows),
        "margin_latest_date": latest_margin.get("trade_date"),
        "margin_balance_change": _num(latest_margin.get("rzrqyecz")),
        "source_note": "来自市场行情资金流缓存；无缓存时仅作低置信度代理。",
    }


async def collect_signal_bundle(symbol: str, as_of: str | None = None) -> dict[str, Any]:
    sym = symbol.strip().upper()
    as_of_day = (as_of or "").strip() or None
    if as_of_day:
        try:
            as_of_dt = datetime.strptime(as_of_day, "%Y-%m-%d").replace(tzinfo=_MARKET_TZ)
            if as_of_dt.date().isoformat() != as_of_day:
                raise ValueError("非标准日期")
        except ValueError as exc:
            raise ValueError("as_of 须为 YYYY-MM-DD") from exc
    else:
        as_of_dt = None

    # 时间节点越早，需要越长的历史窗口，否则截断后会空窗
    range_param = "1y"
    if as_of_dt is not None:
        days_ago = max(0, (datetime.now(_MARKET_TZ) - as_of_dt).days)
        if days_ago > 1500:
            range_param = "max"
        elif days_ago > 700:
            range_param = "5y"
        elif days_ago > 300:
            range_param = "2y"
        else:
            range_param = "1y"

    try:
        kline = await kline_pipeline.fetch_a_share_kline_with_fallbacks(sym, range_param, "1d")
    except Exception as exc:
        cached = kline_bundle_cache.load_bundle(sym, range_param, "1d")
        if not cached:
            raise
        kline = kline_bundle_cache.merge_stale_response(cached, fetch_error=str(exc))
        kline["kline_source"] = "local_cache"
    candles = list(kline.get("candles") or [])
    if as_of_day:
        cutoff_ts = int((as_of_dt + timedelta(days=1)).timestamp())
        candles = [c for c in candles if 0 < int(c.get("t") or 0) < cutoff_ts]
        if not candles:
            raise ValueError(f"在 {as_of_day} 及之前没有可用 K 线数据（已尝试 range={range_param}）")
    # A fresh provider response may omit data_as_of or lag the save date.
    # Deduplicate opinions by the actual last daily bar used for scoring.
    last_day = kline_bundle_cache.last_bar_date_str(candles) if candles and candles[-1].get("t") else None
    metrics = dict(kline.get("metrics") or {})
    # 本地财务库只有报告期，没有可核验的公告日；历史观点不能把最新快照当作当时已知信息。
    fundamentals = {} if as_of_day else company_fundamentals_store.latest_for_symbol(sym)
    if as_of_day:
        metrics = {key: metrics[key] for key in ("name", "currency") if key in metrics}
    flow_cached = market_history_cache.load_series("stock_capital_flow", sym)
    flow_items = list((flow_cached or {}).get("items") or [])
    if not flow_items:
        try:
            rows = await market_extra_http.fetch_stock_capital_flow(sym)
            flow_cached = market_history_cache.merge_save_series("stock_capital_flow", sym, rows)
            flow_items = list(flow_cached.get("items") or [])
        except Exception:
            flow_items = []
    flow_items = _dated_rows(flow_items, as_of_day)

    closes = [_num(c.get("c")) for c in candles]
    volumes = [_num(c.get("v")) for c in candles]
    latest_close = closes[-1] if closes else _num(metrics.get("latest_close"))
    prev_close = closes[-2] if len(closes) >= 2 else _num(metrics.get("previous_close"))
    ma5 = _avg([x for x in closes[-5:] if x is not None])
    ma20 = _avg([x for x in closes[-20:] if x is not None])
    ma60 = _avg([x for x in closes[-60:] if x is not None])
    vol5 = _avg([x for x in volumes[-5:] if x is not None])
    vol20 = _avg([x for x in volumes[-20:] if x is not None])
    high60 = max([x for x in closes[-60:] if x is not None], default=None)
    low60 = min([x for x in closes[-60:] if x is not None], default=None)
    change_5d = _pct(latest_close, closes[-6] if len(closes) >= 6 else None)
    change_20d = _pct(latest_close, closes[-21] if len(closes) >= 21 else None)
    change_60d = _pct(latest_close, closes[-61] if len(closes) >= 61 else None)
    vol_ratio = (vol5 / vol20) if vol5 is not None and vol20 not in (None, 0) else _num(metrics.get("volume_ratio"))

    financial_raw = _safe_json_loads((fundamentals.get("financial") or {}).get("raw_json"))
    basic = _compact_record(fundamentals.get("basic_info")) or {}
    financial = _compact_record(fundamentals.get("financial"))
    mda = _compact_record(fundamentals.get("mda"), text_limit=1000) or {}
    industry = (basic.get("industry_name_c") or basic.get("industry_name")
                or basic.get("industry_name_d") or (fundamentals.get("financial") or {}).get("industry_name_1"))
    evidence = stock_picker_evidence.for_strategy(sym, as_of_day)
    observed = evidence.get("values", {})
    calendar = event_calendar_context.retrieve(
        "strategies", f"{sym} {industry or ''} 利率 通胀 货币政策 金融风险 事件窗口",
        as_of=as_of_day, symbols=[sym], industry=industry,
    )
    return {
        "symbol": sym,
        "stock_name": metrics.get("name") or basic.get("short_name") or sym,
        "kline_source": kline.get("kline_source"),
        "data_as_of": last_day or kline.get("data_as_of") or as_of_day,
        "as_of": as_of_day,
        "range": range_param,
        "metrics": metrics,
        "technical": {
            "latest_close": latest_close,
            "previous_close": prev_close,
            "change_1d_pct": _pct(latest_close, prev_close),
            "change_5d_pct": change_5d,
            "change_20d_pct": change_20d,
            "change_60d_pct": change_60d,
            "ma5": ma5,
            "ma20": ma20,
            "ma60": ma60,
            "price_above_ma20": latest_close is not None and ma20 is not None and latest_close > ma20,
            "price_above_ma60": latest_close is not None and ma60 is not None and latest_close > ma60,
            "ma20_above_ma60": ma20 is not None and ma60 is not None and ma20 > ma60,
            "volume_ratio_5d_20d": round(vol_ratio, 3) if vol_ratio is not None else None,
            "position_60d_pct": (
                round((latest_close - low60) / (high60 - low60) * 100, 2)
                if latest_close is not None and high60 is not None and low60 is not None and high60 > low60
                else None
            ),
            "high60": high60,
            "low60": low60,
        },
        "flow": _latest_flow_summary(flow_items),
        "market_institution": _latest_market_institution_summary(as_of_day),
        "economic_calendar": calendar,
        "stock_evidence": evidence,
        "public_data": public_data_context.retrieve(f"{industry or ''} 经济 通胀 汇率 货币政策", as_of=as_of_day, symbols=[sym]),
        "data_limitations": ([
            "历史节点仅使用该日及之前的 K 线和有日期的资金数据；最新估值、财务与经营讨论快照因缺少公告日期不参与评分。",
            "历史 K 线可能使用当前前复权因子；知识资料按当时已保存的版本检索，规则评分仍采用当前程序，此结果不等同于严格的时点回测。",
        ] if as_of_day else []),
        "fundamentals": {
            "basic_info": basic,
            "financial": financial,
            "mda": mda,
            "raw_financial": financial_raw,
            "pe_ttm": observed.get("pe_ttm", metrics.get("pe_ttm")),
            "total_market_cap_yuan": observed.get("market_cap", metrics.get("total_market_cap_yuan")),
            "industry": industry,
            "mda_preview": (mda.get("mana_disc_anal") or "")[:500],
        },
    }


def _base_view(strategy: dict[str, str], score: float, confidence: float, viewpoint: str, reasons: list[str], risks: list[str], action: str, do_not: list[str], signals: dict[str, Any]) -> dict[str, Any]:
    s = _clamp_score(score)
    return {
        "strategy": strategy["name"],
        "strategy_id": strategy["id"],
        "direction": _direction(s),
        "score": s,
        "confidence": round(max(0.1, min(0.95, confidence)), 2),
        "viewpoint": viewpoint,
        "reasons": reasons[:4],
        "risks": risks[:3],
        "action_suggestion": action,
        "do_not_do": do_not[:4],
        "timeframe": strategy["timeframe"],
        "metadata": {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "model_version": "rule-based.transaction-agent-adapter.v1",
            "signal_inputs": signals,
            "rag_context": [],
        },
    }


def _compact_value(value: Any, *, digits: int = 2, suffix: str = "") -> str:
    """Display observed numbers only. Scoring defaults do not represent market data."""
    number = _num(value) if not isinstance(value, bool) else None
    return "—" if number is None else f"{number:.{digits}f}{suffix}"


def _flow_observation(flow: dict[str, Any], field: str) -> float | None:
    # The scoring window may include fewer than five observations. Do not label
    # a partial total as a full five-day observation.
    rows = _num(flow.get("rows"))
    if rows is not None and rows < 5:
        return None
    if field in flow and _num(flow[field]) is None:
        return None
    return _num(flow.get(f"{field}_5d"))


def _signal_detail_lines(strategy_id: str, signals: dict[str, Any]) -> list[str]:
    technical = signals.get("technical") if isinstance(signals.get("technical"), dict) else signals
    flow = signals.get("flow") if isinstance(signals.get("flow"), dict) else {}
    fundamentals = signals.get("fundamentals") if isinstance(signals.get("fundamentals"), dict) else signals
    lines = []
    if technical.get("latest_close") is not None:
        changes = " / ".join(_compact_value(technical.get(f"change_{days}d_pct"), suffix="%") for days in (5, 20, 60))
        lines.append(f"最新价 {_compact_value(technical.get('latest_close'))}，5日/20日/60日涨跌幅 {changes}。")
        lines.append(f"20日均线 {_compact_value(technical.get('ma20'))}，60日均线 {_compact_value(technical.get('ma60'))}。")
    if flow and strategy_id in {"short_term_trading", "flow_confluence", "event_driven", "thematic_growth", "hot_money_dragon_tiger", "quant_liquidity"}:
        lines.append(
            f"5/20日量能比 {_compact_value(technical.get('volume_ratio_5d_20d'))}，主力5日净流入 {_compact_value(_flow_observation(flow, 'main_net_inflow'))}，资金流样本 {_compact_value(flow.get('rows'), digits=0)} 条。"
        )
        orders = " / ".join(_compact_value(_flow_observation(flow, field)) for field in (
            "super_large_net_inflow", "large_net_inflow", "small_net_inflow",
        ))
        lines.append(f"超大单/大单/小单5日净流入 {orders}。")
    if strategy_id in {"value_investing", "quality_growth", "dividend_yield", "thematic_growth", "sector_rotation", "mutual_fund_crowding", "national_team_policy", "northbound_institution"}:
        lines.append(
            f"基本面线索：行业 {fundamentals.get('industry') or '未知'}，PE(TTM) {_compact_value(fundamentals.get('pe_ttm'))}，本地经营讨论摘要{'可用' if fundamentals.get('mda_preview') else '缺失'}。"
        )
    if strategy_id in {"national_team_policy", "northbound_institution", "mutual_fund_crowding"}:
        market_inst = signals.get("market_institution") if isinstance(signals.get("market_institution"), dict) else {}
        lines.append(
            f"市场机构代理：北向最近净流入 {_compact_value(market_inst.get('north_net_tgt'))}，两融余额变化 {_compact_value(market_inst.get('margin_balance_change'))}，样本 {_compact_value(market_inst.get('north_rows'), digits=0)}/{_compact_value(market_inst.get('margin_rows'), digits=0)} 条。"
        )
    if strategy_id in {"swing_trading", "mean_reversion"}:
        lines.append(
            f"区间位置：60日位置 {_compact_value(technical.get('position_60d_pct'), suffix='%')}，60日高低点 {_compact_value(technical.get('high60'))} / {_compact_value(technical.get('low60'))}。"
        )
    return lines


def _build_detailed_analysis(view: dict[str, Any], knowledge: list[dict[str, Any]]) -> dict[str, Any]:
    strategy_id = str(view.get("strategy_id") or "")
    signals = (view.get("metadata") or {}).get("signal_inputs") or {}
    knowledge_points: list[str] = []
    knowledge_risks: list[str] = []
    sources: list[dict[str, Any]] = []
    for item in knowledge:
        for point in item.get("key_points") or []:
            if point and point not in knowledge_points:
                knowledge_points.append(point)
        for risk in item.get("risks") or []:
            if risk and risk not in knowledge_risks:
                knowledge_risks.append(risk)
        sources.append(
            {
                "title": item.get("source_title") or item.get("title"),
                "publisher": item.get("publisher"),
                "url": item.get("url"),
                "quality_score": item.get("quality_score"),
                "document_id": item.get("id"),
                "version": item.get("version"),
                "origin": item.get("origin"),
                "updated_at": item.get("updated_at"),
            }
        )
    risk_controls = list(dict.fromkeys((view.get("risks") or []) + knowledge_risks))[:6]
    watch_items = list(dict.fromkeys((view.get("reasons") or []) + _signal_detail_lines(strategy_id, signals)))[:8]
    return {
        "headline": view.get("viewpoint"),
        "score_interpretation": "评分按策略规则计算，缺失指标使用规则默认值。",
        "signal_checks": watch_items,
        "knowledge_points": knowledge_points[:8],
        "risk_controls": risk_controls,
        "action_plan": view.get("action_suggestion"),
        "do_not_do": view.get("do_not_do") or [],
        "data_limitations": [
            "方向与评分由 K 线、资金流及财务规则计算；RAG 按该策略配置检索资料，补充依据与风险，不直接修改评分或代表预测准确率。",
            "公开策略资料仅保存短摘录和结构化摘要，不保存版权书籍或研报全文。",
        ],
        "sources": sources[:8],
    }


def _apply_knowledge_context(view: dict[str, Any], *, query: str = "", as_of: str | None = None) -> dict[str, Any]:
    retrieved = strategy_workspace_service.retrieve_strategy_knowledge(
        current_user_id.get(), view["strategy_id"], query=query, as_of=as_of,
    )
    knowledge = []
    for document in retrieved.get("documents") or []:
        content = str(document.get("content") or "")
        points = document.get("key_points") or [line.strip(" -•\t") for line in content.splitlines() if line.strip()]
        knowledge.append({
            **document,
            "summary": str(document.get("summary") or content)[:600],
            "key_points": [str(point)[:350] for point in points[:6]],
            "risks": [str(risk)[:350] for risk in (document.get("risks") or [])[:5]],
            "url": document.get("source_url") or document.get("url"),
        })
    out = dict(view)
    out["knowledge_context"] = [
        {
            "id": k.get("id"),
            "version": k.get("version"),
            "origin": k.get("origin"),
            "updated_at": k.get("updated_at"),
            "title": k.get("title"),
            "source_title": k.get("source_title"),
            "publisher": k.get("publisher"),
            "url": k.get("url"),
            "key_points": (k.get("key_points") or [])[:2],
            "risks": (k.get("risks") or [])[:1],
        }
        for k in knowledge
    ]
    meta = dict(out.get("metadata") or {})
    retrieval = dict(retrieved.get("metadata") or {})
    meta["knowledge_retrieval"] = retrieval
    meta["knowledge_version"] = retrieval.get("knowledge_version")
    meta["rag_config_version"] = (retrieved.get("config") or {}).get("version")
    meta["rag_enabled"] = (retrieved.get("config") or {}).get("enabled", True)
    meta["knowledge_sources"] = len(knowledge)
    meta["rag_context"] = [k.get("summary") for k in knowledge if k.get("summary")]
    out["metadata"] = meta
    # Source coverage is explanatory evidence, not measured predictive accuracy.
    # Adding documents must never manufacture statistical confidence.
    meta["knowledge_coverage"] = {"source_count": len(knowledge), "performance_validated": False}
    if knowledge:
        first_points = knowledge[0].get("key_points") or []
        if first_points:
            reasons = list(out.get("reasons") or [])
            reasons.append(f"策略知识库提示：{first_points[0]}")
            out["reasons"] = reasons[:4]
    out["detailed_analysis"] = _build_detailed_analysis(out, knowledge)
    out["detailed_analysis"]["data_limitations"].extend(retrieval.get("limitations") or [])
    return out


def _apply_calendar_context(view: dict[str, Any], calendar: dict[str, Any]) -> dict[str, Any]:
    """Calendar coverage supplies dated evidence, never a bullish/bearish score."""
    if not calendar.get("enabled"):
        return view
    out = dict(view)
    sources = calendar.get("evidence_sources") or []
    meta = dict(out.get("metadata") or {})
    meta["economic_calendar"] = {
        "source_ids": [source["source_id"] for source in sources],
        "revision_ids": [source.get("revision_id") for source in sources],
        "retrieval": {key: (calendar.get("retrieval") or {}).get(key) for key in ("method", "agent", "as_of")},
    }
    meta["rag_context"] = list(meta.get("rag_context") or []) + [
        f"[{source['source_id']}] {source.get('title', '')}: {source.get('text', '')[:200]}"
        for source in sources[:3]
    ]
    out["metadata"] = meta
    detail = dict(out.get("detailed_analysis") or {})
    detail["data_limitations"] = list(detail.get("data_limitations") or []) + list(calendar.get("limitations") or [])
    if sources:
        checks = [f"[{source['source_id']}] {source.get('title', '')}：{source.get('text', '')[:180]}" for source in sources[:3]]
        detail["signal_checks"] = checks + list(detail.get("signal_checks") or [])
        # Full source text belongs to the shared signal bundle, not sixteen
        # copies of each event inside sixteen strategy explanations.
        detail["sources"] = [{**{key: source.get(key) for key in (
            "source_id", "title", "url", "event_id", "revision_id", "observed_at", "scheduled_at", "citation",
        )}, "publisher": source.get("source")} for source in sources[:3]] + list(detail.get("sources") or [])
        risk = "重大经济金融事件可能改变利率、汇率与风险偏好；预定日程不等于结果，需核验公布值及该公司的传导暴露。"
        out["risks"] = list(dict.fromkeys([risk] + list(out.get("risks") or [])))
        detail["risk_controls"] = list(dict.fromkeys([risk] + list(detail.get("risk_controls") or [])))
        if out.get("strategy_id") == "event_driven":
            out["viewpoint"] = "事件驱动视角已检索到经济金融日历证据，重点核验事件窗口、公布结果与公司业务暴露；方向仍由现有市场信号提供。"
            out["reasons"] = [checks[0]] + [reason for reason in out.get("reasons") or [] if not reason.startswith("后续可接入")][:3]
            detail["headline"] = out["viewpoint"]
    out["detailed_analysis"] = detail
    return out


def _observed_view(view: dict, evidence: dict) -> dict:
    """Use disclosure-specific observations in place of heuristics when available."""
    values = evidence.get("values") or {}
    sources = evidence.get("sources") or {}
    sid = view["strategy_id"]
    keys = {
        "quality_growth": ("fina_indicator", "income", "cashflow"),
        "dividend_yield": ("daily_basic", "income", "dividend"),
        "mutual_fund_crowding": ("fund_portfolio",),
        "hot_money_dragon_tiger": ("top_list", "top_inst"),
        "sector_rotation": ("sw_daily",),
    }.get(sid, ())
    refs = {k: sources[k] for k in keys if k in sources}
    if not refs:
        return view

    def fmt(field, suffix="", digits=2):
        return _compact_value(values.get(field), digits=digits, suffix=suffix)

    def sign(field):
        n = values.get(field)
        return 0 if n is None else (n > 0) - (n < 0)

    if sid == "quality_growth" and ("fina_indicator" in refs or "cashflow" in refs):
        period = refs.get("fina_indicator", {}).get("date")
        cash_date = refs.get("cashflow", {}).get("date")
        score = 50 + 4 * sign("roe") + 5 * sign("revenue_yoy") + 5 * sign("profit_yoy")
        if cash_date == period or not period:
            score += 5 * sign("cashflow")
        headline = f"披露期 {period or cash_date}，营收同比 {fmt('revenue_yoy', '%')}，归母净利润同比 {fmt('profit_yoy', '%')}。"
        reasons = [f"报告期累计 ROE {fmt('roe', '%')}，未年化。", f"经营现金流净额 {fmt('cashflow', ' 元')}，报告期 {cash_date or '—'}。"]
        risks = ["增长率受基数影响，现金流与成长指标报告期不一致时不合并计分。"]
    elif sid == "dividend_yield" and ("dv_ttm" in values or "dividend" in refs):
        payout = values.get("payout")
        score = 50 + (8 if values.get("dv_ttm", 0) > 3 else 0)
        if payout is not None:
            score += 4 if 0 < payout <= 100 else -8
        headline = f"滚动股息率 {fmt('dv_ttm', '%')}，最近年报对应已实施派息率 {fmt('payout', '%')}。"
        payments = refs.get("dividend", {}).get("rows", [])[:3]
        reasons = ["派息率按已实施税前现金总额除以同年归母净利润计算。", "税前分红（元/股） " + (
            "、".join(f"{r['ex_date']} {r['cash_div_tax']:g}" for r in payments) or "—")]
        risks = ["未实施预案不计入，股息率随价格变动，需复核现金流与后续分配。"]
    elif sid == "mutual_fund_crowding":
        fund = refs["fund_portfolio"]
        score = 50 + 10 * sign("fund_change")
        headline = f"{fund['date']} 有 {fmt('fund_count', ' 只', 0)}公募基金披露持股，合计 {fmt('fund_shares', ' 股', 0)}。"
        reasons = [f"两期均披露的 {fund['common_funds']} 只基金，持股环比变化 {fmt('fund_change', ' 股', 0)}。",
                   "仅比较相邻季度的相同基金，未披露不按零持仓计算。"]
        risks = ["披露样本可能不完整且存在时滞，送转与份额变化也会改变持股数。"]
    elif sid == "hot_money_dragon_tiger":
        listing = refs.get("top_list", {})
        seats = refs.get("top_inst", {})
        score = 50 + 10 * sign("lhb_net")
        headline = f"{listing.get('date') or seats.get('date')} 龙虎榜净买额 {fmt('lhb_net', ' 元')}，可见席位记录 {len(seats.get('rows', []))} 条。"
        reasons = ["上榜原因 " + ("、".join(r["reason"] for r in listing.get("rows", [])) or "—"),
                   "同日多种上榜原因可能覆盖重复区间，不合计净买额。"]
        reasons.extend(f"{r['exalter']} 买入 {_compact_value(r['buy'])} 元，卖出 {_compact_value(r['sell'])} 元。"
                       for r in seats.get("rows", [])[:2])
        risks = ["营业部和机构席位不能确认具体投资人，单日交易不代表连续持仓。"]
    elif sid == "sector_rotation":
        sector = refs["sw_daily"]
        score = 50 + 10 * sign("industry_relative")
        headline = f"申万一级 {sector['industry']['l1_name']} 近 20 个交易日相对沪深 300 为 {fmt('industry_relative', ' 个百分点')}。"
        reasons = [f"对齐交易日 {sector['start']} 至 {sector['date']}。",
                   f"东方财富同名行业当日资金排名 {fmt('industry_rank', '', 0)}，近 5 日净流入 {fmt('industry_positive_days', ' 天', 0)}。"]
        risks = ["行业指数与个股可能背离，东财同名板块与申万成分有差异，资金排名仅作对照。"]
    else:
        return view
    checked = _base_view(_STRATEGY_BY_ID[sid], score, view["confidence"], headline, reasons, risks,
                         "对照披露日期和数据覆盖，复核原始资料。", view["do_not_do"], view["metadata"]["signal_inputs"])
    checked["metadata"]["evidence_versions"] = {
        key: {field: row[field] for field in ("date", "observed_at", "revision_id")} for key, row in refs.items()
    }
    return checked


def _score_views(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    t = bundle["technical"]
    f = bundle["fundamentals"]
    flow = bundle["flow"]
    market_inst = bundle.get("market_institution") or {}
    pe = _num(f.get("pe_ttm"))
    market_cap = _num(f.get("total_market_cap_yuan"))
    pos = _num(t.get("position_60d_pct"))
    ch5 = _num(t.get("change_5d_pct")) or 0
    ch20 = _num(t.get("change_20d_pct")) or 0
    ch60 = _num(t.get("change_60d_pct")) or 0
    volr = _num(t.get("volume_ratio_5d_20d")) or 1
    main5 = _num(flow.get("main_net_inflow_5d")) or 0
    super5 = _num(flow.get("super_large_net_inflow_5d")) or 0
    large5 = _num(flow.get("large_net_inflow_5d")) or 0
    small5 = _num(flow.get("small_net_inflow_5d")) or 0
    north_net = _num(market_inst.get("north_net_tgt"))
    margin_change = _num(market_inst.get("margin_balance_change"))
    flow_pos = main5 > 0
    trend_good = bool(t.get("price_above_ma20")) + bool(t.get("price_above_ma60")) + bool(t.get("ma20_above_ma60"))
    industry = f.get("industry") or "所属行业"
    name = bundle.get("stock_name") or bundle.get("symbol")

    changes = {days: _compact_value(t.get(f"change_{days}d_pct"), suffix="%") for days in (5, 20, 60)}
    position = _compact_value(t.get("position_60d_pct"), suffix="%")
    volume_ratio = _compact_value(t.get("volume_ratio_5d_20d"))
    main_flow = _flow_observation(flow, "main_net_inflow")
    small_flow = _flow_observation(flow, "small_net_inflow")
    large_flow = _flow_observation(flow, "large_net_inflow")
    super_flow = _flow_observation(flow, "super_large_net_inflow")
    combined_flow = large_flow + super_flow if large_flow is not None and super_flow is not None else None
    trend_count = f"{trend_good}/3" if all(_num(t.get(key)) is not None for key in ("latest_close", "ma20", "ma60")) else "—"

    views: list[dict[str, Any]] = []
    strategy = _STRATEGY_BY_ID["trend_following_mid"]
    score = 35 + trend_good * 13 + (8 if ch20 > 0 else -8) + (5 if volr >= 1 else 0)
    views.append(_base_view(strategy, score, 0.72, f"{name}中期趋势以均线位置和20日表现为核心，当前更偏{('顺势跟随' if score >= 60 else '等待确认' if score > 40 else '防守')}。", [
        f"20日涨跌幅 {changes[20]}，60日涨跌幅 {changes[60]}。",
        f"20日均线 {_compact_value(t.get('ma20'))}，60日均线 {_compact_value(t.get('ma60'))}。",
        f"5/20日量能比 {volume_ratio}。",
    ], ["趋势信号来自日线，若主源回退需关注数据口径。", "放量下跌会破坏右侧结构。"], "等待回踩不破关键均线或放量突破后再提高仓位。", ["不要在跌破20日均线后追高。", "不要忽视成交量萎缩的假突破。"], t))

    strategy = _STRATEGY_BY_ID["short_term_trading"]
    score = 50 + ch5 * 2 + (8 if volr > 1.2 else -4) + (8 if flow_pos else -8)
    views.append(_base_view(strategy, score, 0.62, f"{name}短线弹性取决于5日动量和资金认可度，当前信号{'偏活跃' if score >= 60 else '一般' if score > 40 else '偏弱'}。", [
        f"5日涨跌幅 {changes[5]}。",
        f"量能比 {volume_ratio}，主力5日净流入 {_compact_value(main_flow, digits=0)}。",
    ], ["短线波动大，隔日资金撤退会快速改变结论。"], "只在量价同步时轻仓试错，跌破前低及时退出。", ["不要无止损追涨。", "不要把短线信号当长期逻辑。"], {"technical": t, "flow": flow}))

    strategy = _STRATEGY_BY_ID["swing_trading"]
    score = 45 + (20 if 30 <= (pos or 50) <= 80 else -10) + (10 if ch20 > 0 else -8) + (6 if trend_good >= 2 else 0)
    views.append(_base_view(strategy, score, 0.66, f"{name}在60日区间的位置为 {position}。" if pos is not None else f"{name}缺少有效的60日区间位置。", [
        f"60日区间低点 {_compact_value(t.get('low60'))}，高点 {_compact_value(t.get('high60'))}。",
        f"20日表现 {changes[20]}，趋势确认项 {trend_count}。",
    ], ["接近区间高位时盈亏比下降。"], "靠近支撑分批观察，接近压力位降低预期。", ["不要在区间顶部重仓追入。", "不要无视支撑跌破。"], t))

    strategy = _STRATEGY_BY_ID["mean_reversion"]
    score = 50 + (18 if (pos is not None and pos < 25) else -10 if (pos is not None and pos > 85) else 3) + (-ch5 if ch5 < 0 else -min(ch5, 8))
    views.append(_base_view(strategy, score, 0.58, f"{name}均值回归视角关注短期偏离，当前位置{'有修复观察价值' if score >= 60 else '不够极端' if score > 40 else '不宜逆势接'}。", [
        f"60日位置 {position}，5日涨跌幅 {changes[5]}。",
        f"最新价 {_compact_value(t.get('latest_close'))}，20日均线 {_compact_value(t.get('ma20'))}。",
    ], ["强趋势下均值回归容易连续失效。"], "仅在缩量企稳后观察反弹，不预设底部。", ["不要在放量破位时逆势摊平。", "不要把反弹当反转。"], t))

    strategy = _STRATEGY_BY_ID["value_investing"]
    score = 55 + (12 if pe and pe < 25 else -8 if pe and pe > 60 else 0) + (8 if f.get("mda_preview") else -6)
    views.append(_base_view(strategy, score, 0.6, f"{name}价值视角主要看估值与业务稳定性，当前估值参考 PE(TTM)={pe if pe is not None else '未知'}。", [
        f"行业：{industry}，总市值 {_compact_value(market_cap, digits=0)}。",
        f"本地基础库{'已有' if f.get('basic_info') else '缺少'}公司基本信息，{'已有' if f.get('mda_preview') else '缺少'}MD&A文本。",
    ], ["单一 PE 不能代表完整估值。", "请核对报告的审计状态和统计口径。"], "继续结合财报原文、现金流与行业景气确认安全边际。", ["不要只因低 PE 买入。", "不要忽略业绩质量和负债结构。"], f))

    strategy = _STRATEGY_BY_ID["quality_growth"]
    score = 50 + (10 if ch60 > 0 else -5) + (8 if f.get("mda_preview") else -5) + (5 if pe and pe < 80 else -5 if pe and pe > 120 else 0)
    views.append(_base_view(strategy, score, 0.55, f"{name}质量成长视角需要财务增长字段进一步确认，当前以趋势和经营描述做初筛。", [
        f"60日涨跌幅 {changes[60]}，PE(TTM) {pe if pe is not None else '未知'}。",
        f"MD&A摘要：{(f.get('mda_preview') or '暂无')[:70]}",
    ], ["缺少收入/利润增速的标准化字段映射，质量成长结论偏初筛。"], "优先补充 ROE、营收增速、利润增速后再提高置信度。", ["不要仅凭题材判断成长质量。", "不要忽视高估值回撤风险。"], f))

    strategy = _STRATEGY_BY_ID["dividend_yield"]
    score = 45 + (12 if pe and pe < 20 else 0) + (8 if "银行" in str(industry) or "公用" in str(industry) else 0)
    views.append(_base_view(strategy, score, 0.45, f"{name}红利策略需要分红率字段支撑，当前仅能用行业和估值做低置信筛选。", [
        f"行业：{industry}，PE(TTM) {pe if pe is not None else '未知'}。",
        "当前数据接口尚未映射连续分红和股息率字段。",
    ], ["缺少股息率、派息率、自由现金流覆盖数据。"], "补充分红数据前只作为候选观察，不作为红利买入依据。", ["不要把低估值等同高股息。", "不要忽视分红不可持续风险。"], f))

    strategy = _STRATEGY_BY_ID["event_driven"]
    has_mda = bool(f.get("mda_preview"))
    score = 48 + (8 if abs(ch5) > 8 else 0) + (6 if has_mda else -4)
    views.append(_base_view(strategy, score, 0.5, f"{name}事件驱动视角当前依赖新闻/公告催化补充，价格异动仅提供线索。", [
        f"5日涨跌幅 {changes[5]}，MD&A记录{'可用' if has_mda else '不可用'}。",
        "请核对新闻和公告中的事件日期。",
    ], ["缺少明确事件日期和公告类型时，事件交易胜率低。"], "等待公告、业绩预告或产业催化明确后再制定事件窗口。", ["不要把单纯波动误判为事件催化。", "不要在事件落地后追逐兑现行情。"], {"technical": t, "fundamentals": f}))

    strategy = _STRATEGY_BY_ID["flow_confluence"]
    score = 50 + (18 if flow_pos else -14) + (8 if volr > 1.1 else -4) + (6 if ch20 > 0 else -6)
    views.append(_base_view(strategy, score, 0.7 if flow.get("rows") else 0.42, f"{name}主力5日净流入 {_compact_value(main_flow, digits=0)}，与量价{'形成一定配合' if score >= 60 else '尚未共振'}。" if main_flow is not None else f"{name}主力资金数据不足，请补充近5日资金流。", [
        f"资金流缓存 {_compact_value(flow.get('rows'), digits=0)} 条，最近日期 {flow.get('latest_date') or '未知'}。",
        f"主力5日净流入 {_compact_value(main_flow, digits=0)}，量能比 {volume_ratio}。",
    ], ["资金流数据存在口径与时滞。", "单一路资金不能替代价格结构。"], "资金继续流入且价格不滞涨时才提高策略权重。", ["不要只看单日净流入。", "不要忽视放量滞涨背离。"], {"flow": flow, "technical": t}))

    strategy = _STRATEGY_BY_ID["sector_rotation"]
    score = 50 + (10 if ch60 > 0 else -8) + (8 if flow_pos else -4) + (5 if industry else -5)
    views.append(_base_view(strategy, score, 0.52, f"{name}行业轮动视角归属 {industry}，需要结合行业指数相对强弱进一步确认。", [
        f"个股60日表现 {changes[60]}，资金5日净流入 {_compact_value(main_flow, digits=0)}。",
        f"本地基础库行业字段：{industry}。",
    ], ["尚未接入完整行业指数相对排名。"], "结合申万行业 K 线与资金流排名后再判断轮动强弱。", ["不要只凭个股走势推断行业轮动。", "不要忽略行业拥挤度。"], {"industry": industry, "technical": t, "flow": flow}))

    strategy = _STRATEGY_BY_ID["thematic_growth"]
    theme_blob = f"{industry} {f.get('mda_preview') or ''}"
    theme_keywords = ("AI", "人工智能", "算力", "数据", "芯片", "半导体", "机器人", "低空", "出海", "国产", "创新", "新能源", "储能")
    theme_hits = [kw for kw in theme_keywords if kw.lower() in theme_blob.lower()]
    score = 46 + min(len(theme_hits), 4) * 5 + (8 if ch60 > 0 else -5) + (6 if flow_pos else -4) + (5 if f.get("mda_preview") else -4)
    views.append(_base_view(strategy, score, 0.56, f"{name}主题成长视角关注产业叙事、政策/技术催化与趋势验证，当前主题线索{'较多' if theme_hits else '仍需补充'}。", [
        f"命中主题关键词：{('、'.join(theme_hits[:5]) if theme_hits else '暂无明确主题关键词')}。",
        f"60日表现 {changes[60]}，主力5日净流入 {_compact_value(main_flow, digits=0)}。",
        f"行业/业务线索：{str(industry)[:24]}。",
    ], ["主题交易容易受情绪与拥挤度影响。", "叙事兑现前后波动会显著放大。"], "优先观察主题是否有持续订单、业绩或政策验证，再结合趋势与资金确认。", ["不要把热点词等同业绩兑现。", "不要在主题高潮期忽略估值和回撤。"], {"industry": industry, "mda_preview": f.get("mda_preview"), "technical": t, "flow": flow}))

    large_cap = bool(market_cap and market_cap >= 30_000_000_000)
    mid_large_cap = bool(market_cap and market_cap >= 10_000_000_000)
    stable_trend = trend_good >= 2 and ch20 > 0
    strategy = _STRATEGY_BY_ID["mutual_fund_crowding"]
    score = 42 + (14 if large_cap else 6 if mid_large_cap else -8) + (12 if stable_trend else -5) + (8 if super5 + large5 > 0 else -5) + (6 if pe and 10 <= pe <= 60 else -4 if pe and pe > 100 else 0)
    views.append(_base_view(strategy, score, 0.5, f"{name}公募基金抱团视角关注大市值、行业景气、趋势稳定和机构订单共振，当前抱团线索{'较强' if score >= 60 else '仍需持仓数据验证'}。", [
        f"总市值 {market_cap if market_cap is not None else '未知'}，行业 {industry}。",
        f"20日/60日涨跌幅 {changes[20]} / {changes[60]}，趋势确认项 {trend_count}。",
        f"超大单+大单5日净流入 {_compact_value(combined_flow, digits=0)}，PE(TTM) {pe if pe is not None else '未知'}。",
    ], ["当前未直连基金季报重仓明细，抱团仅为代理判断。", "抱团股在业绩或流动性拐点时可能出现一致性撤退。"], "优先等待基金持仓/机构调研/北向配置数据进一步确认，再把它作为中期策略权重。", ["不要把上涨后的大市值股自动等同公募抱团。", "不要忽视拥挤交易导致的踩踏风险。"], {"technical": t, "flow": flow, "fundamentals": f, "market_institution": market_inst}))

    policy_industry = any(x in str(industry) for x in ("银行", "证券", "保险", "非银", "能源", "电力", "通信", "半导体", "军工", "央企", "国企"))
    strategy = _STRATEGY_BY_ID["national_team_policy"]
    score = 40 + (14 if large_cap else -5) + (10 if policy_industry else 0) + (8 if ch60 >= 0 else -5) + (6 if north_net and north_net > 0 else -3 if north_net and north_net < 0 else 0)
    views.append(_base_view(strategy, score, 0.42, f"{name}国家队/政策资金视角更适合观察权重、金融、央国企或关键产业链标的，当前政策资金线索{'可观察' if score >= 55 else '偏弱或缺证据'}。", [
        f"行业/属性线索：{industry}，大市值属性{'成立' if large_cap else '不明显'}。",
        f"北向市场代理净流入 {north_net if north_net is not None else '未知'}，两融变化 {margin_change if margin_change is not None else '未知'}。",
        "国家队持仓通常来自定期股东披露，实时资金流只能作为弱代理。",
    ], ["国家队持仓披露滞后，不能用日内资金流直接确认。", "政策托底与个股上涨之间并非一一对应。"], "把它作为底部稳定性和政策方向观察项，等待十大股东、ETF放量或公告数据确认。", ["不要把大盘权重股都当成国家队买入。", "不要根据传闻做短线追高。"], {"technical": t, "flow": flow, "fundamentals": f, "market_institution": market_inst}))

    hot_money_setup = ch5 > 5 and volr > 1.2 and (pos or 0) > 55
    strategy = _STRATEGY_BY_ID["hot_money_dragon_tiger"]
    score = 38 + (18 if hot_money_setup else -4) + (10 if flow_pos else -8) + (8 if small5 < 0 and super5 + large5 > 0 else 0) + (6 if ch20 > 0 else -4)
    views.append(_base_view(strategy, score, 0.48 if flow.get("rows") else 0.34, f"{name}游资龙头视角关注短线强度、题材弹性、量能放大和龙虎榜席位，当前{'有情绪交易线索' if score >= 60 else '暂未形成典型游资结构'}。", [
        f"5日涨跌幅 {changes[5]}，60日位置 {position}，量能比 {volume_ratio}。",
        f"主力5日净流入 {_compact_value(main_flow, digits=0)}，小单5日净流入 {_compact_value(small_flow, digits=0)}。",
        "龙虎榜/知名营业部数据尚未接入个股级实时验证。",
    ], ["游资策略对情绪周期和隔日承接高度敏感。", "高位放量不一定是接力，也可能是兑现。"], "只有在题材、盘口承接和资金继续强化时短线观察，隔日不及预期应快速降权。", ["不要在连续加速后无计划追板。", "不要把单日大单流入当成游资锁仓。"], {"technical": t, "flow": flow, "fundamentals": f}))

    flow_divergence = (super5 + large5 > 0 and small5 > 0) or (super5 + large5 < 0 and small5 < 0)
    strategy = _STRATEGY_BY_ID["quant_liquidity"]
    score = 45 + (14 if volr > 1.5 else 6 if volr > 1.15 else -4) + (8 if abs(ch5) <= 12 else -5) + (7 if flow_divergence else 0) + (5 if 25 <= (pos or 50) <= 85 else -3)
    views.append(_base_view(strategy, score, 0.44, f"{name}量化流动性视角关注成交活跃、波动可控和订单结构分歧，当前{'适合做流动性观察' if score >= 58 else '量化线索一般'}。", [
        f"量能比 {volume_ratio}，5日涨跌幅 {changes[5]}，60日位置 {position}。",
        f"大单系5日净流入 {_compact_value(combined_flow, digits=0)}，小单5日净流入 {_compact_value(small_flow, digits=0)}。",
        "当前未接入逐笔/订单簿，量化策略只能用日线流动性代理。",
    ], ["高频/量化真实信号需要逐笔、盘口和成交分布，日线代理误差较大。"], "作为交易拥挤度和短周期波动提示，不单独作为方向判断。", ["不要把高换手自动理解为量化买入。", "不要用日线代理替代真实微观结构数据。"], {"technical": t, "flow": flow}))

    strategy = _STRATEGY_BY_ID["northbound_institution"]
    score = 45 + (10 if large_cap else -4) + (10 if ch20 > 0 else -6) + (8 if north_net and north_net > 0 else -6 if north_net and north_net < 0 else 0) + (5 if pe and pe < 60 else -3 if pe and pe > 100 else 0)
    views.append(_base_view(strategy, score, 0.46 if market_inst.get("north_rows") else 0.32, f"{name}北向机构配置视角关注大中市值、行业景气、估值可解释和外资市场风险偏好，当前{'有配置跟踪价值' if score >= 58 else '配置证据不足'}。", [
        f"北向市场净流入 {north_net if north_net is not None else '未知'}，缓存样本 {_compact_value(market_inst.get('north_rows'), digits=0)} 条。",
        f"总市值 {market_cap if market_cap is not None else '未知'}，PE(TTM) {pe if pe is not None else '未知'}。",
        f"20日表现 {changes[20]}，行业 {industry}。",
    ], ["当前是市场级北向代理，尚非个股沪深港通持股变动。", "外资配置会受汇率、全球风险偏好和指数权重影响。"], "接入个股北向持股后再提高置信度；当前只用于中期配置偏好的弱确认。", ["不要把北向市场净流入等同个股被外资买入。", "不要忽略汇率和海外风险偏好变化。"], {"technical": t, "flow": flow, "fundamentals": f, "market_institution": market_inst}))

    calendar = bundle.get("economic_calendar") or {}
    query = f"{bundle.get('symbol', '')} {bundle.get('stock_name', '')} {f.get('industry') or ''}"
    return [_apply_calendar_context(_apply_knowledge_context(
        _observed_view(v, bundle.get("stock_evidence") or {}), query=" ".join([query, v["strategy"], *strategy_workspace_service.get_profile(v["strategy_id"])["evidence_focus"]]),
        as_of=bundle.get("as_of"),
    ), calendar) for v in views]


async def generate_strategy_views(symbol: str, strategy: str | None = None, as_of: str | None = None) -> dict[str, Any]:
    want = None
    if strategy:
        key = strategy.strip()
        want = _STRATEGY_BY_ID.get(key) or _STRATEGY_BY_NAME.get(key)
        if not want:
            raise ValueError(f"未知策略：{strategy}")
    bundle = await collect_signal_bundle(symbol, as_of=as_of)
    views = _score_views(bundle)
    for view in views:
        view["detailed_analysis"]["data_limitations"].extend(bundle.get("data_limitations") or [])
        public = bundle.get("public_data") or {}
        detail = view["detailed_analysis"]
        evidence = bundle.get("stock_evidence") or {}
        for api, info in (view.get("metadata") or {}).get("evidence_versions", {}).items():
            local_day = datetime.fromtimestamp(info["observed_at"], _MARKET_TZ).date()
            detail.setdefault("sources", []).append({"title": f"{api} · {info['date']} · 获取于 {local_day}",
                                                     "publisher": "Tushare", "revision_id": info["revision_id"]})
        detail["data_limitations"].extend(evidence.get("issues") or [])
        detail["data_limitations"].extend(public.get("limitations") or [])
        for item in (public.get("items") or [])[:2]:
            detail.setdefault("sources", []).append({"source_id": item["source_id"], "title": item["title"],
                "url": item["source_url"], "publisher": item["source"], "citation": item["citation"], "revision_id": item["revision_id"]})
            detail.setdefault("signal_checks", []).append(f"[{item['source_id']}] {item['title']}；统计期 {item['period']}；值 {item['value']} {item['unit'] or ''}（背景资料，不改变规则评分）")
    if want:
        views = [v for v in views if v["strategy_id"] == want["id"]]
    bullish = sum(1 for v in views if v["direction"] == "bullish")
    bearish = sum(1 for v in views if v["direction"] == "bearish")
    neutral = sum(1 for v in views if v["direction"] == "neutral")
    avg_score = round(sum(v["score"] for v in views) / len(views), 1) if views else 50
    return {
        "symbol": bundle["symbol"],
        "stock_name": bundle["stock_name"],
        "as_of": bundle.get("as_of"),
        "source": {
            "adapter": "TransactionAgent",
            "mode": "rule_based_data_aligned",
            "kline_source": bundle.get("kline_source"),
            "data_as_of": bundle.get("data_as_of"),
            "resources": resources_status(),
        },
        "signals": bundle,
        "strategies": views,
        "summary": {
            "bullish_count": bullish,
            "neutral_count": neutral,
            "bearish_count": bearish,
            "average_score": avg_score,
            "dominant_direction": _direction(_clamp_score(avg_score)),
            "strategy_count": len(views),
            "knowledge_item_count": len({
                (item.get("origin"), item.get("id"), str(item.get("version")))
                for view in views for item in view.get("knowledge_context") or []
            }),
        },
    }
