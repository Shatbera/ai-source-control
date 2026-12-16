import logging

from experiments.basic_merge.merge_experiment import analyze_conflict
from experiments.basic_merge.models import ConflictAnalysis
from experiments.repository_inspection.symbol_search import retrieve_context


logger = logging.getLogger(__name__)


def resolve_conflict(client, model, repo_path, base, ours, theirs) -> ConflictAnalysis:
    analysis = analyze_conflict(client, model, base, ours, theirs)
    logger.debug("Initial analysis\n%s", analysis.model_dump_json(indent=2))

    if analysis.status != "insufficient_context" or not analysis.required_context:
        return analysis

    logger.debug("Requested symbols\n%s", ", ".join(request.symbol for request in analysis.required_context))
    context = retrieve_context(repo_path, analysis.required_context)
    logger.debug("Retrieved context\n%s", context or "(none)")

    if not context:
        return analysis

    return analyze_conflict(client, model, base, ours, theirs, context=context)
