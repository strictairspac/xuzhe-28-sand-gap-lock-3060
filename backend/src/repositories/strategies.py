from contextlib import contextmanager

from sqlalchemy import and_, or_, select, text, update

from src.constants import Action, StrategyStatus, TrialStatus, TrialVerdict
from src.database import engine
from src.domain.strategy import BASELINE_DEFINITION, definition_of
from src.encoding import new_id, now_ms
from src.models import strategies, trial_rows, trials
from src.repositories.audit import record


SWITCH_LOCK = "lock_strategy_switch"


@contextmanager
def switch_guard():
    """Serialize every operation that reads or moves the in-use lock method.

    A plain ``SELECT ... WHERE status = 'approved' FOR UPDATE`` takes a range
    lock on the status index, and switch/enqueue lock rows in opposite orders,
    which deadlocks when two rollouts overlap. A single advisory mutex makes
    the whole read-verify-swap sequence run one at a time instead.

    Yields a connection inside a transaction. The mutex is held across the
    COMMIT, so a waiter cannot read the pre-switch in-use row from a snapshot
    taken before the previous switch landed. MySQL's REPEATABLE READ snapshot
    is established at the first consistent read, which happens *after* the
    mutex is acquired, so the waiting transaction sees the committed switch.
    """
    with engine.connect() as connection:
        mysql = connection.dialect.name == "mysql"
        acquired = False
        try:
            if mysql:
                # GET_LOCK is session-scoped, so it survives the rollback below
                # and the subsequent commit, serializing the next waiter until
                # this transaction is durable. Ending the autobegun transaction
                # also guarantees the real one gets a fresh read view.
                acquired = connection.execute(
                    text("SELECT GET_LOCK(:name, 15)"), {"name": SWITCH_LOCK}
                ).scalar() == 1
                connection.rollback()
                if not acquired:
                    raise RuntimeError("Timed out waiting for the lock-method switch mutex")
            with connection.begin():
                yield connection
        finally:
            if acquired:
                connection.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": SWITCH_LOCK})
                connection.rollback()



def ensure_baseline():
    """Guarantee exactly one in-use lock method exists for pinned enqueues."""
    with switch_guard() as connection:
        live = connection.execute(
            select(strategies.c.id).where(strategies.c.status == StrategyStatus.APPROVED)
        ).first()
        if live is not None:
            return
        connection.execute(strategies.insert().values(
            id=new_id(), label="初始锁法", definition=BASELINE_DEFINITION.as_dict(),
            status=StrategyStatus.APPROVED, created_at_ms=now_ms(), approved_at_ms=now_ms(),
        ))


def in_use():
    with engine.connect() as connection:
        row = connection.execute(
            select(strategies).where(strategies.c.status == StrategyStatus.APPROVED)
        ).mappings().first()
        return _present(row)


def get_strategy(strategy_id: str):
    with engine.connect() as connection:
        row = connection.execute(
            select(strategies).where(strategies.c.id == strategy_id)
        ).mappings().first()
        return _present(row)


def list_strategies(limit: int, offset: int):
    query = select(strategies).order_by(strategies.c.created_at_ms.desc(), strategies.c.id.desc())
    with engine.connect() as connection:
        return [_present(row) for row in connection.execute(query.limit(limit).offset(offset)).mappings()]


def create_candidate(label: str, definition: dict, actor: str):
    row = {
        "id": new_id(), "label": label, "definition": definition,
        "status": StrategyStatus.CANDIDATE, "created_at_ms": now_ms(), "approved_at_ms": None,
    }
    with engine.begin() as connection:
        connection.execute(strategies.insert().values(**row))
        record(connection, actor, Action.STRATEGY_CANDIDATE, row["id"])
    return _present(row)


def _present(row):
    if row is None:
        return None
    value = dict(row)
    value["definition"] = definition_of(value["definition"]).as_dict()
    return value


def switch_candidate(candidate_id: str, actor: str) -> dict:
    """Atomically retire the in-use lock method and approve the candidate.

    The switch is only allowed when a passing trial exists that was measured
    against the *currently* in-use method. Two concurrent switches therefore
    cannot both commit: the second sees a different in-use method and its
    trial is declared stale.
    """
    with switch_guard() as connection:
        current = connection.execute(
            select(strategies).where(strategies.c.status == StrategyStatus.APPROVED)
        ).mappings().first()
        candidate = connection.execute(
            select(strategies).where(strategies.c.id == candidate_id).with_for_update()
        ).mappings().first()
        if candidate is None:
            return {"ok": False, "status": 404, "reason": "strategy_not_found",
                    "message": "候选锁法不存在"}
        if candidate["status"] != StrategyStatus.CANDIDATE:
            return {"ok": False, "status": 409, "reason": "not_a_candidate",
                    "message": "只有候选锁法可以切换", "strategy_id": candidate_id}
        if current is None:
            return {"ok": False, "status": 409, "reason": "no_in_use",
                    "message": "当前没有在用锁法", "strategy_id": candidate_id}
        latest = connection.execute(
            select(trials).where(
                trials.c.candidate_id == candidate_id,
                trials.c.status.in_([TrialStatus.PASSED, TrialStatus.FAILED, TrialStatus.STALE]),
            ).order_by(trials.c.created_at_ms.desc(), trials.c.id.desc())
        ).mappings().first()
        if latest is None:
            return {"ok": False, "status": 409, "reason": "not_verified",
                    "message": "候选锁法尚未实测完成", "strategy_id": candidate_id}
        if latest["in_use_id"] != current["id"]:
            connection.execute(update(trials).where(trials.c.id == latest["id"]).values(
                status=TrialStatus.STALE, finished_at_ms=now_ms(),
            ))
            return {"ok": False, "status": 409, "reason": "in_use_changed",
                    "message": "在用锁法已变更，旧版实测失效，请重新实测",
                    "strategy_id": candidate_id, "trial_id": latest["id"]}
        if latest["status"] != TrialStatus.PASSED:
            mismatches = _mismatches(connection, latest["id"])
            return {"ok": False, "status": 409, "reason": "trial_not_passed",
                    "message": "实测未通过，留用旧版", "strategy_id": candidate_id,
                    "trial_id": latest["id"], "trial_status": latest["status"],
                    "mismatches": mismatches,
                    "mismatch_tickets": sorted({row["ticket"] for row in mismatches})}
        now = now_ms()
        connection.execute(update(strategies).where(strategies.c.id == current["id"]).values(
            status=StrategyStatus.RETIRED,
        ))
        connection.execute(update(strategies).where(strategies.c.id == candidate_id).values(
            status=StrategyStatus.APPROVED, approved_at_ms=now,
        ))
        connection.execute(
            update(trials).where(and_(
                trials.c.in_use_id != candidate_id,
                trials.c.candidate_id != candidate_id,
                or_(trials.c.status == TrialStatus.PASSED, trials.c.status == TrialStatus.RUNNING),
            )).values(status=TrialStatus.STALE, finished_at_ms=now)
        )
        record(connection, actor, Action.STRATEGY_SWITCH, candidate_id)
        return {"ok": True, "status": 200, "reason": "switched",
                "message": "已切换到新锁法", "strategy_id": candidate_id,
                "previous_in_use_id": current["id"]}


def _mismatches(connection, trial_id: str):
    query = select(trial_rows).where(
        trial_rows.c.trial_id == trial_id, trial_rows.c.verdict == TrialVerdict.MISMATCH,
    ).order_by(trial_rows.c.protocol, trial_rows.c.ticket)
    return [dict(row) for row in connection.execute(query).mappings()]
