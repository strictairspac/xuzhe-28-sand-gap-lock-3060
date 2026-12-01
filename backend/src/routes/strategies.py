from fastapi import APIRouter, Depends, HTTPException, Query

from src.repositories.strategies import (
    create_candidate, get_strategy, in_use, list_strategies, switch_candidate,
)
from src.repositories.trials import enqueue as enqueue_trial, get_trial, list_trials, stale_trials
from src.schemas.strategies import StrategyCreate, SwitchRequest, TrialCreate
from src.security.access import Actor, actor, can_write


router = APIRouter(prefix="/api/strategies", tags=["strategies"])


def _refuse(result: dict):
    raise HTTPException(result["status"], {key: value for key, value in result.items()
                                           if key not in {"ok", "status"}})


@router.get("", dependencies=[Depends(actor)])
def index(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": list_strategies(limit, offset), "limit": limit, "offset": offset}


@router.get("/in-use", dependencies=[Depends(actor)])
def current_in_use():
    value = in_use()
    if value is None:
        raise HTTPException(409, "No lock method is in use")
    return value


@router.post("", status_code=201)
def create(body: StrategyCreate, current: Actor = Depends(can_write)):
    return create_candidate(body.label, body.definition.as_dict(), current.email)


@router.get("/{strategy_id}", dependencies=[Depends(actor)])
def detail(strategy_id: str):
    value = get_strategy(strategy_id)
    if value is None:
        raise HTTPException(404, "Strategy not found")
    return value


@router.post("/{strategy_id}/trials", status_code=202)
def start_trial(strategy_id: str, body: TrialCreate, current: Actor = Depends(can_write)):
    if body.candidate_id != strategy_id:
        raise HTTPException(400, "candidate_id must match the path strategy")
    result = enqueue_trial(strategy_id, body.batch_id, current.email)
    if not result["ok"]:
        _refuse(result)
    return result["trial"]


@router.get("/{strategy_id}/trials", dependencies=[Depends(actor)])
def trials(strategy_id: str, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    if get_strategy(strategy_id) is None:
        raise HTTPException(404, "Strategy not found")
    return {"items": list_trials(strategy_id, limit, offset), "limit": limit, "offset": offset}


@router.get("/{strategy_id}/trials/stale", dependencies=[Depends(actor)])
def stale(strategy_id: str, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": stale_trials(strategy_id, limit, offset), "limit": limit, "offset": offset}


@router.get("/{strategy_id}/trials/{trial_id}", dependencies=[Depends(actor)])
def trial(strategy_id: str, trial_id: str):
    value = get_trial(trial_id)
    if value is None or value["candidate_id"] != strategy_id:
        raise HTTPException(404, "Trial not found")
    return value


@router.post("/{strategy_id}/switch")
def switch(strategy_id: str, body: SwitchRequest, current: Actor = Depends(can_write)):
    if body.candidate_id != strategy_id:
        raise HTTPException(400, "candidate_id must match the path strategy")
    result = switch_candidate(strategy_id, current.email)
    if not result["ok"]:
        _refuse(result)
    return result
