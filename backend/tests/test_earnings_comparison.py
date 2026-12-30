"""Local fixtures only. No upstream filings, OCR server or paid calls."""
import asyncio
import hashlib
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from pypdf import PdfWriter
import pytest

from app.config import settings
from app.deps.auth import get_current_user
from app.routers import earnings, investment_research
from app.services import earnings as service, earnings_compare as compare, earnings_index as index
from app.services import earnings_analysis as engine, investment_research_engine as research
from app.storage import earnings_store as store, investment_research_store as dossiers, users_store


@pytest.fixture
def client(monkeypatch):
    users_store.init_db()
    monkeypatch.setattr(settings, "enable_earnings", True)
    monkeypatch.setattr(settings, "earnings_paddle_url", "")
    monkeypatch.setattr(engine, "_credentials", lambda uid: {"fingerprint": f"test-{uid}", "model": "mock",
                        "base": "https://example.invalid/v1", "key": "test-only"})
    app = FastAPI()
    app.include_router(earnings.router)
    app.include_router(investment_research.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)
    with TestClient(app) as c:
        yield c


def seed(year=2025, *, kind="annual", unit="万元", **kwargs):
    symbol = kwargs.get("symbol", "600519.SS")
    identity = f"fixture:{symbol}:{year}:{kind}:" + str(kwargs)
    row = {"symbol": symbol, "report_period": f"{year}-12-31", "report_year": year, "report_type": kind,
           "title": f"{year}年度报告", "document_kind": "full_report", "published_at": year * 100,
           "identity_key": identity, "pdf_url": f"https://example.invalid/{year}.pdf", **kwargs}
    store.save_discovery(symbol, {"items": [row]})
    report = next(r for r in store.list_reports(symbol) if r["identity_key"] == identity)
    content = b"%PDF-1.7\n" + identity.encode()
    sha = hashlib.sha256(content).hexdigest()
    text = f"第三节 管理层讨论与分析\n{year}年全年营业收入 100{unit}\n{year}年毛利率 12%\n经营现金流净额不明。\n重大风险 产能闲置，承诺履行进展仍待核实。"
    extraction = index.index_pages({"sha256": sha, "status": "ready", "text_pages": 1, "total_pages": 1,
                                    "pages": [{"page": 1, "text": text, "status": "text"}]})
    service._path(sha, "pdf").write_bytes(content)
    service._path(sha, "json").write_text(json.dumps(extraction))
    store.save_document(report["id"], sha, extraction)
    return store.get_report(report["id"])


def path(report, endpoint):
    return f"/api/news/earnings/{report['id']}/{endpoint}"


def test_three_distinct_like_periods_correct_versions_and_blank_cells(client):
    report = seed()
    revised = seed(2024, unit="元", is_revision=True, published_at=202410)
    for year in [2022, 2023, 2024]:
        seed(year)
    seed(2024, kind="q3")
    seed(2024, is_revision=True, published_at=202601)
    seed(2024, published_at=202412, language="en")
    seed(2024, published_at=202413, document_kind="summary")
    seed(2024, symbol="000001.SZ")
    result = client.get(path(report, "comparison")).json()
    assert [r["report_period"] for r in result["documents"]] == ["2025-12-31", "2024-12-31", "2023-12-31"]
    assert result["documents"][1]["id"] == revised["id"]
    assert len(result["rows"]) == 6 and result["rows"][0]["basis_mismatch"]
    assert result["rows"][0]["cells"][1]["evidence"][0]["page"] == 1
    assert result["rows"][1]["cells"] == [None, None, None]
    assert result["rows"][5]["cells"][0]["value"] == "12%"
    assert store.usage(1)["used"] == 0


def test_ocr_columns_preserve_missing_values_and_thousands_separators():
    html = ("<table><tr><td>营业收入</td><td>168, 838, 102, 514.79</td><td>170, 899, 152, 276.34</td></tr>"
            "<tr><td>归母净利润</td><td></td><td>86, 228, 146, 421.62</td><td>74,734,071,550.75</td></tr>"
            "<tr><td>其它</td><td>12.34 50.00</td></tr></table>")
    text, tables = index._blocks({"prunedResult": {"parsing_res_list": [
        {"block_label": "table", "block_content": html}]}})
    assert tables == [text] and "12.34 50.00" in text
    rows = compare._annual_tables(
        {"id": "doc", "report_type": "annual", "report_period": "2025-12-31"},
        [{"id": "ref", "page": 6, "quote": "单位：元\n主要会计数据 | 2025年 | 2024年\n" + text}])
    assert rows["营业收入"]["value"] == "168,838,102,514.79"
    assert "归母净利润" not in rows


def test_layout_pages_split_and_merge_no_physical_page_shift(tmp_path, monkeypatch):
    writer = PdfWriter()
    for _ in range(13):
        writer.add_blank_page(width=100, height=100)
    path = tmp_path / "original.pdf"
    writer.write(path)
    pages = [{"page": n, "status": "text" if n == 1 else "scan_suspected",
              "text": "原始正常文字" if n == 1 else ""} for n in range(1, 14)]
    batches = index.layout_batches(path, pages, tmp_path)
    assert batches == [list(range(2, 12)), [12, 13]]
    monkeypatch.setattr(settings, "earnings_paddle_url", "http://127.0.0.1:8080/layout-parsing")
    async def run():
        async def handler(request):
            assert request.url.path == "/layout-parsing" and "authorization" not in request.headers
            assert json.loads(request.content)["fileType"] == 0
            return httpx.Response(200, json={"errorCode": 0, "result": {"layoutParsingResults": [
                {"prunedResult": {"parsing_res_list": [
                    {"block_label": "table", "block_content": "<table><tr><td>营收</td><td>100</td></tr></table>"}]}},
                {"markdown": {"text": "经营承诺"}}]}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            with pytest.raises(ValueError):
                await index._layout(c, b"%PDF", [1])
            return await index._layout(c, b"%PDF", batches[1])
    data = {"pages": pages, "total_pages": 13, "warnings": ["scanned_pages_no_ocr"]}
    index.merge_layout(data, asyncio.run(run()))
    assert data["ocr_pages"] == [12, 13] and data["table_pages"] == [12]
    assert pages[11]["text"] == "营收 | 100" and pages[12]["text"] == "经营承诺"
    assert pages[0]["text"] == "原始正常文字" and data["status"] == "partial"


def test_import_check_account_stock_version_and_deduplication(client, monkeypatch):
    report = seed()
    found = client.get(path(report, "excerpts"), params={"q": "产能闲置"}).json()
    ref = found["items"][0]
    assert ref["section"] == "第三节 管理层讨论与分析"
    assert not client.get(path(report, "excerpts"), params={"q": "无人机"}).json()["items"]
    body = {"report_id": report["id"], "extraction_id": found["document"]["extraction_id"],
            "excerpt_ids": [ref["id"]], "comparison_anchor_id": report["id"]}
    def target(uid, symbol):
        return dossiers.create_dossier(uid, {"title": "财报研究", "objective": "现金流", "target_type": "stock",
                                             "target_code": symbol})["id"]
    def send(did, **changes):
        return client.post(f"/api/investment-research/dossiers/{did}/earnings", json={**body, **changes})
    chosen = target(1, report["symbol"])
    assert send(target(2, report["symbol"])).status_code == 404
    assert send(target(1, "000001.SZ")).status_code == 409
    assert send(chosen, extraction_id="0" * 64).status_code == 409
    assert send(chosen, excerpt_ids=["forged"]).status_code == 400
    assert send(chosen, text="替换原文").status_code == 422
    saved = send(chosen).json()
    assert saved["metrics"][0]["value"] == "100"
    assert send(chosen).json()["deduplicated"] and len(dossiers.list_materials(1, chosen)) == 1
    assert store.usage(1)["used"] == dossiers.usage(1)["used"] == 0
    monkeypatch.setattr(research.monitoring_engine, "_collect_evidence", lambda _: ([], []))
    dossier = dossiers.get_dossier(1, chosen)
    context = research._prepare(1, dossier, [], [saved], None, "")
    fact = context["evidence"][0]
    assert fact["factual_support"] and fact["page"] == 1 and fact["document_sha"] == report["document_sha"]
    assert not research._prepare(1, {**dossier, "target_code": "000001.SZ"}, [], [saved], None, "")["evidence"]


def mock_chat(monkeypatch, *, bad_at=None):
    calls = []
    original = httpx.AsyncClient
    async def handler(request):
        body = json.loads(request.content)
        assert sum(len(m["content"]) for m in body["messages"]) <= engine.MAX_INPUT_CHARS
        ctx = json.loads(body["messages"][1]["content"])
        count = len(ctx["prior_opinions"])
        calls.append(count)
        key = "wrong" if count == bad_at else "e1"
        topic = ("财务质量", "经营变化", "反面证据", "综合判断")[count]
        value = {"findings": [{"topic": topic, "text": "已披露产能闲置风险。", "evidence_ids": [key, "e2"]}]}
        if count == 0:
            value["metrics"] = [{"name": "营业收入", "value": "100", "unit": "万元",
                                 "period_type": "annual", "evidence_ids": ["e1"]}]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(value)}}],
                                        "usage": {"total_tokens": 100 + count}})
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    return calls


def test_four_stages_atomic_accounting_reuse_and_parser_invalidation(client, monkeypatch):
    report = seed()
    seed(2024)
    calls = mock_chat(monkeypatch)
    for i in range(2):
        assert client.post(path(report, "deep-analysis"), json={"focus": "承诺兑现"}).status_code == 202
        asyncio.run(service.run_cycle())
        job = store.list_jobs(1)[0]
        assert job["status"] == "succeeded", job
        assert job["result"]["reused"] is bool(i)
        assert store.usage(1)["used"] == 4
    assert calls == [0, 1, 2, 3]
    result = store.list_analyses(1, report["id"])[0]["result"]
    assert result["metrics"][0]["report_id"] == report["id"]
    assert result["stages"][2]["usage"]["total_tokens"] == 102
    assert result["evidence"]["e2"]["period"] == "2024-12-31"
    assert not store.list_analyses(2, report["id"])
    original = service._cached_extraction(report)
    old_id = original["extraction_id"]
    original["pages"][0]["text"] += "解析更新"
    assert index.index_pages(original)["extraction_id"] != old_id
    service._path(report["document_sha"], "json").write_text(json.dumps(original))
    client.post(path(report, "deep-analysis"), json={"focus": "承诺兑现"})
    asyncio.run(service.run_cycle())
    assert store.usage(1)["used"] == 8


def test_first_budget_check_and_failed_counterevidence_stop_next_steps(client, monkeypatch):
    report = seed()
    seed(2024)
    calls = mock_chat(monkeypatch, bad_at=2)
    monkeypatch.setattr(settings, "earnings_daily_call_limit", 3)
    client.post(path(report, "deep-analysis"), json={})
    asyncio.run(service.run_cycle())
    assert not calls and store.usage(1)["used"] == 0
    monkeypatch.setattr(settings, "earnings_daily_call_limit", 4)
    client.post(path(report, "deep-analysis"), json={})
    asyncio.run(service.run_cycle())
    job = store.list_jobs(1)[0]
    assert calls == [0, 1, 2] and store.usage(1)["used"] == 3
    assert job["status"] == "failed" and job["result"]["stages"][-1]["status"] == "failed"
    assert not store.list_analyses(1, report["id"])


@pytest.mark.parametrize("patch", [{"value": "999"}, {"value": "-100"}, {"period_type": "single_quarter"},
                                   {"unit": "元"}, {"name": "存货"}])
def test_reject_wrong_value_unit_basis_or_label(patch):
    metric = {"value": "100", "name": "营业收入", "period_type": "annual", "unit": "万元", **patch}
    assert not compare._metric_ok(metric, [{"report_id": "r", "quote": "2025年营业收入 100万元"}],
                                  {"id": "r", "report_period": "2025-12-31", "report_type": "annual"})


def test_insufficient_periods_do_not_spend_a_call(client, monkeypatch):
    report = seed()
    calls = mock_chat(monkeypatch)
    client.post(path(report, "deep-analysis"), json={})
    asyncio.run(service.run_cycle())
    assert not calls and store.usage(1)["used"] == 0
    assert "两期" in store.list_jobs(1)[0]["error"]


def test_interrupted_deep_dispatch_never_replays_automatically(client):
    first, previous = seed(), seed(2024)
    job = store.enqueue(1, first["symbol"], "deep", report_id=first["id"],
                        report_ids=[first["id"], previous["id"]])
    store.claim("worker")
    store.reserve_call(1, job["id"], "worker", stage="finance")
    with pytest.raises(store.EarningsConflict):
        store.reserve_call(1, job["id"], "worker", stage="finance")
    store.recover_interrupted()
    saved = store.get_job(1, job["id"])
    assert saved["status"] == "failed" and saved["result"]["stages"][0]["status"] == "interrupted"
    assert store.claim("next") is None and store.usage(1)["used"] == 1


def test_layout_service_failure_preserves_text(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "earnings_paddle_url", "http://127.0.0.1:8080/layout-parsing")
    def parse(path, *, layout_dir):
        from pathlib import Path
        (Path(layout_dir) / "0.pdf").write_bytes(b"%PDF")
        return {"pages": [{"text": "原表格 100元", "status": "text", "page": 1}],
                "layout_batches": [[1]], "warnings": [], "total_pages": 1, "text_pages": 1, "sha256": "a" * 64}
    async def unavailable(*args):
        raise httpx.ConnectError("unavailable")
    monkeypatch.setattr(engine, "extract_pdf", parse)
    monkeypatch.setattr(index, "_layout", unavailable)
    result = asyncio.run(index.parse_filing(tmp_path / "test.pdf"))
    assert result["status"] == "partial" and result["warnings"] == ["layout_unavailable"]
    assert result["pages"][0]["text"] == "原表格 100元"


def test_another_indicator_number_on_the_same_page_is_not_a_valid_revenue_reference():
    metric = {"value": "20", "name": "营业收入", "period_type": "annual", "unit": "万元"}
    assert not compare._metric_ok(metric, [{"report_id": "r", "quote": "2025年营业收入100万元，归母净利润20万元"}],
                                  {"id": "r", "report_period": "2025-12-31", "report_type": "annual"})


def test_labeled_annual_statement_columns_are_versioned_and_cross_page_units_retained():
    doc = {"id": "current", "report_period": "2025-12-31", "report_type": "annual"}
    def ref(page, quote):
        return {"page": page, "quote": quote, "report_id": "current", "id": f"current:{page}:0"}
    excerpts = [
        ref(6, "单位：元 币种：人民币\n主要会计数据 2025年 2024年 本期比上年同期增减 2023年\n"
               "营业收入 9,005.00 8,008.00 12.45 7,004.00\n归属于上市公司股东的净\n利润 42.75 38.70 10.47 35.00\n"
               "经营活动产生\n的现金流量净\n额\n62.20 58.00 7.24 50.00"),
        ref(10, "主营业务分产品情况 毛利率（%）\n主产品 85.30"),
        ref(50, "合并资产负债表\n2025 年 12 月 31 日\n单位:万元 币种:人民币\n项目 附注 2025 年 12 月 31日 2024年12月31日"),
        ref(51, "应收账款 5 20.00 19.00\n存货 10 700.25 530.22"),
        ref(52, "母公司资产负债表\n应收账款 5 18.00 14.00\n存货 10 18.00 12.00"),
    ]
    actual = compare._literal_metrics(doc, excerpts)
    assert {k: row["value"] for k, row in actual.items()} == {"营业收入": "9,005.00", "归母净利润": "42.75",
            "经营现金流": "62.20", "应收账款": "20.00", "存货": "700.25"}
    assert actual["存货"]["unit"] == "万元" and actual["应收账款"]["period_type"] == "point_in_time"
    assert [r["page"] for r in actual["存货"]["evidence"]] == [50, 51]
    assert not compare._annual_tables({**doc, "report_type": "q3"}, excerpts)
    assert not compare._annual_tables(doc, [ref(6, "单位：元\n主要会计数据 2024年 2025年\n营业收入 7.20 6.30")])
    assert not compare._annual_tables(doc, [excerpts[2], ref(51, "应收账款 5 19.00")])
    assert not compare._annual_tables(doc, [excerpts[2], ref(51, "母公司资产负债表\n存货 10 11.00 12.00")])


def test_deep_output_allows_only_one_complete_json_envelope_and_keeps_reference_checks():
    body = {"findings": [{"topic": "反面证据", "text": "风险仍需跟踪", "evidence_ids": ["e1"]}]}
    raw = json.dumps(body)
    evidence = {"e1": {"period": "2025-12-31", "quote": "风险说明"}}
    def parse(text):
        return compare.validate_stage(text, "counterevidence", {}, evidence)
    assert parse("```json\n" + raw + "\n```")["findings"][0]["topic"] == "反面证据"
    for invalid in ("说明" + raw, "```json\n" + raw, "```json\n" + raw + "\n```尾部", raw.replace("e1", "e2"),
                    '{"findings":[],' + raw[1:]):
        with pytest.raises(engine.EarningsError):
            parse(invalid)


def test_interrupted_layout_resumes_without_duplicate_tables_and_respects_version(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.setattr(settings, "earnings_paddle_url", "http://127.0.0.1:17861/layout-parsing")
    calls = []

    def extract(path, *, layout_dir):
        for i in range(2):
            (Path(layout_dir) / f"{i}.pdf").write_bytes(b"%PDF")
        return {"pages": [{"text": "正文", "status": "text", "page": 1},
                          {"text": "无表格", "status": "text", "page": 2},
                          {"text": "", "status": "no_text", "page": 3}],
                "layout_batches": [[1, 2], [3]], "warnings": ["pages_without_text"],
                "total_pages": 3, "text_pages": 2, "sha256": "a" * 64}

    async def layout(client, payload, numbers):
        calls.append(numbers)
        if len(calls) == 2:
            raise httpx.ReadTimeout("interrupted")
        if numbers == [1, 2]:
            return {1: ("表格", ["表格"]), 2: ("无表格", [])}
        return {3: ("扫描正文", [])}

    monkeypatch.setattr(engine, "extract_pdf", extract)
    monkeypatch.setattr(index, "_layout", layout)
    path = tmp_path / "test.pdf"
    partial = asyncio.run(index.parse_filing(path))
    assert partial["status"] == "partial" and partial["ocr_pages"] == [1]
    final = asyncio.run(index.parse_filing(path, previous=partial))
    assert calls == [[1, 2], [3], [3]]
    assert final["status"] == "ready" and final["warnings"] == []
    assert final["ocr_pages"] == [1, 3] and final["table_pages"] == [1]
    assert final["pages"][0]["text"] == "正文\n\n表格"
    for changes in ({"sha256": "b" * 64}, {"parser_version": "older"}):
        calls.clear()
        asyncio.run(index.parse_filing(path, previous={**partial, **changes}))
        assert calls == [[1, 2], [3]]
