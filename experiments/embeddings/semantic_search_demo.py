"""Run with python -m experiments.embeddings.semantic_search_demo [QUERY]."""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

from experiments.basic_merge.models import ContextRequest
from experiments.embeddings.semantic_search import RepositorySearch
from experiments.git_integration.git_experiment import run_git
from experiments.repository_inspection.retrieval_router import retrieve_context


FIXTURES = {
    "src/scaling.py": '''from collections.abc import Iterable

DEFAULT_CEILING = 1.0


def clamp_readings(samples: Iterable[float]) -> list[float]:
    """Constrain normalized sensor readings to the supported range."""
    return [max(-DEFAULT_CEILING, min(DEFAULT_CEILING, value)) for value in samples]


def average_readings(samples: list[float]) -> float:
    """Compute the arithmetic mean of a window of sensor readings."""
    return sum(samples) / len(samples) if samples else 0.0
''',
    "src/Preferences.cs": '''using System.IO;
using System.Text.Json;

public static class Preferences
{
    public static void SaveSettings(string path, string theme) =>
        File.WriteAllText(path, JsonSerializer.Serialize(new { Theme = theme }));

    public static string LoadSettings(string path) =>
        File.Exists(path) ? File.ReadAllText(path) : "{}";
}
''',
    "docs/recovery.md": '''# Recover a previous configuration

Close the application before restoring its preferences. Copy the newest
archive from the backups folder to the active settings location, then restart.
''',
    "ops/network.toml": '''[http.retry]
max_attempts = 4
initial_delay_ms = 100
backoff_multiplier = 2
''',
}

EXAMPLES = (
    ("Prevent sensor measurements from exceeding either endpoint", "src/scaling.py", "max("),
    ("Persist the user's chosen appearance to disk", "src/Preferences.cs", "WriteAllText"),
    ("Undo a settings change by restoring an earlier copy", "docs/recovery.md", "archive"),
    ("Where are exponential backoff and retry limits configured?", "ops/network.toml", "max_attempts"),
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Search a disposable synthetic Git repository")
    parser.add_argument("query", nargs="?", help="Search query. Defaults to four labeled examples.")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--chunk-tokens", type=int, default=52)
    parser.add_argument("--overlap", type=int, default=12)
    parser.add_argument("--context-request", action="store_true", help="Run one semantic context request through the router.")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parents[2]
    load_dotenv(project_root / ".env")
    cache_root = project_root / ".venv" / ".cache"
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(cache_root / "tiktoken"))

    with TemporaryDirectory(prefix="semantic-search-demo-") as temp_dir:
        repo = Path(temp_dir)
        run_git(repo, ["init", "--quiet", "--template="])
        for relative_path, content in FIXTURES.items():
            path = repo / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        run_git(repo, ["add", "--all"])

        index = RepositorySearch(
            repo, cache_dir=cache_root / "chunk_embeddings",
            chunk_tokens=args.chunk_tokens, overlap=args.overlap,
        )
        if args.context_request:
            request = ContextRequest(
                type="semantic_search",
                query=args.query if args.query is not None else EXAMPLES[0][0],
                reason="Find repository code that implements the described behavior.",
            )
            print(retrieve_context(repo, None, [request], semantic_index=index))
            return

        print(f"Indexed {index.update()} chunks across {len(FIXTURES)} tracked files")

        examples = EXAMPLES if args.query is None else ((args.query, "", ""),)
        first_hits = 0
        returned_hits = 0
        for query, expected, marker in examples:
            print(f"\n{query}")
            results = index.search(query, k=args.top_k)
            for rank, result in enumerate(results, start=1):
                chunk = result.chunk
                symbol = f" ({chunk.symbol})" if chunk.symbol else ""
                print(f"  {rank}. {result.score:.4f}  {chunk.path}:{chunk.start_line}-{chunk.end_line}{symbol}")
            if results:
                print(results[0].chunk.content.rstrip())
            if expected:
                hits = [item.chunk.path == expected and marker in item.chunk.content for item in results]
                first_hits += bool(hits and hits[0])
                returned_hits += any(hits)
                print(f"Expected: {expected}, excerpt containing {marker!r}")

        if args.query is None:
            print(f"\nHit@1 {first_hits}/{len(examples)} | Hit@{args.top_k} {returned_hits}/{len(examples)}")


if __name__ == "__main__":
    main()
