from pydantic import BaseModel, ConfigDict, Field

from src.domain.strategy import StrategyDefinition


class StrategyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=100)
    definition: StrategyDefinition


class _Target(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(min_length=36, max_length=36)


class TrialCreate(_Target):
    batch_id: str = Field(min_length=36, max_length=36)


class SwitchRequest(_Target):
    pass
