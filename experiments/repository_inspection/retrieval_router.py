from pathlib import Path

from experiments.basic_merge.models import ContextRequest
from experiments.embeddings.semantic_search import RepositorySearch
from experiments.repository_inspection.symbol_index import SymbolIndex, build_symbol_index, search_symbol_in_index
from experiments.repository_inspection.text_search import search_text


EMBEDDING_CACHE = Path(__file__).resolve().parents[2] / ".venv" / ".cache" / "chunk_embeddings"


def retrieve_context(
    repo_path: str | Path,
    symbol_index: SymbolIndex | None,
    requests: list[ContextRequest],
    *,
    conflict_path: str | None = None,
    semantic_index: RepositorySearch | None = None,
    seen_evidence: set[tuple[str | int, ...]] | None = None,
) -> str:
    """Format retrieval results, omitting previously returned evidence when tracked."""
    def is_new(evidence: tuple[str | int, ...]) -> bool:
        if seen_evidence is None:
            return True
        if evidence in seen_evidence:
            return False
        seen_evidence.add(evidence)
        return True

    sections = []
    search_index = None
    queries = dict.fromkeys((request.type, request.query.strip()) for request in requests)
    for request_type, query in queries:
        if not query:
            continue
        if request_type == "definition":
            if symbol_index is None:
                symbol_index = build_symbol_index(repo_path)
            for path, definition in search_symbol_in_index(symbol_index, query):
                if path != conflict_path and is_new((request_type, path, definition)):
                    sections.append(f"File: {path}\nSymbol: {query}\n\n{definition}")
        elif request_type == "text_search":
            search_results = search_text(str(repo_path), query, exclude_path=conflict_path).rstrip()
            if search_results and is_new((request_type, search_results)):
                sections.append(f"Search results for {query!r}:\n{search_results}")
        elif request_type == "semantic_search":
            if search_index is None:
                search_index = semantic_index if semantic_index is not None else RepositorySearch(
                    repo_path, cache_dir=EMBEDDING_CACHE,
                )
                search_index.update()

            results = search_index.search(query, k=3, exclude_path=conflict_path)
            excerpts = []
            for result in results:
                chunk = result.chunk
                if is_new((request_type, chunk.path, chunk.start_line, chunk.end_line, chunk.content)):
                    excerpts.append(
                        f"File: {chunk.path}\nLines: {chunk.start_line}-{chunk.end_line}\n"
                        f"Cosine similarity: {result.score:.4f}\n\n{chunk.content}"
                    )
            if excerpts:
                sections.append(f"Semantic search results for {query!r}:\n" + "\n\n".join(excerpts))
    return "\n\n".join(sections)
