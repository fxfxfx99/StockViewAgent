from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.deps.auth import get_current_user
from app.services import stock_picker_agent_service, stock_picker_evidence, stock_screener
from app.storage import stock_screener_store as screen_store
from app.schemas.tracking import StrictModel, canonical_symbol
from app.storage import stock_picker_agent_store
from app.storage.users_store import UserRecord

router = APIRouter(prefix="/api/stock-picker-agents", tags=["stock-picker-agents"])

class AgentBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    enabled: bool = True
    definition: dict[str, Any] = Field(default_factory=dict)

class RunBody(BaseModel): symbols: list[str] = Field(default_factory=list, max_length=30)

@router.get("")
def list_agents(user: Annotated[UserRecord, Depends(get_current_user)]): return {"items": stock_picker_agent_store.list_agents(user.id)}

@router.post("")
def create_agent(body: AgentBody, user: Annotated[UserRecord, Depends(get_current_user)]): return stock_picker_agent_store.create_agent(user.id, body.model_dump())

@router.put("/{agent_id}")
def update_agent(agent_id: str, body: AgentBody, user: Annotated[UserRecord, Depends(get_current_user)]):
    out = stock_picker_agent_store.update_agent(user.id, agent_id, body.model_dump())
    if not out: raise HTTPException(404, "选股 Agent 不存在")
    return out

@router.delete("/{agent_id}")
def delete_agent(agent_id: str, user: Annotated[UserRecord, Depends(get_current_user)]):
    if not stock_picker_agent_store.delete_agent(user.id, agent_id): raise HTTPException(404, "选股 Agent 不存在")
    return {"ok": True}

@router.post("/{agent_id}/run")
async def run_agent(agent_id: str, body: RunBody, user: Annotated[UserRecord, Depends(get_current_user)]):
    try: return await stock_picker_agent_service.run_agent(user.id, agent_id, body.symbols)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc

@router.get("/runs/history")
def list_runs(user: Annotated[UserRecord, Depends(get_current_user)], limit: int = Query(30, ge=1, le=100)): return {"items": stock_picker_agent_store.list_runs(user.id, limit)}


# Keep screen paths distinct from the legacy /{agent_id}/run endpoint.
User = Annotated[UserRecord, Depends(get_current_user)]


class RefreshBody(StrictModel):
    symbol: str = Field(min_length=1, max_length=20)
    groups: list[str] = Field(min_length=1, max_length=6)


def _screen_call(function, *args):
    try:
        return function(*args)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/screens")
def list_screens(user: User):
    return stock_screener.describe(user.id)


@router.post("/screens")
def create_screen(body: stock_screener.Definition, user: User):
    return screen_store.save(user.id, body.model_dump())


@router.put("/screens/{screen_id}")
def update_screen(screen_id: str, body: stock_screener.Definition, user: User):
    return _screen_call(screen_store.save, user.id, body.model_dump(), screen_id)


@router.delete("/screens/{screen_id}")
def remove_screen(screen_id: str, user: User):
    _screen_call(screen_store.delete, user.id, screen_id)
    return {"ok": True}


@router.post("/screens/{screen_id}/scan")
def run_screen(screen_id: str, user: User):
    screen = _screen_call(screen_store.get_screen, user.id, screen_id)
    return _screen_call(stock_screener.scan, user.id, screen)


@router.get("/screens/{screen_id}/runs")
def screen_history(screen_id: str, user: User, limit: int = Query(1, ge=1, le=10)):
    _screen_call(screen_store.get_screen, user.id, screen_id)
    return {"items": screen_store.runs(user.id, screen_id, limit)}


@router.post("/screens/evidence")
def update_screen_evidence(body: RefreshBody, user: User):
    if not set(body.groups).issubset(stock_picker_evidence.GROUPS):
        raise HTTPException(400, "未知数据类型")
    return _screen_call(stock_picker_evidence.refresh, user.id, body.symbol, body.groups)


@router.get("/screens/evidence/{symbol}")
def view_screen_evidence(symbol: str, user: User):
    return stock_picker_evidence.for_strategy(_screen_call(canonical_symbol, symbol))
