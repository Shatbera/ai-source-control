import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from experiments.ai_git_merge import ai_git_merge_experiment as cli
from experiments.basic_merge.models import ConflictAnalysis, ContextRequest, MergeOption
from experiments.context_engineering.resolution_pipeline_experiment import (
    CONFLICT_FILE,
    HELPER_IMPORT,
    create_conflicted_repo,
)
from experiments.context_engineering.retrieval_router_experiment import create_conflict_repo
from experiments.git_integration.git_experiment import get_conflicting_files, run_git
from experiments.git_integration.resolution_application import capture_conflict


PROPOSAL = HELPER_IMPORT + "def prepare_values(values):\n    return standardize(values, clamp=True)\n"


def response(status, explanation, *, code=None, options=(), requests=()):
    analysis = ConflictAnalysis(
        status=status, explanation=explanation, merged_code=code,
        options=list(options), required_context=list(requests),
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=analysis))])


class MergeCliTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(TemporaryDirectory(prefix="merge-cli-test-"))).resolve()
        self.file = self.repo / CONFLICT_FILE
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY_DEV="fixture"))
        self.enterContext(patch.object(cli, "load_dotenv"))
        self.openai = self.enterContext(patch.object(cli, "OpenAI"))
        self.parse = self.openai.return_value.__enter__.return_value.chat.completions.parse

    def run_cli(self, answers):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), patch("sys.stdin", io.StringIO(answers)):
            status = cli.main([str(self.repo)])
        return status, output.getvalue()

    def test_context_retry_then_review_and_stage_exact_proposal(self):
        create_conflicted_repo(self.repo)
        self.parse.side_effect = [
            response("insufficient_context", "Need the helper signature.", requests=[
                ContextRequest(type="definition", query="standardize", reason="Check clamp support"),
            ]),
            response("resolvable", "Preserve clamping when standardizing.", code=PROPOSAL),
        ]
        head = run_git(self.repo, ["rev-parse", "HEAD"])
        status, output = self.run_cli("yes\n")

        self.assertEqual(status, 0, output)
        self.assertIn("def standardize(", self.parse.call_args.kwargs["messages"][1]["content"])
        self.assertIn("Preserve clamping when standardizing.", output)
        self.assertIn(PROPOSAL, output)
        self.assertIn(f"--- a/{CONFLICT_FILE}\n+++ b/{CONFLICT_FILE}", output)
        self.assertIn("-<<<<<<<", output)
        self.assertLess(output.index("+    return standardize(values, clamp=True)"), output.index("Apply and stage"))
        self.assertEqual(self.file.read_bytes(), PROPOSAL.encode())
        self.assertEqual(run_git(self.repo, ["show", f":{CONFLICT_FILE}"]), PROPOSAL)
        self.assertEqual(get_conflicting_files(self.repo), [])
        self.assertEqual(run_git(self.repo, ["rev-parse", "HEAD"]), head)

    def test_ambiguous_choice_requires_separate_confirmation(self):
        create_conflicted_repo(self.repo)
        state = capture_conflict(self.repo, CONFLICT_FILE)
        options = [
            MergeOption(description="Keep clamping", code=state.ours),
            MergeOption(description="Use standardization", code=state.theirs),
        ]
        self.parse.return_value = response("ambiguous", "Choose a transform.", options=options)
        for answers in ("\n", "2\nn\n", "2\n"):
            with self.subTest(answers=answers):
                status, output = self.run_cli(answers)
                self.assertNotEqual(status, 0, output)
                self.assertEqual(capture_conflict(self.repo, CONFLICT_FILE), state)

        status, output = self.run_cli("0\n3\n2\ny\n")
        self.assertEqual(status, 0, output)
        self.assertIn("1. Keep clamping", output)
        self.assertIn("2. Use standardization", output)
        self.assertIn(state.ours, output)
        self.assertIn(state.theirs, output)
        self.assertIn("Choose a number from 1 to 2", output)
        self.assertLess(output.index("Choose an option"), output.index("--- a/"))
        self.assertLess(output.index("+++ b/"), output.index("Apply and stage"))
        self.assertEqual(run_git(self.repo, ["show", f":{CONFLICT_FILE}"]), state.theirs)

    def test_insufficient_context_never_prompts_or_changes_the_file(self):
        create_conflicted_repo(self.repo)
        state = capture_conflict(self.repo, CONFLICT_FILE)
        self.parse.return_value = response("insufficient_context", "Missing vendor documentation.")
        status, output = self.run_cli("yes\n")
        self.assertEqual(status, 1)
        self.assertIn("Missing vendor documentation.", output)
        self.assertNotIn("Apply and stage", output)
        self.assertEqual(capture_conflict(self.repo, CONFLICT_FILE), state)

    def test_approval_is_scoped_to_one_file_in_a_multi_file_merge(self):
        create_conflict_repo(self.repo)
        states = [capture_conflict(self.repo, path) for path in get_conflicting_files(self.repo)]
        self.parse.side_effect = [
            response("insufficient_context", "Missing the contract."),
            response("ambiguous", "Choose a branch.", options=[
                MergeOption(description="Keep ours", code=states[1].ours),
                MergeOption(description="Use theirs", code=states[1].theirs),
            ]),
            response("resolvable", "Use the updated precision.", code=states[2].theirs),
            *[response("insufficient_context", "Missing the contract.") for _ in states[3:]],
        ]
        status, output = self.run_cli("2\nyes\nno\n")

        self.assertEqual(status, 1)
        self.assertEqual(output.count("Apply and stage"), 2)
        self.assertEqual(self.parse.call_count, len(states))
        self.assertEqual(run_git(self.repo, ["show", f":{states[1].file_path}"]), states[1].theirs)
        for state in states[:1] + states[2:]:
            self.assertEqual(capture_conflict(self.repo, state.file_path), state)

    def test_preview_uses_captured_edits_and_only_explicit_approval_applies(self):
        create_conflicted_repo(self.repo)
        self.file.write_bytes(self.file.read_bytes() + b"# local edit\n")
        before = capture_conflict(self.repo, CONFLICT_FILE)
        self.parse.return_value = response("resolvable", "Review the result.", code=PROPOSAL.rstrip("\n"))
        for answer in ("\n", "maybe\n", "no\n", ""):
            with self.subTest(answer=answer):
                status, output = self.run_cli(answer)
                self.assertNotEqual(status, 0)
                self.assertIn("-# local edit", output)
                self.assertIn(r"\ No newline at end of file", output)
                self.assertEqual(capture_conflict(self.repo, CONFLICT_FILE), before)

    def test_edit_during_analysis_invalidates_approval(self):
        create_conflicted_repo(self.repo)

        def edit_while_analyzing(**kwargs):
            self.file.write_text("# newer edit\n", encoding="utf-8")
            return response("resolvable", "Combine the changes.", code=PROPOSAL)

        self.parse.side_effect = edit_while_analyzing
        status, output = self.run_cli("yes\n")
        self.assertEqual(status, 1)
        self.assertIn("Working-tree file changed", output)
        self.assertEqual(self.file.read_bytes(), b"# newer edit\n")
        self.assertEqual(get_conflicting_files(self.repo), [CONFLICT_FILE])

    def test_no_conflicts_skips_client_setup(self):
        run_git(self.repo, ["init", "--template="])
        status, output = self.run_cli("")
        self.assertEqual(status, 0, output)
        self.openai.assert_not_called()
