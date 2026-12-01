import logging

from src.database import engine
from src.domain.engine import compute
from src.domain.inputs import Payload
from src.domain.strategy import definition_of
from src.encoding import canonical
from src.repositories.runs import claim_next, finish
from src.repositories.strategies import get_strategy


logger = logging.getLogger(__name__)


def execute_next() -> bool:
    claimed = claim_next()
    if claimed is None:
        return False
    run_id, claim, actor, payload, strategy_id = claimed
    try:
        strategy = get_strategy(strategy_id)
        if strategy is None:
            raise LookupError(f"Pinned lock method {strategy_id} is missing")
        evidence = compute(Payload.model_validate(payload), engine, definition_of(strategy["definition"]))
        canonical(evidence)
    except Exception:
        logger.exception("Domain calculation failed for run %s", run_id)
        finish(run_id, claim, actor, error="Business calculation failed. See worker logs.")
    else:
        if not finish(run_id, claim, actor, evidence=evidence):
            logger.warning("Ignoring result for expired claim on %s", run_id)
    return True
