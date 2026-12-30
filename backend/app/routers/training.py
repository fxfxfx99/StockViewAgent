"""Authenticated practice API. Only administrators can trigger shared data collection."""
from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from app.deps.auth import get_current_user, require_admin
from app.services import training, training_history
from app.storage.training_session_store import SessionConflict, SessionNotFound
from app.storage.users_store import UserRecord

logger = logging.getLogger(__name__)


def _no_store(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(prefix="/api/training", tags=["training"], dependencies=[Depends(_no_store)])
User = Annotated[UserRecord, Depends(get_current_user)]
Admin = Annotated[UserRecord, Depends(require_admin)]
Interval = Literal["1d", "5m"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class NewSession(Body):
    mode: Literal["blind", "custom"]
    interval: Interval
    days: int
    initial_cash: int = 100000
    t_plus_one: bool = True
    symbol: str | None = None
    start_date: str | None = None


class Retry(Body):
    retry_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class Finish(Body):
    version: int = Field(ge=0)


class Decision(Finish):
    target: float | None
    note: str = Field(default="", max_length=500)


class Supplement(Body):
    symbol: str
    interval: Interval


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except SessionNotFound:
        raise HTTPException(404, "找不到该训练记录。") from None
    except SessionConflict:
        raise HTTPException(409, "本局进度已变化，请刷新后继续。") from None
    except ValueError as exc:
        if fn is training.play:
            raise HTTPException(400, "该步无法结算，进度已保留。") from None
        raise HTTPException(400, str(exc)) from None
    except Exception:
        # The global exception handler includes str(exc), which could identify the sample.
        logger.exception("训练请求未完成 function=%s", fn.__name__)
        raise HTTPException(500, "训练服务暂时不可用，请稍后重试。") from None


@router.get("/coverage")
def coverage(user: User, symbol: str | None = None):
    return _call(training_history.coverage, symbol)


@router.post("/enable")
def enable(user: Admin):
    return _call(training_history.ensure_enabled)


@router.post("/collect")
def supplement(body: Supplement, user: Admin):
    return _call(training_history.request_symbol, body.symbol, body.interval)


@router.post("/sessions")
def start(body: NewSession | Retry, user: User):
    if isinstance(body, Retry):
        return _call(training.create, user.id, retry_id=body.retry_id)
    if body.initial_cash not in (100000, 1000000):
        raise HTTPException(400, "初始资金可选 10 万或 100 万元。")
    if body.days not in ((20, 60, 120) if body.interval == "1d" else (1, 2, 5)):
        raise HTTPException(400, "请选择与训练周期对应的交易天数。")
    if body.interval == "1d" and not body.t_plus_one:
        raise HTTPException(400, "日线训练仅支持 T+1。")
    if body.mode == "custom":
        if not body.symbol:
            raise HTTPException(400, "请选择训练股票。")
    elif body.symbol or body.start_date:
        raise HTTPException(400, "随机盲练不接受指定股票或日期。")
    return _call(training.create, user.id, **body.model_dump())


@router.get("/sessions")
def history(user: User):
    return _call(training.history, user.id)


@router.get("/sessions/{session_id}")
def resume(session_id: str, user: User):
    return _call(training.get, user.id, session_id)


@router.get("/sessions/{session_id}/review")
def review(session_id: str, user: User):
    return _call(training.review, user.id, session_id)


@router.post("/sessions/{session_id}/step")
def step(session_id: str, body: Decision, user: User):
    if body.target not in (None, 0, 0.25, 0.5, 0.75, 1):
        raise HTTPException(400, "请选择有效的目标仓位。")
    return _call(training.play, user.id, session_id, **body.model_dump())


@router.post("/sessions/{session_id}/finish")
def finish(session_id: str, body: Finish, user: User):
    return _call(training.play, user.id, session_id, finish=True, version=body.version)
