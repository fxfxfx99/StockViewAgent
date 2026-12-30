"""Physical-page filing index. Optional PP-StructureV3 is only for public PDFs."""
from __future__ import annotations

import asyncio
import base64
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

import httpx
import pypdf

from app.config import settings
from app.services import earnings_analysis as engine

INDEX_VERSION = "filing-sections-v2"
_TABLE = re.compile(r"主要会计数据|现金流量表|资产负债表|合并利润表|财务指标|分行业|分产品|[|\t].*[|\t]")
_HEADING = re.compile(r"^(?:第[一二三四五六七八九十百\d]+[章节]|[一二三四五六七八九十]+[、.]|"
                      r"(?:合并)?(?:资产负债表|利润表|现金流量表)|管理层讨论与分析|重要事项|主要会计数据)")
MAX_BATCH_BYTES = 30 * 1024 * 1024


def parser_version():
    versions = [f"pypdf-{pypdf.__version__}", INDEX_VERSION]
    if settings.earnings_paddle_url:
        versions.append(settings.earnings_paddle_version)
    return "+".join(versions)


def layout_batches(input_path, pages, directory):
    """Only the time/memory limited PDF subprocess touches the page tree."""
    selected = [p["page"] for p in pages if p["status"] in {"no_text", "scan_suspected", "error"}
                or _TABLE.search(p["text"]) or len(re.findall(r"\d[\d,]*\.\d{2}", p["text"])) >= 6]
    if not selected:
        return []
    reader = pypdf.PdfReader(input_path, strict=False)
    batches, size = [], 0
    # PaddleX processes at most ten PDF pages by default. Preserve the original
    # physical page numbers separately from each submitted PDF's local order.
    for i in range(0, len(selected), 10):
        numbers = selected[i:i+10]
        writer = pypdf.PdfWriter()
        for number in numbers:
            writer.add_page(reader.pages[number-1])
        path = Path(directory) / f"{i//10}.pdf"
        writer.write(path)
        size += path.stat().st_size
        if path.stat().st_size > MAX_BATCH_BYTES or size > 3 * MAX_BATCH_BYTES:
            raise ValueError("分批文件超限")
        batches.append(numbers)
    return batches


class _TableText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cells, self.cell = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            value = " ".join("".join(self.cell).split())
            # OCR adds spaces after thousands separators. Normalize only one
            # unambiguous amount in one cell, never join two adjacent amounts.
            if re.fullmatch(r"[-+]?\d{1,3}(?:, *\d{3})+\.\d{2}", value):
                value = value.replace(" ", "")
            # Preserve a missing current-year value so that a later amount
            # cannot slide into the first column during extraction.
            self.cells.append(value or "—")
            self.cell = None
        if tag == "tr" and self.cells:
            self.rows.append(" | ".join(self.cells))
            self.cells = []


def _blocks(result):
    blocks = (result.get("prunedResult") or {}).get("parsing_res_list") or []
    text, tables = [], []
    for block in blocks:
        content = block.get("block_content")
        if not isinstance(content, str) or not content.strip():
            continue
        if block.get("block_label") == "table":
            parser = _TableText()
            parser.feed(content)
            content = "\n".join(parser.rows) or content
            tables.append(content.strip())
        text.append(content.strip())
    if not text:
        markdown = (result.get("markdown") or {}).get("text")
        if isinstance(markdown, str):
            text.append(markdown.strip())
    return "\n".join(text), tables


async def _layout(client, content, numbers):
    url = settings.earnings_paddle_url.strip()
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
            or parts.fragment or parts.query or parts.path.rstrip("/") != "/layout-parsing"):
        raise ValueError("版面服务地址无效")
    payload = {"fileType": 0, "file": base64.b64encode(content).decode("ascii"), "visualize": False}
    async with client.stream("POST", url, json=payload) as response:
        response.raise_for_status()
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > 12 * 1024 * 1024:
                raise ValueError("版面服务响应过大")
            data.extend(chunk)
    parsed = json.loads(data)
    rows = parsed["result"]["layoutParsingResults"]
    if parsed.get("errorCode", 0) or not isinstance(rows, list) or len(rows) != len(numbers):
        raise ValueError("版面服务页数与请求不匹配")
    return {page: _blocks(row) for page, row in zip(numbers, rows)}


def merge_layout(extraction, results):
    warnings = set(extraction["warnings"])
    chars = sum(len(p.get("text", "")) for p in extraction["pages"])
    ocr_pages = list(extraction.get("ocr_pages", []))
    table_pages = list(extraction.get("table_pages", []))
    for page in extraction["pages"]:
        number = page["page"]
        if number not in results:
            continue
        # Include the completion marker in the hashed page data. A valid
        # response can also mean there was no table to append on this page.
        page["layout_checked"] = True
        text, tables = results[number]
        old = page["text"]
        if page["status"] == "text":
            if not tables:
                continue
            text = "\n\n".join([old, *tables])
        if not text.strip():
            continue
        available = min(engine.MAX_PAGE_CHARS, engine.MAX_EXTRACTED_CHARS - chars + len(old))
        if available <= len(old):
            warnings.add("text_limit")
            continue
        if len(text) > available:
            page["truncated"] = True
            warnings.add("page_text_limit")
        actual = text[:available]
        page.update(text=actual, status="text", char_count=len(actual),
                    parser="pypdf+PP-StructureV3" if old and tables and text.startswith(old) else "PP-StructureV3")
        chars += len(actual) - len(old)
        ocr_pages.append(number)
        if tables:
            table_pages.append(number)
    pages = extraction["pages"]
    statuses = {p["status"] for p in pages}
    for status, warning in [("no_text", "pages_without_text"), ("scan_suspected", "scanned_pages_no_ocr"),
                            ("error", "page_extraction_error")]:
        if status not in statuses:
            warnings.discard(warning)
    count = sum(p["status"] == "text" for p in pages)
    extraction.update(ocr_pages=ocr_pages, table_pages=table_pages, text_pages=count, extracted_chars=chars,
                      coverage_ratio=round(count / max(extraction["total_pages"], 1), 4), warnings=sorted(warnings),
                      status="ready" if not warnings and count else "partial" if count else "no_text")


def index_pages(extraction):
    section = ""
    for row in extraction.get("pages", []):
        text = row.get("text", "")
        heading = next((line.strip() for line in text.splitlines() if 2 <= len(line.strip()) <= 64
                        and _HEADING.match(line.strip()) and "..." not in line), "")
        if heading and "目录" not in text[:150]:
            section = heading
        row["section"] = section
        row["table"] = bool(row["page"] in extraction.get("table_pages", []) or _TABLE.search(text))
        row.setdefault("parser", "pypdf")
    extraction["parser_version"] = parser_version()
    extraction["extraction_id"] = engine._hash([extraction["sha256"], parser_version(), extraction.get("pages", [])])
    return extraction


def _resume_layout(data, batches, previous):
    """Reuse complete batches from the same verified, interrupted extraction."""
    if (not previous or "layout_unavailable" not in previous.get("warnings", [])
            or previous.get("parser_version") != parser_version()
            or not data.get("sha256") or data["sha256"] != previous.get("sha256")):
        return 0
    cached = {row["page"]: row for row in previous["pages"] if row.get("layout_checked")}
    count, done = 0, set()
    for numbers in batches:
        if not all(number in cached for number in numbers):
            break
        count += 1
        done.update(numbers)
    if done:
        data["pages"] = [dict(cached[p["page"]]) if p["page"] in done else p for p in data["pages"]]
        for key in ("ocr_pages", "table_pages"):
            data[key] = [n for n in previous.get(key, []) if n in done]
        data["warnings"].extend(w for w in previous["warnings"] if w in {"page_text_limit", "text_limit"})
    return count


async def parse_filing(path, *, previous=None):
    if not settings.earnings_paddle_url:
        return index_pages(await asyncio.to_thread(engine.extract_pdf, path))
    with tempfile.TemporaryDirectory(prefix="filing-layout-") as directory:
        data = await asyncio.to_thread(engine.extract_pdf, path, layout_dir=directory)
        if data.get("status") in {"timeout", "invalid_pdf"}:
            data = await asyncio.to_thread(engine.extract_pdf, path)
            if data.get("pages"):
                data["warnings"].append("layout_unavailable")
        batches = data.pop("layout_batches", [])
        if batches:
            start = _resume_layout(data, batches, previous)
            results = {}
            try:
                # First-time macOS verification of the local inference libraries
                # can take longer than a warm batch. Fail fast on refused ports.
                local = urlsplit(settings.earnings_paddle_url.strip()).hostname in {"127.0.0.1", "::1", "localhost"}
                timeout = httpx.Timeout(420 if local else 120, connect=5 if local else 20)
                async with asyncio.timeout(1200 if local else 600), httpx.AsyncClient(
                    timeout=timeout, follow_redirects=False, trust_env=False
                ) as client:
                    for index, numbers in enumerate(batches[start:], start=start):
                        payload = await asyncio.to_thread((Path(directory) / f"{index}.pdf").read_bytes)
                        results.update(await _layout(client, payload, numbers))
            except (OSError, TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                data["warnings"].append("layout_unavailable")
            merge_layout(data, results)
        if "layout_unavailable" in data.get("warnings", []) and data.get("text_pages"):
            data["status"] = "partial"
        return index_pages(data)


def _terms(query):
    for term in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", query.lower()):
        yield term
        if len(term) > 2 and not term.isascii():
            yield from (term[i:i+2] for i in range(len(term)-1))


def excerpts(report, extraction, query="", limit=16):
    """Rank exact, stable page slices. Unknown questions never get fake matches."""
    terms = set(_terms(query[:200]))
    result = []
    for row in extraction.get("pages", []):
        if row.get("status") != "text":
            continue
        text, section = row["text"], row.get("section", "")
        for offset in range(0, len(text), 800):
            quote = text[offset:offset+940].strip()
            if not quote:
                continue
            lower = quote.lower()
            score = sum((4 if len(t) > 2 else 1) * (2 if t in lower else 1 if t in section.lower() else 0) for t in terms)
            if terms and not score:
                continue
            result.append({"id": f"{report['id']}:{row['page']}:{offset}", "report_id": report["id"],
                           "period": report.get("report_period"), "section": section, "page": row["page"],
                           "parser": row.get("parser", "pypdf"), "table": row.get("table", False),
                           "quote": quote, "score": score})
    result.sort(key=lambda row: -row["score"])
    return result[:limit] if limit else result
