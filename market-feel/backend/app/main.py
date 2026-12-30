from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from app.domain import DistributionResponse, MarketFeelSnapshot
from app.service import MarketFeelService
from app.store import SnapshotStore
from app.web import attach_frontend


def _default_db_path() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "market_feel.sqlite3"


def create_app(service: MarketFeelService | None = None, *, enable_scheduler: bool | None = None) -> FastAPI:
    selected_service = service or MarketFeelService(
        SnapshotStore(os.getenv("MARKET_FEEL_DB_PATH", str(_default_db_path())))
    )
    scheduler_enabled = (
        enable_scheduler
        if enable_scheduler is not None
        else os.getenv("MARKET_FEEL_ENABLE_SCHEDULER", "1").strip().lower() not in {"0", "false", "no"}
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(selected_service.scheduler()) if scheduler_enabled else None
        yield
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="A股体感卡 API", version="1.0.0", lifespan=lifespan)
    origins = [
        item.strip()
        for item in os.getenv("MARKET_FEEL_CORS_ORIGINS", "http://127.0.0.1:5176,http://localhost:5176").split(",")
        if item.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/market-feel/latest", response_model=MarketFeelSnapshot)
    def latest() -> MarketFeelSnapshot:
        value = selected_service.latest()
        if value is None:
            raise HTTPException(status_code=404, detail="暂无行情快照")
        return value

    @app.get("/api/v1/market-feel/history", response_model=list[MarketFeelSnapshot])
    def history(limit: int = Query(30, ge=1, le=365)) -> list[MarketFeelSnapshot]:
        return selected_service.history(limit)

    @app.get("/api/v1/market-feel/snapshots/{snapshot_id}", response_model=MarketFeelSnapshot)
    def snapshot(snapshot_id: str) -> MarketFeelSnapshot:
        value = selected_service.get(snapshot_id)
        if value is None:
            raise HTTPException(status_code=404, detail="快照不存在")
        return value

    @app.get(
        "/api/v1/market-feel/snapshots/{snapshot_id}/distribution",
        response_model=DistributionResponse,
    )
    def distribution(snapshot_id: str) -> DistributionResponse:
        value = selected_service.distribution(snapshot_id)
        if value is None:
            raise HTTPException(status_code=404, detail="快照分布不存在")
        return value

    attach_frontend(app, selected_service)
    app.state.market_feel_service = selected_service
    return app


app = create_app()
