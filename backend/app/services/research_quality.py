"""Synthetic, versioned news fixtures. Never activate a draft or analyze customer archives."""
import asyncio
from collections import Counter
from datetime import datetime
import json
import time
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.config import settings
from app.schemas.analysis import ImpactResult, RelevanceResult
from app.services import earnings_analysis as dispatch, impact_analyzer, llm_client, prompt_registry
from app.services.market_time import SHANGHAI_TZ
from app.storage import sqlite_bootstrap

SUITE = "news-cn-v1"
LIMIT = 24
CASES = (
    ("合同签署", "测试公司澄岭设备公告，签署 2 亿元轨道交通设备供货合同，预计分两年交付。", True),
    ("合同终止", "澄岭设备公告，客户取消已签订的供货合同，尚未交付部分金额为 9000 万元。", True),
    ("同名误报", "澄岭风景区开展新年活动，游客可在山下租借滑雪设备。", False),
    ("行情复述", "澄岭设备今日收盘涨幅 1.5%，成交金额 2000 万元。", False),
)
_SCHEMA = """
CREATE TABLE quality_runs (
  uid INTEGER NOT NULL, id TEXT NOT NULL, day TEXT NOT NULL, started REAL NOT NULL,
  calls INTEGER NOT NULL DEFAULT 0, result TEXT NOT NULL, PRIMARY KEY(uid,id));
CREATE INDEX quality_day ON quality_runs(uid,day);
"""
ISSUES = {"miss": "漏报", "false_positive": "误报", "invalid": "格式或引用未通过",
          "passed": "通过", "failed": "请求失败"}


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    draft: str | None = Field(default=None, max_length=20000, min_length=1)
    expected_version: str = Field(min_length=1, max_length=64)
    input_rate: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)
    output_rate: float | None = Field(default=None, ge=0, le=100000, allow_inf_nan=False)


def _db():
    return sqlite_bootstrap.connection(settings.data_dir / "quality.sqlite3", _SCHEMA)


def _today():
    return datetime.now(SHANGHAI_TZ).date().isoformat()


def _used(db, uid):
    return db.execute("SELECT COALESCE(SUM(calls),0) FROM quality_runs WHERE uid=? AND day=?",
                      (uid, _today())).fetchone()[0]


def fixtures():
    for i, (label, text, expected) in enumerate(CASES):
        for impact in ([False, True] if i < 2 else [False]):
            stock = {"stock_code": "600001.SS", "stock_name": "澄岭设备", "main_business": "轨道交通设备制造"}
            if impact:
                stock.update(information_value=True, relevance_type="direct", relevance_score=95)
            payload = {"news": {"title": text, "content": text, "published_at": "2025-03-31", "source": "合成样本"},
                       "stocks": [stock], "context": {"evidence_sources": [{"source_id": "N0", "text": text, "title": text}]}}
            yield {"name": label + (" · 引用" if impact else " · 相关性"), "expected": expected,
                   "prompt": "stock_impact_analysis" if impact else "news_relevance", "payload": payload}


def _version(snapshot):
    return prompt_registry.text_hash(json.dumps(snapshot["versions"], sort_keys=True))


def dashboard(uid):
    snapshot = prompt_registry.snapshot_prompts()
    status = dispatch.get_model_status(uid)
    with _db() as db:
        records = [json.loads(r[0]) for r in db.execute(
            "SELECT result FROM quality_runs WHERE uid=? ORDER BY started DESC LIMIT 20", (uid,))]
        return {"cases": [{"name": c["name"], "title": c["payload"]["news"]["title"],
                           "expected": c["expected"]} for c in fixtures()],
                "version": _version(snapshot), "model": status.get("model"), "configured": status["configured"],
                "used": _used(db, uid), "limit": LIMIT, "suite": SUITE, "runs": records}


def _messages(snapshot, case):
    model = ImpactResult if case["prompt"] == "stock_impact_analysis" else RelevanceResult
    return impact_analyzer.analysis_messages(case["prompt"], case["payload"], model, ["600001.SS"], snapshot)


def grade(case, raw):
    model = ImpactResult if case["prompt"] == "stock_impact_analysis" else RelevanceResult
    try:
        parsed = llm_client.parse_array_response(raw)
        row, = impact_analyzer.validate_analysis_rows(parsed, model, ["600001.SS"], case["payload"])
    except (ValueError, TypeError, AttributeError, RecursionError):
        return "invalid"
    if model is RelevanceResult:
        hit = row["information_value"] and row["relevance_type"] != "weak" and row["relevance_score"] >= 60
        if hit != case["expected"]:
            return "false_positive" if hit else "miss"
    return "passed"


def _save(uid, result):
    with _db() as db:
        db.execute("UPDATE quality_runs SET result=? WHERE uid=? AND id=?",
                   (json.dumps(result, ensure_ascii=False), uid, result["id"]))


def _count(uid, identifier, day):
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        if day != _today() or _used(db, uid) >= LIMIT:
            raise dispatch.EarningsError("budget", "评测额度不足或已跨日")
        db.execute("UPDATE quality_runs SET calls=calls+1 WHERE uid=? AND id=?", (uid, identifier))


async def evaluate(uid, body):
    snapshot = prompt_registry.snapshot_prompts()
    if _version(snapshot) != body.expected_version:
        raise ValueError("提示词版本已变化，请刷新后重试")
    if body.draft:
        snapshot["prompts"]["news_relevance"] = prompt_registry.validate_prompt("news_relevance", body.draft)
    credentials = dispatch._credentials(uid)
    day = _today()
    result = {"id": str(body.id), "started": time.time(), "suite": SUITE, "draft": bool(body.draft),
              "model": credentials["model"], "base_version": body.expected_version,
              "version": prompt_registry.text_hash(json.dumps(snapshot["prompts"], sort_keys=True, ensure_ascii=False)),
              "items": [], "status": "incomplete", "counts": {}, "cost": None,
              "input_rate": body.input_rate, "output_rate": body.output_rate}
    with _db() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM quality_runs WHERE uid=? AND id=?", (uid, result["id"])).fetchone():
            raise ValueError("此批评测已提交，请查看历史结果")
        if _used(db, uid) + len(list(fixtures())) > LIMIT:
            raise ValueError("今天已无完整一批的评测额度")
        db.execute("INSERT INTO quality_runs(uid,id,day,started,result) VALUES(?,?,?,?,?)",
                   (uid, result["id"], day, result["started"], json.dumps(result)))
    for case in fixtures():
        started, usage = time.monotonic(), {}
        try:
            state = await asyncio.wait_for(dispatch.request_model(
                uid, credentials, _messages(snapshot, case)[0]["content"], case["payload"],
                lambda: _count(uid, result["id"], day), lambda raw: grade(case, raw), usage,
                operation="quality_evaluation"), timeout=100)
        except (dispatch.EarningsError, asyncio.TimeoutError):
            state = "failed"
        result["items"].append({"name": case["name"], "status": ISSUES[state], "code": state,
                                "ms": round((time.monotonic() - started) * 1000), **usage})
        result["counts"] = dict(Counter(row["code"] for row in result["items"]))
        _save(uid, result)
        if state == "failed":
            break
    items = result["items"]
    result["status"] = "failed" if result["counts"].get("failed") else "completed"
    result["tokens"] = sum(r["total_tokens"] for r in items) if all("total_tokens" in r for r in items) else None
    if (body.input_rate is not None and body.output_rate is not None
            and all("prompt_tokens" in r and "completion_tokens" in r for r in items)):
        result["cost"] = round(sum(r["prompt_tokens"] * body.input_rate + r["completion_tokens"] * body.output_rate
                                   for r in items) / 1_000_000, 6)
    _save(uid, result)
    return result


def promptfoo_config(uid):
    """Portable, key-free CLI config. Credentials stay in the CLI environment."""
    snapshot = prompt_registry.snapshot_prompts()
    model = dispatch.get_model_status(uid).get("model") or "replace-with-model"
    tests = []
    for case in fixtures():
        tests.append({"description": case["name"], "vars": {
            "messages": json.dumps(_messages(snapshot, case), ensure_ascii=False),
            "source": case["payload"]["news"]["title"], "target": "yes" if case["expected"] else "no",
            "kind": case["prompt"]},
            "assert": [{"type": "javascript", "value": """
const rows = typeof output === 'string' ? JSON.parse(output) : output;
if (!Array.isArray(rows) || rows.length !== 1 || rows[0].stock_code !== '600001.SS') return false;
const r = rows[0];
if (context.vars.kind === 'news_relevance') {
  if (typeof r.information_value !== 'boolean' || !Number.isInteger(r.relevance_score)) return false;
  return (r.information_value && r.relevance_type !== 'weak' && r.relevance_score >= 60) === (context.vars.target === 'yes');
}
return Array.isArray(r.evidence) && r.evidence.length > 0 &&
  r.evidence.every(e => e.source_id === 'N0' && e.quote && context.vars.source.includes(e.quote));
"""}]})
    return {"description": SUITE + " " + _version(snapshot)[:12], "prompts": ["{{messages}}"],
            "providers": ["openai:chat:" + model], "tests": tests}
