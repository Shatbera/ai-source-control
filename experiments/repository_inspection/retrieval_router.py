from pathlib import Path

from experiments.basic_merge.models import ContextRequest
from experiments.repository_inspection.symbol_index import SymbolIndex, build_symbol_index, search_symbol_in_index
from experiments.repository_inspection.text_search import search_text


def retrieve_context(
    repo_path: str | Path,
    symbol_index: SymbolIndex | None,
    requests: list[ContextRequest],
    *,
    conflict_path: str | None = None,
) -> str:
    sections = []
    queries = dict.fromkeys((request.type, request.query.strip()) for request in requests)
    for request_type, query in queries:
        if not query:
            continue
        if request_type == "definition":
            if symbol_index is None:
                symbol_index = build_symbol_index(repo_path)
            for path, definition in search_symbol_in_index(symbol_index, query):
                if path != conflict_path:
                    sections.append(f"File: {path}\nSymbol: {query}\n\n{definition}")
        elif request_type == "text_search":
            search_results = search_text(str(repo_path), query, exclude_path=conflict_path)
            if search_results:
                sections.append(f"Search results for {query!r}:\n{search_results.rstrip()}")
    return "\n\n".join(sections)
