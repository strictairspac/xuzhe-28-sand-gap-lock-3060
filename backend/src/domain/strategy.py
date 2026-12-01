from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator


Protocol = Literal["rr_range", "rc_range", "rr_point"]
PROTOCOLS: tuple[str, ...] = ("rr_range", "rc_range", "rr_point")
Isolation = Literal["READ UNCOMMITTED", "READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"]
Predicate = Literal["range", "point"]


class ProtocolSpec(BaseModel):
    """One lock method: which isolation level the session uses and what the
    FOR UPDATE predicate covers.

    ``range`` locks the whole ``left..right`` interval (gap included), ``point``
    locks only the left anchor ticket.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    isolation: Isolation
    predicate: Predicate


class StrategyDefinition(BaseModel):
    """A complete snapshot of the lock method set (one spec per protocol)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    protocols: dict[Protocol, ProtocolSpec]

    @model_validator(mode="after")
    def every_protocol_is_defined(self):
        if set(self.protocols) != set(PROTOCOLS):
            raise ValueError("锁法版本必须完整定义 rr_range、rc_range、rr_point")
        return self

    def isolation(self, protocol: str) -> str:
        return self.protocols[protocol].isolation

    def predicate(self, protocol: str) -> str:
        return self.protocols[protocol].predicate

    def as_dict(self) -> dict:
        return self.model_dump(mode="json")


# The lock method in force before any rollout. It is what the original single
# strategy did: RR range, RC range, and an RR point lock on the left anchor.
BASELINE_DEFINITION = StrategyDefinition.model_validate({
    "protocols": {
        "rr_range": {"isolation": "REPEATABLE READ", "predicate": "range"},
        "rc_range": {"isolation": "READ COMMITTED", "predicate": "range"},
        "rr_point": {"isolation": "REPEATABLE READ", "predicate": "point"},
    },
})


def definition_of(raw: dict) -> StrategyDefinition:
    return StrategyDefinition.model_validate(raw)
