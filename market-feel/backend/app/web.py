from __future__ import annotations

import html
import os
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.service import MarketFeelService


_META_TITLE = re.compile(r'<meta property="og:title" content="[^"]*"\s*/?>')
_META_DESCRIPTION = re.compile(r'<meta property="og:description" content="[^"]*"\s*/?>')
_TITLE = re.compile(r"<title>.*?</title>", re.DOTALL)


def _default_frontend_dist() -> Path:
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _render_index(template: str, service: MarketFeelService, snapshot_id: str | None = None) -> str:
    snapshot = service.get(snapshot_id) if snapshot_id else service.latest()
    title = "A股体感卡"
    description = "中证全指与全 A 个股涨跌分布"
    if snapshot is not None and snapshot.snapshot_id != "demo":
        title = f"{snapshot.verdict.title}｜A股体感卡"
        description = (
            f"{snapshot.benchmark.name} {snapshot.benchmark.pct:+.2f}%，"
            f"全A中位数 {snapshot.breadth.median_pct:+.2f}%，"
            f"上涨占比 {snapshot.breadth.up_ratio:.0%}。"
        )
    safe_title = html.escape(title, quote=True)
    safe_description = html.escape(description, quote=True)
    rendered = _TITLE.sub(f"<title>{safe_title}</title>", template, count=1)
    rendered = _META_TITLE.sub(f'<meta property="og:title" content="{safe_title}" />', rendered, count=1)
    rendered = _META_DESCRIPTION.sub(
        f'<meta property="og:description" content="{safe_description}" />', rendered, count=1
    )
    return rendered


def attach_frontend(app: FastAPI, service: MarketFeelService) -> None:
    dist = Path(os.getenv("MARKET_FEEL_FRONTEND_DIST", str(_default_frontend_dist()))).resolve()
    index_path = dist / "index.html"
    if not index_path.is_file():
        return
    template = index_path.read_text(encoding="utf-8")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def frontend_index() -> HTMLResponse:
        return HTMLResponse(_render_index(template, service))

    @app.get("/s/{snapshot_id}", response_class=HTMLResponse, include_in_schema=False)
    def frontend_share(snapshot_id: str) -> HTMLResponse:
        return HTMLResponse(_render_index(template, service, snapshot_id))

    app.mount("/", StaticFiles(directory=dist, html=True), name="market-feel-frontend")
