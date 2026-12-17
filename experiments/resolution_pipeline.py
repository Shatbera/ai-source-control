import logging

from experiments.basic_merge.merge_experiment import analyze_conflict
from experiments.basic_merge.models import ConflictAnalysis
from experiments.repository_inspection.retrieval_router import retrieve_context
from experiments.repository_inspection.symbol_index import SymbolIndex


logger = logging.getLogger(__name__)


def resolve_conflict(
    client, model, repo_path, base, ours, theirs, *,
    symbol_index: SymbolIndex | None = None,
    conflict_path: str | None = None,
) -> ConflictAnalysis:
    analysis = analyze_conflict(client, model, base, ours, theirs)
    logger.debug("Initial analysis\n%s", analysis.model_dump_json(indent=2))

    if analysis.status != "insufficient_context" or not analysis.required_context:
        return analysis

    logger.debug("Retrieval requests\n%s", ", ".join(f"{request.type} {request.query!r}" for request in analysis.required_context))
    context = retrieve_context(repo_path, symbol_index, analysis.required_context, conflict_path=conflict_path)
    logger.debug("Retrieved context\n%s", context or "(none)")

    if not context:
        return analysis

    return analyze_conflict(client, model, base, ours, theirs, context=context)
