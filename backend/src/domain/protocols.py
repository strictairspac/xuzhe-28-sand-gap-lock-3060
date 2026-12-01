from sqlalchemy import text

from .strategy import StrategyDefinition


def lock_existing(connection, table, definition: StrategyDefinition, protocol, left, right):
    predicate = "ticket = :left" if definition.predicate(protocol) == "point" else "ticket BETWEEN :left AND :right"
    command = text(
        f"SELECT ticket FROM {table} FORCE INDEX (PRIMARY) WHERE {predicate} ORDER BY ticket FOR UPDATE"
    )
    return list(connection.execute(command, {"left": left, "right": right}).scalars())


def handoff(results):
    if not any(row["outcome"] == "lock_timeout" for row in results):
        return "no_timeout_observed"
    if any(row["protocol"] == "rr_point" and row["outcome"] == "insert_allowed" for row in results):
        return "lock_existing_ticket_when_range_reservation_is_not_required"
    return "wait_for_range_transaction_to_end"
