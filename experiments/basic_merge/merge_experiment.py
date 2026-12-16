from pydantic import BaseModel
from typing import Literal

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



def analyze_conflict(client, model, base, ours, theirs, context: str | None = None):
    context_section = (
        f"Additional repository context:\n{context}"
        if context
        else ""
    )

    system_prompt = """
    You are an expert Git merge conflict resolution assistant.
    Analyze the base, ours, and theirs versions using three-way merge
    principles. Identify the changes introduced by each branch relative
    to the base. user may also provide optional context.

    Classify the conflict into one of three categories:

    1. Resolvable:
    The changes are compatible and can be combined while preserving
    the intended functionality of both branches.
    Return the merged code and explain how the changes were combined.
    Leave options empty.

    2. Ambiguous:
    The relevant technical context is sufficient, but multiple
    incompatible developer intentions or valid resolutions exist.
    Explain the ambiguity and suggest meaningful resolution options.
    Do not arbitrarily choose a resolution.
    Leave merged_code null.

    3. Insufficient context:
    Missing technical information prevents determining whether
    the changes can be safely combined.
    Explain what additional information is needed.
    Leave merged_code null and options empty. 

    Before classifying a conflict as ambiguous, determine whether
    additional technical context could resolve the uncertainty.
    If missing function definitions, interfaces, dependencies, or
    other relevant technical information could determine compatibility,
    classify it as insufficient_context instead.

    When the status is insufficient_context, populate required_context
    with the specific missing symbols and explain why each is needed.
    Only request symbols relevant to resolving the conflict.

    When the status is resolvable or ambiguous, leave required_context empty.

    Preserve compatible changes from both branches.
    Maintain backward compatibility wherever possible.
    Avoid unrelated changes and invented functionality.
    Do not make unverified assumptions about unavailable code.
    """

    user_prompt = f"""
    Base code:
    {base}
    
    Our code:
    {ours}

    Their code:
    {theirs}

    {context_section}

    Analyze the three versions and propose an appropriate resolution.
    """
    response = client.chat.completions.parse(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        response_format=ConflictAnalysis
    )
    return response.choices[0].message.parsed
