import os
import stat
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.git_integration.git_experiment import get_conflicting_files, run_git
from experiments.git_integration.resolution_application import StaleConflictError, apply_resolution, capture_conflict


TARGET = "src/[draft].py"
OTHER_CONFLICT = "settings.txt"
UNSTAGED = "src/d.py"
STAGED = "notes.txt"
APPROVED_CODE = "def total(price, discount=0):\n    return max(0, price - discount)\n"
SOURCES = {
    "base": "def total(price):\r\n    return price\r\n",
    "ours": "def total(price):\r\n    return max(0, price)\r\n",
    "theirs": "def total(price, discount=0):\r\n    return price - discount\r\n",
}


class ResolutionApplicationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="resolution-application-"))).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.target = self.repo / TARGET
        self.target.parent.mkdir()
        self.git("init", "--initial-branch=ours", "--template=")
        for key, value in (
            ("user.name", "Resolution Fixture"), ("user.email", "fixture@example.invalid"),
            ("core.hooksPath", os.devnull), ("commit.gpgsign", "false"), ("core.autocrlf", "false"),
        ):
            self.git("config", key, value)

        self.target.write_bytes(SOURCES["base"].encode())
        self.target.chmod(0o755)
        (self.repo / OTHER_CONFLICT).write_text("base\n", encoding="utf-8")
        (self.repo / UNSTAGED).write_text("unchanged\n", encoding="utf-8")
        (self.repo / STAGED).write_text("notes\n", encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "-m", "Baseline")
        self.git("branch", "theirs")
        for branch in ("ours", "theirs"):
            self.git("switch", branch)
            self.target.write_bytes(SOURCES[branch].encode())
            (self.repo / OTHER_CONFLICT).write_text(branch + "\n", encoding="utf-8")
            self.git("commit", "-am", f"Edit on {branch}")
        self.git("switch", "ours")
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            self.git("merge", "--no-edit", "theirs")
        self.assertEqual(failure.exception.returncode, 1)
        self.assertCountEqual(get_conflicting_files(self.repo), [TARGET, OTHER_CONFLICT])

    def git(self, *args):
        return run_git(self.repo, list(args))

    def unmerged_entries(self):
        return self.git("ls-files", "--unmerged", "-z")

    def test_approved_resolution_stages_only_the_literal_target(self):
        state = capture_conflict(self.repo, Path(TARGET))
        self.assertEqual(state.versions, SOURCES)
        self.assertEqual(state.working_tree_content, self.target.read_bytes())
        head = self.git("rev-parse", "HEAD")
        other_entries = self.git("ls-files", "--unmerged", "--", OTHER_CONFLICT)
        other_content = (self.repo / OTHER_CONFLICT).read_bytes()
        (self.repo / UNSTAGED).write_text("local edit\n", encoding="utf-8")
        (self.repo / STAGED).write_text("staged edit\n", encoding="utf-8")
        self.git("add", "--", STAGED)
        (self.repo / STAGED).write_text("newer unstaged edit\n", encoding="utf-8")
        (self.repo / "untracked.txt").write_text("untracked\n", encoding="utf-8")

        apply_resolution(state, APPROVED_CODE, approved=True)

        self.assertEqual(self.target.read_bytes(), APPROVED_CODE.encode())
        self.assertEqual(self.git("show", f":{TARGET}"), APPROVED_CODE)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o755)
        self.assertEqual(get_conflicting_files(self.repo), [OTHER_CONFLICT])
        self.assertEqual(self.git("ls-files", "--unmerged", "--", OTHER_CONFLICT), other_entries)
        self.assertEqual((self.repo / OTHER_CONFLICT).read_bytes(), other_content)
        self.assertEqual(self.git("show", f":{UNSTAGED}"), "unchanged\n")
        self.assertEqual((self.repo / UNSTAGED).read_text(), "local edit\n")
        self.assertEqual(self.git("show", f":{STAGED}"), "staged edit\n")
        self.assertEqual((self.repo / STAGED).read_text(), "newer unstaged edit\n")
        self.assertEqual(self.git("ls-files", "--", "untracked.txt"), "")
        self.assertEqual((self.repo / "untracked.txt").read_text(), "untracked\n")
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_requires_explicit_approval(self):
        state = capture_conflict(self.repo, TARGET)
        entries = self.unmerged_entries()

        with self.assertRaises(PermissionError):
            apply_resolution(state, APPROVED_CODE)

        self.assertEqual(self.target.read_bytes(), state.working_tree_content)
        self.assertEqual(self.unmerged_entries(), entries)

    def test_rejects_working_tree_edits_even_when_only_line_endings_change(self):
        state = capture_conflict(self.repo, TARGET)
        entries = self.unmerged_entries()
        edited = state.working_tree_content.replace(b"\r\n", b"\n")
        if edited == state.working_tree_content:
            edited = edited.replace(b"\n", b"\r\n")
        self.target.write_bytes(edited)

        with self.assertRaisesRegex(StaleConflictError, "Working-tree file changed"):
            apply_resolution(state, APPROVED_CODE, approved=True)

        self.assertEqual(self.target.read_bytes(), edited)
        self.assertEqual(self.unmerged_entries(), entries)

    def test_rejects_changed_conflict_stage_even_with_unchanged_working_tree(self):
        state = capture_conflict(self.repo, TARGET)
        other_blob = self.git("rev-parse", f":3:{OTHER_CONFLICT}").strip()
        subprocess.run(
            ["git", "update-index", "--index-info"], cwd=self.repo,
            input=f"100755 {other_blob} 3\t{TARGET}\n", text=True, check=True, capture_output=True,
        )
        entries = self.unmerged_entries()
        self.assertEqual(capture_conflict(self.repo, TARGET).theirs, "theirs\n")

        with self.assertRaisesRegex(StaleConflictError, "Unmerged index entries changed"):
            apply_resolution(state, APPROVED_CODE, approved=True)

        self.assertEqual(self.target.read_bytes(), state.working_tree_content)
        self.assertEqual(self.unmerged_entries(), entries)

    def test_rejects_conflict_already_resolved_elsewhere(self):
        state = capture_conflict(self.repo, TARGET)
        self.target.write_text("# manually staged\n", encoding="utf-8")
        self.git("--literal-pathspecs", "add", "--", TARGET)
        self.target.write_bytes(state.working_tree_content)

        with self.assertRaisesRegex(StaleConflictError, "Unmerged index entries changed"):
            apply_resolution(state, APPROVED_CODE, approved=True)

        self.assertEqual(self.target.read_bytes(), state.working_tree_content)
        self.assertEqual(self.git("show", f":{TARGET}"), "# manually staged\n")

    def test_rejects_unsafe_paths_and_symlink_substitution(self):
        for path in (str(self.target), "../outside.py", "src/../settings.txt", ".git/index", "C:\\outside.py"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                capture_conflict(self.repo, path)

        state = capture_conflict(self.repo, TARGET)
        outside = self.root / "outside"
        outside.mkdir()
        outside_file = outside / self.target.name
        outside_file.write_bytes(state.working_tree_content)
        self.target.unlink()
        self.target.symlink_to(outside_file)
        with self.assertRaisesRegex(ValueError, "Symlinks"):
            apply_resolution(state, APPROVED_CODE, approved=True)

        self.target.unlink()
        self.target.parent.rename(self.repo / "old-src")
        self.target.parent.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symlinks"):
            apply_resolution(state, APPROVED_CODE, approved=True)

        self.assertEqual(outside_file.read_bytes(), state.working_tree_content)
        self.assertCountEqual(get_conflicting_files(self.repo), [TARGET, OTHER_CONFLICT])

    def test_restores_original_bytes_when_git_add_fails(self):
        state = capture_conflict(self.repo, TARGET)
        entries = self.unmerged_entries()
        (self.repo / ".git" / "index.lock").touch()

        with self.assertRaises(subprocess.CalledProcessError) as failure:
            apply_resolution(state, APPROVED_CODE, approved=True)

        self.assertIn("index.lock", failure.exception.stderr)
        self.assertEqual(self.target.read_bytes(), state.working_tree_content)
        self.assertEqual(self.unmerged_entries(), entries)
        self.assertEqual(list(self.target.parent.glob(".resolution-*")), [])

    def test_declines_a_target_that_would_run_a_git_filter(self):
        state = capture_conflict(self.repo, TARGET)
        entries = self.unmerged_entries()
        (self.repo / ".gitattributes").write_text("src/*.py filter=fixture\n", encoding="utf-8")
        self.git("config", "filter.fixture.clean", "touch filter-ran; cat")

        with self.assertRaisesRegex(ValueError, "external filter"):
            apply_resolution(state, APPROVED_CODE, approved=True)

        self.assertFalse((self.repo / "filter-ran").exists())
        self.assertEqual(self.target.read_bytes(), state.working_tree_content)
        self.assertEqual(self.unmerged_entries(), entries)
