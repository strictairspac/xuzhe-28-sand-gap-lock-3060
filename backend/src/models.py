from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, ForeignKey, Index, Integer, MetaData, String, Table, Text,
    UniqueConstraint,
)


metadata = MetaData()
users = Table(
    "users", metadata,
    Column("email", String(160), primary_key=True),
    Column("role", String(16), nullable=False),
    Column("password_hash", String(256), nullable=False),
)
inputs = Table(
    "input_batches", metadata,
    Column("id", String(36), primary_key=True),
    Column("label", String(100), nullable=False),
    Column("owner", String(160), ForeignKey("users.email"), nullable=False),
    Column("checksum", String(64), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("is_demo", Boolean, nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
)
strategies = Table(
    "lock_strategies", metadata,
    Column("id", String(36), primary_key=True),
    Column("label", String(100), nullable=False),
    Column("definition", JSON, nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("approved_at_ms", BigInteger),
    Index("strategies_status", "status"),
)
trials = Table(
    "strategy_trials", metadata,
    Column("id", String(36), primary_key=True),
    Column("batch_id", String(36), ForeignKey("input_batches.id"), nullable=False),
    Column("in_use_id", String(36), ForeignKey("lock_strategies.id"), nullable=False),
    Column("candidate_id", String(36), ForeignKey("lock_strategies.id"), nullable=False),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("finished_at_ms", BigInteger),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("claim", String(36)),
    Column("lease_at_ms", BigInteger),
    Column("error", Text),
    Index("trials_claim_order", "status", "created_at_ms"),
    Index("trials_batch_order", "batch_id", "created_at_ms"),
)
trial_rows = Table(
    "strategy_trial_rows", metadata,
    Column("id", String(36), primary_key=True),
    Column("trial_id", String(36), ForeignKey("strategy_trials.id"), nullable=False),
    Column("protocol", String(16), nullable=False),
    Column("ticket", Integer, nullable=False),
    Column("in_use_outcome", String(16), nullable=False),
    Column("in_use_code", Integer),
    Column("candidate_outcome", String(16), nullable=False),
    Column("candidate_code", Integer),
    Column("verdict", String(16), nullable=False),
    UniqueConstraint("trial_id", "protocol", "ticket", name="trial_row_unique"),
    Index("trial_rows_verdict", "trial_id", "verdict"),
)
runs = Table(
    "runs", metadata,
    Column("id", String(36), primary_key=True),
    Column("input_id", String(36), ForeignKey("input_batches.id"), nullable=False),
    Column("strategy_id", String(36), nullable=False),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("finished_at_ms", BigInteger),
    Column("attempts", Integer, nullable=False),
    Column("claim", String(36)),
    Column("lease_at_ms", BigInteger),
    Column("error", Text),
    Index("runs_claim_order", "status", "created_at_ms"),
)
results = Table(
    "run_evidence", metadata,
    Column("run_id", String(36), ForeignKey("runs.id"), primary_key=True),
    Column("checksum", String(64), nullable=False),
    Column("evidence", JSON, nullable=False),
)
audits = Table(
    "audit_events", metadata,
    Column("id", String(36), primary_key=True),
    Column("actor", String(160), ForeignKey("users.email"), nullable=False),
    Column("action", String(24), nullable=False),
    Column("subject", String(36), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Index("audit_created", "created_at_ms"),
)
