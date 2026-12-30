from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.deps.auth import get_current_user
from app.services import portfolio
from app.storage import portfolio_store
from app.storage.users_store import UserRecord

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])
User = Annotated[UserRecord, Depends(get_current_user)]


@router.get("")
def overview(user: User, mode: Literal["holdings", "watchlist"] = "holdings"):
    return portfolio.overview(user.id, mode)


@router.post("/trades", status_code=201)
def record(user: User, body: portfolio_store.Trade):
    try:
        return portfolio_store.record(user.id, body)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/trades/{identifier}")
def void(user: User, identifier: UUID):
    try:
        portfolio_store.void(user.id, identifier)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, "交易记录不存在") from exc
    return {"ok": True}


@router.get("/brief")
def brief(user: User, offset: Literal["0", "1"] = "0"):
    from datetime import timedelta
    from app.schemas.tracking import today
    from app.services import daily_brief

    return daily_brief.build(user.id, today() - timedelta(days=int(offset)))


@router.get("/screens/{screen_id}/review")
def screen_review(user: User, screen_id: str, horizon: int = 20):
    from app.services import factor_review

    if horizon not in (5, 10, 20):
        raise HTTPException(422, "观察期须为 5、10、20 个交易日")
    try:
        return factor_review.review(user.id, screen_id, horizon)
    except KeyError as exc:
        raise HTTPException(404, "未找到选股方案") from exc
