from sqlalchemy import Engine

from .inputs import Payload
from .probe import run
from .protocols import handoff
from .sandbox import ticket_table
from .strategy import StrategyDefinition


def compute(payload: Payload, db: Engine, definition: StrategyDefinition):
    left, right, late = payload.left_ticket, payload.right_ticket, payload.late_ticket
    with ticket_table(db, left, right) as table:
        results = [run(db, table, definition, item, left, right, late) for item in payload.protocols]
    return {"late_ticket": late, "replays": results, "handoff": handoff(results)}
