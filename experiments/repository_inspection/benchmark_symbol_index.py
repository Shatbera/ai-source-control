"""Compare repeated AST scans with indexed lookups on synthetic Git repos."""

import argparse
import gc
import json
import platform
import subprocess
import tracemalloc
from functools import partial
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.git_integration.git_experiment import run_git
from experiments.repository_inspection.symbol_index import build_symbol_index, search_symbol_in_index
from experiments.repository_inspection.symbol_search import find_symbol_in_repo


FILE_COUNTS = (10, 100, 1000)
QUERY_COUNTS = (1, 10, 100)
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "docs/evaluations/symbol-index-benchmark.json"


def create_corpus(repo: Path, file_count: int) -> None:
    repo.mkdir()
    run_git(repo, ["init", "--template="])
    modules = repo / "modules"
    modules.mkdir()

    for number in range(file_count):
        suffix = f"{number:04d}"
        source = f"""from functools import lru_cache


@lru_cache
def transform_{suffix}(value):
    return value + {number}


async def load_{suffix}(value):
    return transform_{suffix}(value)


def shared_transform(value):
    return value * 2


class Record_{suffix}:
    def shared_transform(self, value):
        return value - {number}


class SharedRecord:
    def label(self):
        return "module_{suffix}"
"""
        (modules / f"sample_{suffix}.py").write_text(source, encoding="utf-8")

    run_git(repo, ["add", "--", "modules"])
    tracked = set(run_git(repo, ["ls-files", "-z"]).rstrip("\0").split("\0"))
    discovered = {path.relative_to(repo).as_posix() for path in repo.rglob("*.py")}
    if tracked != discovered or len(tracked) != file_count:
        raise RuntimeError("The scan corpus differs from the tracked index corpus.")


def query_workload(file_count: int) -> list[str]:
    queries = []
    for number in range(max(QUERY_COUNTS)):
        suffix = f"{(number * 7) % file_count:04d}"
        symbols = (
            f"transform_{suffix}",
            "shared_transform",
            f"Record_{suffix}",
            "SharedRecord",
            "missing_symbol",
            f"load_{suffix}",
        )
        queries.append(symbols[number % len(symbols)])
    return queries


def verify_matches(repo: Path, file_count: int, queries: list[str]) -> dict:
    index = build_symbol_index(repo)
    distinct_queries = list(dict.fromkeys(queries))
    counts = {"shared_transform": 2 * file_count, "SharedRecord": file_count, "missing_symbol": 0}

    for query in distinct_queries:
        expected_count = counts.get(query, 1)
        scanned = find_symbol_in_repo(repo, query)
        indexed = search_symbol_in_index(index, query)
        if scanned != indexed or len(indexed) != expected_count:
            raise AssertionError(f"Unexpected retrieval result for {query} in the {file_count}-file corpus.")

    return {"distinct_queries_checked": len(distinct_queries), "match_counts": counts, "passed": True}


def run_queries(search, queries: list[str]) -> None:
    for query in queries:
        search(query)


def time_queries(search, queries: list[str]) -> int:
    start = perf_counter_ns()
    run_queries(search, queries)
    return perf_counter_ns() - start


def measure_trial(repo: Path, queries: list[str]) -> dict:
    start = perf_counter_ns()
    index = build_symbol_index(repo)
    build_ns = perf_counter_ns() - start
    scan = partial(find_symbol_in_repo, repo)
    lookup = partial(search_symbol_in_index, index)

    workloads = {}
    for count in QUERY_COUNTS:
        batch = queries[:count]
        scan_ns = time_queries(scan, batch)
        lookup_ns = time_queries(lookup, batch)
        workloads[str(count)] = {
            "scan_ns": scan_ns,
            "lookup_ns": lookup_ns,
            "indexed_total_ns": build_ns + lookup_ns,
        }
    return {"build_ns": build_ns, "workloads": workloads}


def peak_python_bytes(operation) -> int:
    gc.collect()
    tracemalloc.start()
    try:
        operation()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def benchmark_corpus(repo: Path, file_count: int, repeats: int) -> dict:
    create_corpus(repo, file_count)
    queries = query_workload(file_count)
    correctness = verify_matches(repo, file_count, queries)
    trials = [measure_trial(repo, queries) for _ in range(repeats)]
    workloads = {
        str(count): {
            metric: median(trial["workloads"][str(count)][metric] for trial in trials)
            for metric in ("scan_ns", "lookup_ns", "indexed_total_ns")
        }
        for count in QUERY_COUNTS
    }

    scan_peak = peak_python_bytes(lambda: run_queries(partial(find_symbol_in_repo, repo), queries))
    indexed_peak = peak_python_bytes(
        lambda: run_queries(partial(search_symbol_in_index, build_symbol_index(repo)), queries)
    )

    return {
        "file_count": file_count,
        "correctness": correctness,
        "median_build_ns": median(trial["build_ns"] for trial in trials),
        "median_workloads": workloads,
        "peak_python_bytes": {"scan_100": scan_peak, "build_and_lookup_100": indexed_peak},
        "trials": trials,
    }


def format_duration(ns: float) -> str:
    if ns < 1_000_000:
        return f"{ns / 1_000:.2f} µs"
    if ns < 1_000_000_000:
        return f"{ns / 1_000_000:.2f} ms"
    return f"{ns / 1_000_000_000:.2f} s"


def print_tables(results: list[dict]) -> None:
    print("\n| Files | Queries | AST scan | Index lookup | Index with build |")
    print("| ---: | ---: | ---: | ---: | ---: |")
    for result in results:
        for count, times in result["median_workloads"].items():
            scan, lookup, total = (
                format_duration(times[key]) for key in ("scan_ns", "lookup_ns", "indexed_total_ns")
            )
            print(f"| {result['file_count']:,} | {count} | {scan} | {lookup} | {total} |")

    print("\n| Files | Index build | Scan peak (100 queries) | Index peak (build and 100 queries) |")
    print("| ---: | ---: | ---: | ---: |")
    for result in results:
        build = format_duration(result["median_build_ns"])
        memory = result["peak_python_bytes"]
        scan = memory["scan_100"] / (1024 ** 2)
        indexed = memory["build_and_lookup_100"] / (1024 ** 2)
        print(f"| {result['file_count']:,} | {build} | {scan:.3f} MiB | {indexed:.3f} MiB |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.repeats < 2:
        parser.error("--repeats must be at least 2")

    results = []
    with TemporaryDirectory(prefix="symbol-index-benchmark-") as directory:
        for file_count in FILE_COUNTS:
            print(f"Benchmarking {file_count:,} tracked Python files", flush=True)
            repo = Path(directory) / str(file_count)
            results.append(benchmark_corpus(repo, file_count, args.repeats))

    report = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "git": subprocess.check_output(["git", "--version"], text=True).strip(),
        "repeats": args.repeats,
        "timing": "Warm-cache wall-clock medians. Indexed totals sum build and lookup within each trial.",
        "memory": "Peak Python allocations measured separately with tracemalloc during each 100-query workload.",
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print_tables(results)
    print(f"\nSaved results to {args.output}")


if __name__ == "__main__":
    main()
