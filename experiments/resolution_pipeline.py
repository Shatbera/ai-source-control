import logging

from experiments.basic_merge.merge_experiment import analyze_conflict
from experiments.basic_merge.models import ConflictAnalysis
from experiments.embeddings.semantic_search import RepositorySearch
from experiments.repository_inspection.retrieval_router import retrieve_context
from experiments.repository_inspection.symbol_index import SymbolIndex


logger = logging.getLogger(__name__)


def resolve_conflict(
    client, model, repo_path, base, ours, theirs, *,
    symbol_index: SymbolIndex | None = None,
    conflict_path: str | None = None,
    semantic_index: RepositorySearch | None = None,
    max_analysis_calls: int = 3,
) -> ConflictAnalysis:
    """Analyze the conflict with a budget of one to three calls, including the first."""
    if not isinstance(max_analysis_calls, int) or not 1 <= max_analysis_calls <= 3:
        raise ValueError("max_analysis_calls must be an integer from 1 to 3")

    analysis = analyze_conflict(client, model, base, ours, theirs)
    logger.debug("Initial analysis\n%s", analysis.model_dump_json(indent=2))
    attempted_requests = set()
    seen_evidence = set()
    context_parts = []

    for call_number in range(2, max_analysis_calls + 1):
        if analysis.status != "insufficient_context":
            break

        requests = []
        for request in analysis.required_context:
            query = request.query.strip()
            key = (request.type, query)
            if query and key not in attempted_requests:
                attempted_requests.add(key)
                requests.append(request)
        if not requests:
            break

        logger.debug("Retrieval requests\n%s", ", ".join(f"{request.type} {request.query!r}" for request in requests))
        context = retrieve_context(
            repo_path, symbol_index, requests, conflict_path=conflict_path,
            semantic_index=semantic_index, seen_evidence=seen_evidence,
        )
        logger.debug("Retrieved context\n%s", context or "(none)")
        if not context or not context.strip():
            break

        context_parts.append(context)
        analysis = analyze_conflict(client, model, base, ours, theirs, context="\n\n".join(context_parts))
        logger.debug("Analysis call %d\n%s", call_number, analysis.model_dump_json(indent=2))

    return analysis
