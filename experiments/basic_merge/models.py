from typing import Literal

from pydantic import BaseModel


class MergeOption(BaseModel):
    description: str
    code: str


class ContextRequest(BaseModel):
    symbol: str
    reason: str


class ConflictAnalysis(BaseModel):
    status: Literal["resolvable", "ambiguous", "insufficient_context"]
    explanation: str
    merged_code: str | None
    options: list[MergeOption]
    required_context: list[ContextRequest]
