from sqlalchemy import and_, or_, select, update

from src.constants import LEASE_MS, MAX_ATTEMPTS, Action, StrategyStatus, TrialStatus, TrialVerdict
from src.database import engine
from src.domain.strategy import definition_of
from src.encoding import new_id, now_ms
from src.models import inputs, strategies, trial_rows, trials
from src.repositories.audit import record
from src.repositories.strategies import switch_guard


def enqueue(candidate_id: str, batch_id: str, actor: str) -> dict:
    """Pin the trial to the lock method in use *at queue time*."""
    with switch_guard() as connection:
        batch = connection.execute(
            select(inputs.c.id).where(inputs.c.id == batch_id)
        ).first()
        candidate = connection.execute(
            select(strategies).where(strategies.c.id == candidate_id).with_for_update()
        ).mappings().first()
        current = connection.execute(
            select(strategies).where(strategies.c.status == StrategyStatus.APPROVED)
        ).mappings().first()
        if batch is None:
            return {"ok": False, "status": 404, "reason": "batch_not_found", "message": "批次不存在"}
        if candidate is None:
            return {"ok": False, "status": 404, "reason": "strategy_not_found", "message": "候选锁法不存在"}
        if current is None:
            return {"ok": False, "status": 409, "reason": "no_in_use", "message": "当前没有在用锁法"}
        if candidate["status"] != StrategyStatus.CANDIDATE:
            return {"ok": False, "status": 409, "reason": "not_a_candidate",
                    "message": "只有候选锁法可以实测", "strategy_id": candidate_id}
        if candidate_id == current["id"]:
            return {"ok": False, "status": 409, "reason": "same_as_in_use",
                    "message": "候选锁法与在用锁法相同，无法对比", "strategy_id": candidate_id}
        row = {
            "id": new_id(), "batch_id": batch_id, "in_use_id": current["id"],
            "candidate_id": candidate_id, "actor": actor, "status": TrialStatus.QUEUED,
            "created_at_ms": now_ms(), "attempts": 0,
        }
        connection.execute(trials.insert().values(**row))
        record(connection, actor, Action.STRATEGY_TRIAL, row["id"])
        candidate_definition = candidate["definition"]
    row["definition"] = definition_of(candidate_definition).as_dict()
    return {"ok": True, "status": 202, "trial": public_trial(row)}


def claim_next():
    with engine.begin() as connection:
        now = now_ms()
        claimable = or_(
            trials.c.status == TrialStatus.QUEUED,
            and_(trials.c.status == TrialStatus.RUNNING, trials.c.lease_at_ms <= now),
        )
        row = connection.execute(
            select(trials).where(claimable).order_by(trials.c.created_at_ms, trials.c.id)
            .limit(1).with_for_update(skip_locked=True)
        ).mappings().first()
        if row is None:
            return None
        if row["attempts"] >= MAX_ATTEMPTS:
            connection.execute(trials.update().where(trials.c.id == row["id"]).values(
                status=TrialStatus.FAILED, finished_at_ms=now, claim=None, lease_at_ms=None,
                error="Execution lease expired repeatedly",
            ))
            record(connection, row["actor"], Action.STRATEGY_TRIAL, row["id"])
            return None
        claim = new_id()
        connection.execute(trials.update().where(trials.c.id == row["id"]).values(
            status=TrialStatus.RUNNING, attempts=row["attempts"] + 1, claim=claim, lease_at_ms=now + LEASE_MS,
        ))
        payload = connection.execute(
            select(inputs.c.payload).where(inputs.c.id == row["batch_id"])
        ).scalar_one()
        in_use = connection.execute(
            select(strategies.c.definition).where(strategies.c.id == row["in_use_id"])
        ).scalar_one()
        candidate = connection.execute(
            select(strategies.c.definition).where(strategies.c.id == row["candidate_id"])
        ).scalar_one()
        return {
            "id": row["id"], "claim": claim, "actor": row["actor"], "batch_id": row["batch_id"],
            "payload": payload, "in_use_id": row["in_use_id"], "candidate_id": row["candidate_id"],
            "in_use_definition": in_use, "candidate_definition": candidate,
        }


def finish(trial_id: str, claim: str, actor: str, rows, error=None) -> bool:
    with engine.begin() as connection:
        current = connection.execute(
            select(trials).where(trials.c.id == trial_id).with_for_update()
        ).mappings().first()
        if current is None or current["claim"] != claim or current["status"] != TrialStatus.RUNNING:
            return False
        live = connection.execute(
            select(strategies.c.id).where(strategies.c.status == StrategyStatus.APPROVED)
        ).scalar_one_or_none()
        stale = error is None and live != current["in_use_id"]
        if error is None and rows is not None and not all(row["verdict"] == TrialVerdict.MATCH for row in rows):
            error = "Candidate lock method disagreed with the in-use method."
        if stale:
            outcome = TrialStatus.STALE
            error = "In-use lock method changed during the trial; rerun the measurement."
        elif error is None:
            outcome = TrialStatus.PASSED
        else:
            outcome = TrialStatus.FAILED
        connection.execute(trials.update().where(trials.c.id == trial_id).values(
            status=outcome, finished_at_ms=now_ms(), claim=None, lease_at_ms=None, error=error,
        ))
        if rows is not None:
            connection.execute(trial_rows.insert(), [
                {"id": new_id(), "trial_id": trial_id, **row} for row in rows
            ])
        record(connection, actor, Action.STRATEGY_TRIAL, trial_id)
        return True


def get_trial(trial_id: str):
    return _trial_query(trials.c.id == trial_id)


def list_trials(candidate_id: str | None, limit: int, offset: int):
    query = select(trials)
    if candidate_id is not None:
        query = query.where(trials.c.candidate_id == candidate_id)
    query = query.order_by(trials.c.created_at_ms.desc(), trials.c.id.desc())
    with engine.connect() as connection:
        return [public_trial(dict(row)) for row in connection.execute(query.limit(limit).offset(offset)).mappings()]


def _trial_query(condition):
    with engine.connect() as connection:
        row = connection.execute(select(trials).where(condition)).mappings().first()
        if row is None:
            return None
        value = public_trial(dict(row))
        rows = connection.execute(
            select(trial_rows).where(trial_rows.c.trial_id == value["id"])
            .order_by(trial_rows.c.protocol, trial_rows.c.ticket)
        ).mappings()
        value["rows"] = [dict(item) for item in rows]
        value["mismatch_tickets"] = sorted({item["ticket"] for item in value["rows"] if item["verdict"] == TrialVerdict.MISMATCH})
        return value


def stale_trials(candidate_id: str | None, limit: int, offset: int):
    query = select(trials).where(trials.c.status == TrialStatus.STALE)
    if candidate_id is not None:
        query = query.where(trials.c.candidate_id == candidate_id)
    query = query.order_by(trials.c.finished_at_ms.desc(), trials.c.id.desc())
    with engine.connect() as connection:
        return [public_trial(dict(row)) for row in connection.execute(query.limit(limit).offset(offset)).mappings()]


def public_trial(row: dict) -> dict:
    keys = ("id", "batch_id", "in_use_id", "candidate_id", "status",
            "created_at_ms", "finished_at_ms", "attempts", "error")
    return {key: row.get(key) for key in keys}
