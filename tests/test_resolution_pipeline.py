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
from experiments.git_integration.git_experiment import get_conflict_versions, get_conflicting_files, run_git
from experiments.repository_inspection.retrieval_router import retrieve_context as route_context
from experiments.repository_inspection.symbol_index import build_symbol_index
from experiments.repository_inspection.symbol_search import retrieve_context
from experiments.resolution_pipeline import resolve_conflict


ANALYZE = "experiments.resolution_pipeline.analyze_conflict"
RETRIEVE = "experiments.resolution_pipeline.retrieve_context"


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
        with patch(ANALYZE, side_effect=[initial, remaining]) as analyze:
            final = resolve_conflict(sentinel.client, MODEL, self.repo, **CONFLICT)

        self.assertIs(final, remaining)
        self.assertEqual(analyze.call_count, 2)
        self.assertEqual(analyze.call_args.kwargs["context"], f"File: helpers.py\nSymbol: normalize\n\n{NORMALIZE}")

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
        ]
        index = build_symbol_index(self.repo)

        with patch("experiments.repository_inspection.retrieval_router.build_symbol_index") as build:
            first = route_context(self.repo, index, requests)
            second = route_context(self.repo, index, requests)

        build.assert_not_called()
        self.assertEqual(first, second)
        self.assertIn(f"File: helpers.py\nSymbol: helpers.normalize\n\n{NORMALIZE}", first)
        self.assertIn("policy.md:1:INPUT_LIMITS requires clamping normalized values.", first)
