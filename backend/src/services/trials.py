import logging

from src.constants import TrialVerdict
from src.database import engine
from src.domain.inputs import Payload
from src.domain.probe import run
from src.domain.sandbox import ticket_table
from src.domain.strategy import definition_of
from src.repositories.trials import claim_next, finish


logger = logging.getLogger(__name__)


def compare(payload: Payload, db, in_use_definition, candidate_definition):
    """Replay every protocol against the *same* prepared ticket table, once
    with the in-use lock method and once with the candidate, then record
    whether the candidate caused a ticket to be blocked that used to be
    insertable, or opened a gap the in-use method used to reserve."""
    left, right, late = payload.left_ticket, payload.right_ticket, payload.late_ticket
    in_use = definition_of(in_use_definition)
    candidate = definition_of(candidate_definition)
    rows = []
    with ticket_table(db, left, right) as table:
        for protocol in payload.protocols:
            used = run(db, table, in_use, protocol, left, right, late)
            tried = run(db, table, candidate, protocol, left, right, late)
            rows.append({
                "protocol": protocol,
                "ticket": late,
                "in_use_outcome": used["outcome"],
                "in_use_code": used["mysql_code"],
                "candidate_outcome": tried["outcome"],
                "candidate_code": tried["mysql_code"],
                "verdict": TrialVerdict.MATCH if used["outcome"] == tried["outcome"] else TrialVerdict.MISMATCH,
            })
    return rows


def execute_next() -> bool:
    claimed = claim_next()
    if claimed is None:
        return False
    try:
        rows = compare(
            Payload.model_validate(claimed["payload"]), engine,
            claimed["in_use_definition"], claimed["candidate_definition"],
        )
    except Exception:
        logger.exception("Strategy trial failed for %s", claimed["id"])
        finish(claimed["id"], claimed["claim"], claimed["actor"], None,
               error="Trial calculation failed. See worker logs.")
    else:
        finish(claimed["id"], claimed["claim"], claimed["actor"], rows)
    return True
