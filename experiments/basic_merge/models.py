from typing import Literal

from pydantic import BaseModel, Field


class MergeOption(BaseModel):
    description: str
    code: str


class ContextRequest(BaseModel):
    type: Literal["definition", "text_search", "semantic_search"]
    query: str = Field(description=(
        "For definition, one exact bare or qualified symbol name. "
        "For text_search, the literal identifier or phrase Git should match verbatim. "
        "For semantic_search, a natural-language description of the behavior or concept to find. "
        "Give only the query text, without instructions, quotes, or an explanation."
    ))
    reason: str = Field(description="Explain why the information retrieved by this query is needed.")


class ConflictAnalysis(BaseModel):
    status: Literal["resolvable", "ambiguous", "insufficient_context"]
    explanation: str
    merged_code: str | None
    options: list[MergeOption]
    required_context: list[ContextRequest]
