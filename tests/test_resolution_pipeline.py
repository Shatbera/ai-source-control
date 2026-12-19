import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch, sentinel

from experiments.basic_merge.merge_experiment import analyze_conflict
from experiments.basic_merge.models import ConflictAnalysis, ContextRequest
from experiments.context_engineering.context_experiment import CONFLICT, MODEL, NORMALIZE, STANDARDIZE_WITH_CLAMP
from experiments.context_engineering.resolution_pipeline_experiment import (
    CONFLICT_FILE,
    HELPERS_FILE,
    create_conflicted_repo,
)
from experiments.embeddings.chunking import Chunk
from experiments.embeddings.semantic_search import SearchResult
from experiments.git_integration.git_experiment import get_conflict_versions, get_conflicting_files, run_git
from experiments.repository_inspection.retrieval_router import retrieve_context as route_context
from experiments.repository_inspection.symbol_index import build_symbol_index
from experiments.repository_inspection.symbol_search import retrieve_context
from experiments.resolution_pipeline import resolve_conflict


ANALYZE = "experiments.resolution_pipeline.analyze_conflict"
RETRIEVE = "experiments.resolution_pipeline.retrieve_context"
SEMANTIC_INDEX = "experiments.repository_inspection.retrieval_router.RepositorySearch"


def make_analysis(status, *symbols):
    return ConflictAnalysis(
        status=status,
        explanation="Test analysis",
        merged_code="def prepare_values(values):\n    return standardize(values, clamp=True)"
        if status == "resolvable"
        else None,
        options=[],
        required_context=[
            ContextRequest(type="definition", query=symbol, reason="Check its behavior") for symbol in symbols
        ],
    )


class StructuredResponseTests(unittest.TestCase):
    def test_analyze_returns_the_object_parsed_by_the_sdk(self):
        expected = make_analysis("resolvable")
        client = Mock()
        client.chat.completions.parse.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=expected))],
        )

        self.assertIs(analyze_conflict(client, MODEL, **CONFLICT), expected)
        self.assertIs(client.chat.completions.parse.call_args.kwargs["response_format"], ConflictAnalysis)

    def test_missing_parsed_response_reports_an_error(self):
        client = Mock()
        client.chat.completions.parse.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=None))],
        )

        with self.assertRaisesRegex(RuntimeError, "did not return a structured conflict analysis"):
            analyze_conflict(client, MODEL, **CONFLICT)


class ResolutionPipelineTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(TemporaryDirectory(prefix="resolution-test-")))

    def stage_helpers(self):
        run_git(self.repo, ["init", "--template="])
        (self.repo / "helpers.py").write_text(NORMALIZE + "\n", encoding="utf-8")
        run_git(self.repo, ["add", "--", "helpers.py"])

    def test_collects_multiple_definitions_for_the_requested_symbols(self):
        (self.repo / "helpers.py").write_text(
            "@decorate\ndef normalize(values):\n    return values\n\n"
            "async def normalize(values):\n    return values\n",
            encoding="utf-8",
        )
        (self.repo / "standard.py").write_text(STANDARDIZE_WITH_CLAMP + "\n", encoding="utf-8")
        requests = make_analysis("insufficient_context", "normalize", "standardize").required_context

        context = retrieve_context(self.repo, requests)

        self.assertIn("File: helpers.py\nSymbol: normalize\n\n@decorate\ndef normalize", context)
        self.assertIn("File: helpers.py\nSymbol: normalize\n\nasync def normalize", context)
        self.assertIn(f"File: standard.py\nSymbol: standardize\n\n{STANDARDIZE_WITH_CLAMP}", context)

    def test_empty_requests_skip_retrieval(self):
        initial = make_analysis("insufficient_context")
        with patch(ANALYZE, return_value=initial) as analyze, patch(RETRIEVE) as retrieve:
            final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT)

        self.assertIs(final, initial)
        analyze.assert_called_once()
        retrieve.assert_not_called()

    def test_missing_symbols_skip_second_inference(self):
        self.stage_helpers()
        (self.repo / "conflict.py").write_text("call_to_unavailable_helper()\n", encoding="utf-8")
        run_git(self.repo, ["add", "--", "conflict.py"])
        initial = make_analysis("insufficient_context", "missing_symbol")
        initial.required_context.extend([
            ContextRequest(type="text_search", query="unmatched_term", reason="Check callers"),
            ContextRequest(type="text_search", query="call_to_unavailable_helper", reason="Check other references"),
        ])
        with patch(ANALYZE, return_value=initial) as analyze:
            final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT, conflict_path="conflict.py")

        self.assertIs(final, initial)
        analyze.assert_called_once()

    def test_resolvable_and_ambiguous_conflicts_skip_retrieval(self):
        for status in ("resolvable", "ambiguous"):
            with self.subTest(status=status):
                initial = make_analysis(status, "spurious_request")
                with patch(ANALYZE, return_value=initial) as analyze, patch(RETRIEVE) as retrieve:
                    final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT)

                self.assertIs(final, initial)
                analyze.assert_called_once()
                retrieve.assert_not_called()

    def test_partial_context_still_allows_one_retry(self):
        self.stage_helpers()
        initial = make_analysis("insufficient_context", "normalize", "missing_symbol")
        remaining = make_analysis("insufficient_context", "missing_symbol")
        with (
            patch(ANALYZE, side_effect=[initial, remaining]) as analyze,
            patch(RETRIEVE, wraps=route_context) as retrieve,
        ):
            final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT)

        self.assertIs(final, remaining)
        self.assertEqual(analyze.call_count, 2)
        retrieve.assert_called_once()
        self.assertEqual(analyze.call_args.kwargs["context"], f"File: helpers.py\nSymbol: normalize\n\n{NORMALIZE}")

    def test_third_analysis_accumulates_evidence_and_skips_duplicate_requests(self):
        self.stage_helpers()
        policy = "INPUT_LIMITS requires clamping normalized values."
        (self.repo / "policy.md").write_text(policy + "\n", encoding="utf-8")
        run_git(self.repo, ["add", "--", "policy.md"])

        initial = make_analysis("insufficient_context", " normalize ", "normalize")
        followup = make_analysis("insufficient_context")
        followup.required_context = [
            ContextRequest(type="definition", query="normalize", reason="A different reason for the same lookup"),
            ContextRequest(type="text_search", query="INPUT_LIMITS", reason="Read the documented rule"),
        ]
        resolved = make_analysis("resolvable")
        with (
            patch(ANALYZE, side_effect=[initial, followup, resolved]) as analyze,
            patch(RETRIEVE, wraps=route_context) as retrieve,
        ):
            final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT)

        self.assertIs(final, resolved)
        first_request, second_request = [invocation.args[2] for invocation in retrieve.call_args_list]
        self.assertEqual(first_request, initial.required_context[:1])
        self.assertEqual(second_request, followup.required_context[1:])
        first_context = f"File: helpers.py\nSymbol: normalize\n\n{NORMALIZE}"
        second_context = f"Search results for 'INPUT_LIMITS':\npolicy.md:1:{policy}"
        self.assertEqual([invocation.kwargs.get("context") for invocation in analyze.call_args_list],
                         [None, first_context, f"{first_context}\n\n{second_context}"])

    def test_rephrased_semantic_request_stops_when_it_finds_only_seen_evidence(self):
        queries = ("Find measurement limits", "Find the permitted range for measurements")
        initial, followup = (make_analysis("insufficient_context") for _ in queries)
        for analysis, query in zip((initial, followup), queries, strict=True):
            analysis.required_context = [ContextRequest(type="semantic_search", query=query, reason="Check bounds")]
        chunk = Chunk("limits.toml", 1, 1, "max_value = 1", "TOML")
        index = Mock()
        index.search.side_effect = [[SearchResult(chunk, 0.7)], [SearchResult(chunk, 0.8)]]

        with patch(ANALYZE, side_effect=[initial, followup]) as analyze:
            final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT, semantic_index=index)

        self.assertIs(final, followup)
        self.assertEqual(analyze.call_count, 2)
        self.assertEqual(index.search.call_args_list, [call(query, k=3, exclude_path=None) for query in queries])

    def test_terminal_followup_status_stops_before_using_remaining_budget(self):
        for status in ("resolvable", "ambiguous"):
            with self.subTest(status=status):
                initial = make_analysis("insufficient_context", "normalize")
                terminal = make_analysis(status, "spurious_request")
                with (
                    patch(ANALYZE, side_effect=[initial, terminal]) as analyze,
                    patch(RETRIEVE, return_value="Definition of normalize") as retrieve,
                ):
                    final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT)

                self.assertIs(final, terminal)
                self.assertEqual(analyze.call_count, 2)
                retrieve.assert_called_once()

    def test_configurable_call_limit_includes_initial_analysis(self):
        analyses = [make_analysis("insufficient_context", symbol) for symbol in ("first", "second", "third")]
        for limit in (1, 2, 3):
            with (
                self.subTest(limit=limit),
                patch(ANALYZE, side_effect=analyses) as analyze,
                patch(RETRIEVE, side_effect=["First evidence", "Second evidence"]) as retrieve,
            ):
                final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT, max_analysis_calls=limit)

                self.assertIs(final, analyses[limit - 1])
                self.assertEqual(analyze.call_count, limit)
                self.assertEqual(retrieve.call_count, limit - 1)

    def test_rejects_invalid_call_limit_before_inference(self):
        with patch(ANALYZE) as analyze:
            for limit in (0, 4, 2.5):
                with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, "integer from 1 to 3"):
                    resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT, max_analysis_calls=limit)

        analyze.assert_not_called()

    def test_git_conflict_retries_with_both_definitions(self):
        create_conflicted_repo(self.repo)
        (self.repo / "other.py").write_text(NORMALIZE + "\n", encoding="utf-8")
        run_git(self.repo, ["add", "--", "other.py"])
        versions = get_conflict_versions(self.repo, CONFLICT_FILE)
        for name, version in versions.items():
            self.assertIn(CONFLICT[name], version)
        initial = make_analysis("insufficient_context", "transforms.normalize", "transforms.standardize")
        resolved = make_analysis("resolvable")
        index = build_symbol_index(self.repo)

        with patch(ANALYZE, side_effect=[initial, resolved]) as analyze:
            final = resolve_conflict(sentinel.client, MODEL, self.repo, **versions, symbol_index=index)

        self.assertIs(final, resolved)
        analysis_args = (sentinel.client, MODEL, versions["base"], versions["ours"], versions["theirs"])
        context = (
            f"File: {HELPERS_FILE}\nSymbol: transforms.normalize\n\n{NORMALIZE}\n\n"
            f"File: {HELPERS_FILE}\nSymbol: transforms.standardize\n\n{STANDARDIZE_WITH_CLAMP}"
        )
        self.assertEqual(analyze.call_args_list, [call(*analysis_args), call(*analysis_args, context=context)])
        self.assertEqual(get_conflicting_files(self.repo), [CONFLICT_FILE])

    def test_routes_mixed_queries_and_reuses_the_index(self):
        self.stage_helpers()
        (self.repo / "policy.md").write_text("INPUT_LIMITS requires clamping normalized values.\n", encoding="utf-8")
        run_git(self.repo, ["add", "--", "policy.md"])
        requests = [
            ContextRequest(type="definition", query="helpers.normalize", reason="Check clamping"),
            ContextRequest(type="text_search", query="INPUT_LIMITS", reason="Read the documented rule"),
            ContextRequest(type="text_search", query=" ", reason="Empty query"),
            ContextRequest(type="semantic_search", query=" ", reason="Empty query"),
        ]
        index = build_symbol_index(self.repo)

        with (
            patch("experiments.repository_inspection.retrieval_router.build_symbol_index") as build,
            patch(SEMANTIC_INDEX) as build_semantic,
        ):
            first = route_context(self.repo, index, requests)
            second = route_context(self.repo, index, requests)

        build.assert_not_called()
        build_semantic.assert_not_called()
        self.assertEqual(first, second)
        self.assertIn(f"File: helpers.py\nSymbol: helpers.normalize\n\n{NORMALIZE}", first)
        self.assertIn("policy.md:1:INPUT_LIMITS requires clamping normalized values.", first)

    def test_semantic_queries_share_one_refresh_and_format_ranked_chunks(self):
        query = "Keep measurements within their valid range"
        results = [
            SearchResult(Chunk("helpers.py", 4, 6, "def clamp(value):\n    return min(value, 1)", "Python"), 0.825),
            SearchResult(Chunk("docs/limits.md", 2, 3, "The upper bound is 1.", "Markdown"), 0.413),
            SearchResult(Chunk("limits.toml", 1, 1, "max_value = 1", "TOML"), 0.271),
        ]
        requests = [
            ContextRequest(type="semantic_search", query=text, reason="Find the relevant behavior")
            for text in (f" {query} ", query, "Recover a previous configuration")
        ]

        with patch(SEMANTIC_INDEX) as build:
            index = build.return_value
            index.search.side_effect = [results, []]
            context = route_context(self.repo, None, requests, conflict_path="conflict.py")

        build.assert_called_once()
        self.assertEqual(build.call_args.args, (self.repo,))
        self.assertEqual(index.method_calls, [
            call.update(),
            call.search(query, k=3, exclude_path="conflict.py"),
            call.search("Recover a previous configuration", k=3, exclude_path="conflict.py"),
        ])
        self.assertEqual(context.count("Semantic search results for"), 1)
        self.assertIn(f"Semantic search results for {query!r}", context)
        excerpts = [
            "File: helpers.py\nLines: 4-6\nCosine similarity: 0.8250\n\ndef clamp(value):\n    return min(value, 1)",
            "File: docs/limits.md\nLines: 2-3\nCosine similarity: 0.4130\n\nThe upper bound is 1.",
            "File: limits.toml\nLines: 1-1\nCosine similarity: 0.2710\n\nmax_value = 1",
        ]
        positions = [context.index(excerpt) for excerpt in excerpts]
        self.assertEqual(positions, sorted(positions))

    def test_pipeline_passes_semantic_context_to_second_inference(self):
        query = "Find the expected range for measurements"
        initial = make_analysis("insufficient_context")
        initial.required_context.append(ContextRequest(type="semantic_search", query=query, reason="Check bounds"))
        final = make_analysis("resolvable")
        index = Mock()
        index.search.return_value = [
            SearchResult(Chunk("limits.toml", 1, 1, "max_value = 1", "TOML"), 0.7),
        ]

        with patch(ANALYZE, side_effect=[initial, final]) as analyze, patch(SEMANTIC_INDEX) as build:
            result = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT, semantic_index=index)

        self.assertIs(result, final)
        build.assert_not_called()
        self.assertEqual(index.method_calls, [call.update(), call.search(query, k=3, exclude_path=None)])
        self.assertEqual(analyze.call_count, 2)
        self.assertIn("File: limits.toml\nLines: 1-1\nCosine similarity: 0.7000\n\nmax_value = 1",
                      analyze.call_args.kwargs["context"])
