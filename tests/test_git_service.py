import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from experiments.basic_merge.models import ContextRequest
from experiments.git_integration.git_experiment import get_conflicting_files, run_git
from experiments.git_integration.git_service import FileStatus, GitService, GitServiceError
from experiments.git_integration.resolution_application import capture_conflict
from experiments.repository_inspection.retrieval_router import retrieve_context


class GitServiceTests(unittest.TestCase):
    def setUp(self):
        self.sandbox = Path(self.enterContext(TemporaryDirectory(prefix="git-service-"))).resolve()
        self.enterContext(patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"))
        self.root = self.sandbox / "working tree"
        self.git = GitService.init(self.root, initial_branch="main")
        run_git(self.root, ["config", "user.name", "Example Developer"])
        run_git(self.root, ["config", "user.email", "dev@example.test"])
        run_git(self.root, ["config", "core.hooksPath", os.devnull])

    def write(self, path, content):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    def record(self, path, content, message="Snapshot"):
        self.write(path, content)
        self.git.stage([path])
        return self.git.commit(message)

    def test_open_nested_directory_and_empty_repository(self):
        nested = self.root / "src"
        nested.mkdir()
        opened = GitService.open(nested)
        self.assertEqual(opened.root, self.root)
        self.assertEqual(opened.current_branch(), "main")
        self.assertIsNone(opened.status().head)
        self.assertEqual(opened.status().files, ())
        self.assertEqual(opened.history(), ())
        self.assertEqual(opened.list_branches(), ())
        self.assertFalse(opened.status().merge_in_progress)

    def test_open_errors_expose_operation_category_and_git_diagnostic(self):
        with self.assertRaises(GitServiceError) as raised:
            GitService.open(self.sandbox)
        error = raised.exception
        self.assertEqual((error.operation, error.code), ("open", "git_failed"))
        self.assertGreater(error.exit_code, 0)
        self.assertTrue(error.message)
        with self.assertRaises(GitServiceError) as missing:
            GitService.open(self.sandbox / "missing")
        self.assertEqual(missing.exception.code, "os_error")

    def test_select_literal_paths_and_unstage_before_first_commit(self):
        files = ["-f", "src/[a].txt", "src/a.txt", "src/two words\nλ.txt", ":(glob)*"]
        for path in files:
            self.write(path, "content\n")
        selected = [files[0], files[1], files[3], files[4]]
        status = self.git.stage(selected)
        self.assertCountEqual([f.path for f in status.files if f.index == "A"], selected)
        self.assertIn(FileStatus("src/a.txt", "?", "?"), status.files)
        self.assertIn("+content", self.git.diff(staged=True, paths=["src/[a].txt"]).patch)
        status = self.git.unstage(["src/[a].txt"])
        self.assertIn(FileStatus("src/[a].txt", "?", "?"), status.files)
        self.assertIn(FileStatus("-f", "A", "."), status.files)
        self.assertEqual((self.root / "src/[a].txt").read_text(), "content\n")

    def test_unstage_on_unborn_branch_preserves_edits_made_after_staging(self):
        self.write("a", "first draft\n")
        self.git.stage(["a"])
        self.write("a", "second draft\n")
        self.assertEqual(self.git.unstage(["a"]).files, (FileStatus("a", "?", "?"),))
        self.assertEqual((self.root / "a").read_text(), "second draft\n")
        self.assertEqual(self.git.diff(staged=True).patch, "")

    def test_empty_or_unsafe_selections_never_stage_a_directory(self):
        self.write("dir/file.txt", "keep\n")
        for paths in ([], "dir", [""], ["."], ["dir"], ["../file"], ["/tmp/x"], [".git/config"]):
            with self.subTest(paths=paths), self.assertRaises(GitServiceError) as raised:
                self.git.stage(paths)
            self.assertEqual(raised.exception.code, "invalid_path")
        self.assertEqual(self.git.diff(staged=True).patch, "")

    def test_missing_directory_cannot_select_all_deleted_files(self):
        self.record("folder/a", "one\n")
        self.record("folder/b", "two\n")
        (self.root / "folder").rename(self.root / "moved")
        with self.assertRaises(GitServiceError):
            self.git.stage(["folder"])
        self.assertEqual(self.git.diff(staged=True).patch, "")
        staged = self.git.stage(["folder/a", "folder/b", "moved/a", "moved/b"])
        with self.assertRaises(GitServiceError):
            self.git.unstage(["folder"])
        self.assertEqual(self.git.status(), staged)

    def test_partial_staging_diffs_selection_and_index_only_unstage(self):
        self.record("a.txt", "base\n")
        self.record("b.txt", "unchanged\n")
        self.write("a.txt", "prepared\n")
        self.write("b.txt", "other\n")
        self.git.stage(["a.txt"])
        self.write("a.txt", "later edit\n")
        self.assertIn(FileStatus("a.txt", "M", "M"), self.git.status().files)
        staged = self.git.diff(staged=True)
        unstaged = self.git.diff(paths=["a.txt"])
        self.assertIn("-base\n+prepared", staged.patch)
        self.assertNotIn("other", staged.patch)
        self.assertEqual(unstaged.paths, ("a.txt",))
        self.assertIn("-prepared\n+later edit", unstaged.patch)
        self.assertNotIn("other", unstaged.patch)
        self.assertIn("+other", self.git.diff().patch)
        self.git.stage(["b.txt"])
        after = self.git.unstage(["a.txt"])
        self.assertIn(FileStatus("a.txt", ".", "M"), after.files)
        self.assertIn(FileStatus("b.txt", "M", "."), after.files)
        self.assertEqual((self.root / "a.txt").read_text(), "later edit\n")

    def test_untracked_preview_is_a_new_file_patch_and_does_not_touch_the_index(self):
        self.write("src/[a].txt", "first line\nlast line")
        self.write("src/a.txt", "different file\n")
        before = self.git.status()
        preview = self.git.diff(paths=["src/[a].txt"])
        self.assertEqual(preview.paths, ("src/[a].txt",))
        self.assertIn("new file mode", preview.patch)
        self.assertIn("--- /dev/null\n+++ b/src/[a].txt", preview.patch)
        self.assertIn("+first line\n+last line", preview.patch)
        self.assertNotIn("different file", preview.patch)
        self.assertEqual(self.git.diff(staged=True).patch, "")
        self.assertEqual(self.git.status(), before)
        self.assertEqual((self.root / "src/[a].txt").read_text(), "first line\nlast line")

    def test_combined_preview_includes_tracked_and_untracked_but_skips_ignored_and_links(self):
        self.record(".gitignore", "*.local\n")
        self.record("tracked", "old\n")
        self.write("tracked", "edited\n")
        self.write("new file.txt", "new text\n")
        self.write("empty", "")
        self.write("settings.local", "ignored text\n")
        (self.root / "link").symlink_to("settings.local")
        patch = self.git.diff().patch
        self.assertIn("-old\n+edited", patch)
        self.assertIn("+new text", patch)
        self.assertIn("diff --git a/empty b/empty", patch)
        self.assertNotIn("ignored text", patch)
        self.assertEqual(self.git.diff(paths=["link", "settings.local"]).patch, "")
        self.assertEqual(self.git.diff(staged=True).patch, "")
        self.git.stage(["new file.txt"])
        self.assertNotIn("+new text", self.git.diff().patch)
        self.assertIn("+new text", self.git.diff(staged=True).patch)

    def test_staged_rename_and_deletion_preserve_paths(self):
        self.record("old name", "old\n")
        self.record("removed", "different\n")
        (self.root / "old name").rename(self.root / "new name")
        (self.root / "removed").unlink()
        status = self.git.stage(["old name", "new name", "removed"])
        self.assertIn(FileStatus("new name", "R", ".", "old name"), status.files)
        self.assertIn(FileStatus("removed", "D", "."), status.files)
        after = self.git.unstage(["removed"])
        self.assertIn(FileStatus("removed", ".", "D"), after.files)
        self.assertFalse((self.root / "removed").exists())

    def test_commit_uses_only_the_index_and_history_is_paginated(self):
        first = self.record("a", "one\n", "Initial")
        self.write("a", "unstaged\n")
        message = "Add b\n\nDetails | include\ttabs and λ."
        second = self.record("b", "two\n", message)
        self.assertEqual(run_git(self.root, ["show", "HEAD:a"]), "one\n")
        self.assertEqual(second.parents, (first.oid,))
        self.assertEqual(second.message, message)
        self.assertEqual(second.author_name, "Example Developer")
        self.assertEqual(second.author_email, "dev@example.test")
        self.assertEqual(self.git.history(), (second, first))
        self.assertEqual(self.git.history(limit=1, skip=1), (first,))
        self.assertEqual(self.git.history(skip=2), ())
        for message in (" ", "No staged changes"):
            with self.assertRaises(GitServiceError) as raised:
                self.git.commit(message)
            self.assertEqual(raised.exception.operation, "commit")
        self.assertEqual(self.git.status().head, second.oid)

    def test_only_local_branches_are_switch_and_merge_targets(self):
        first = self.record("a", "original\n")
        branch = self.git.create_branch("feature/ui")
        self.assertEqual(branch.oid, first.oid)
        self.assertFalse(branch.current)
        self.assertEqual(self.git.current_branch(), "main")
        run_git(self.root, ["tag", "release"])
        run_git(self.root, ["update-ref", "refs/remotes/origin/remote", first.oid])
        status = self.git.switch_branch("feature/ui")
        self.assertEqual(status.branch, "feature/ui")
        self.assertEqual([(b.name, b.current) for b in self.git.list_branches()],
                         [("feature/ui", True), ("main", False)])
        for name in ("release", "remote", "HEAD", "-", "--force", "@{-1}", first.oid):
            for method in (self.git.merge, self.git.switch_branch):
                with self.subTest(name=name, method=method.__name__), self.assertRaises(GitServiceError) as err:
                    method(name)
                self.assertEqual(err.exception.code, "branch_not_found")
        with self.assertRaises(GitServiceError):
            self.git.create_branch("bad name")
        run_git(self.root, ["switch", "--detach", "HEAD"])
        self.assertIsNone(self.git.current_branch())
        self.assertEqual(self.git.status().head, first.oid)

    def test_blocked_switch_and_merge_preserve_local_edits(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        self.git.switch_branch("topic")
        self.record("a", "topic\n")
        self.git.switch_branch("main")
        self.write("a", "local edits\n")
        before = self.git.status()
        for method in (self.git.switch_branch, self.git.merge):
            with self.subTest(operation=method.__name__), self.assertRaises(GitServiceError) as raised:
                method("topic")
            self.assertEqual(raised.exception.operation, method.__name__)
            self.assertEqual(self.git.status(), before)
            self.assertEqual((self.root / "a").read_text(), "local edits\n")

    def test_ignored_local_file_is_not_overwritten_on_switch_or_merge(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        self.git.switch_branch("topic")
        self.record("app.config", "topic config\n")
        self.git.switch_branch("main")
        self.write(".gitignore", "app.config\n")
        self.write("app.config", "local config\n")
        for method in (self.git.switch_branch, self.git.merge):
            with self.subTest(operation=method.__name__), self.assertRaises(GitServiceError):
                method("topic")
            self.assertEqual(self.git.current_branch(), "main")
            self.assertEqual((self.root / "app.config").read_text(), "local config\n")

    def test_fast_forward_then_up_to_date(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        self.git.switch_branch("topic")
        tip = self.record("a", "topic\n")
        self.git.switch_branch("main")
        result = self.git.merge("topic")
        self.assertEqual(result.outcome, "fast_forward")
        self.assertEqual(result.status.head, tip.oid)
        self.assertFalse(result.status.merge_in_progress)
        self.assertEqual(self.git.merge("topic").outcome, "up_to_date")
        with self.assertRaises(GitServiceError) as raised:
            self.git.abort_merge()
        self.assertEqual(raised.exception.code, "no_merge")
        self.assertEqual(self.git.status(), result.status)

    def test_clean_divergent_merge_requires_explicit_commit(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        theirs = self.record("b", "main\n")
        self.git.switch_branch("topic")
        ours = self.record("c", "topic\n")
        result = self.git.merge("main")
        self.assertEqual(result.outcome, "pending_commit")
        self.assertTrue(result.status.merge_in_progress)
        self.assertEqual(result.status.conflicts, ())
        self.assertEqual(result.status.head, ours.oid)
        self.assertIn("+main", self.git.diff(staged=True).patch)
        merge = self.git.commit("Merge main")
        self.assertEqual(merge.parents, (ours.oid, theirs.oid))
        self.assertFalse(self.git.status().merge_in_progress)

    def test_abort_refuses_unrelated_new_file_staged_during_conflict_after_reopening(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        self.record("a", "main\n")
        self.git.switch_branch("topic")
        self.record("a", "topic\n")
        self.assertEqual(self.git.merge("main").outcome, "conflicted")
        conflict = capture_conflict(self.root, "a")
        self.write("my notes.txt", "keep this draft\n")
        before = self.git.stage(["my notes.txt"])
        with self.assertRaises(GitServiceError) as raised:
            GitService.open(self.root).abort_merge()
        self.assertEqual((raised.exception.operation, raised.exception.code), ("abort_merge", "unsafe_abort"))
        self.assertIn("my notes.txt", raised.exception.message)
        self.assertEqual(self.git.status(), before)
        self.assertEqual(capture_conflict(self.root, "a"), conflict)
        self.assertEqual(run_git(self.root, ["show", ":my notes.txt"]), "keep this draft\n")
        self.assertEqual((self.root / "my notes.txt").read_text(), "keep this draft\n")

    def test_abort_distinguishes_merge_changes_from_later_staged_edits(self):
        self.record("notes", "original\n")
        self.git.create_branch("topic")
        self.record("incoming", "from main\n")
        self.git.switch_branch("topic")
        self.record("ours", "topic\n")
        self.assertEqual(self.git.merge("main").outcome, "pending_commit")
        self.write("notes", "new draft\n")
        before = self.git.stage(["notes"])
        with self.assertRaises(GitServiceError) as raised:
            self.git.abort_merge()
        self.assertEqual(raised.exception.code, "unsafe_abort")
        self.assertIn("notes", raised.exception.message)
        self.assertEqual(self.git.status(), before)
        self.assertEqual(run_git(self.root, ["show", ":notes"]), "new draft\n")
        self.assertEqual((self.root / "notes").read_text(), "new draft\n")
        self.git.unstage(["notes"])
        self.assertFalse(self.git.abort_merge().merge_in_progress)
        self.assertFalse((self.root / "incoming").exists())
        self.assertEqual((self.root / "notes").read_text(), "new draft\n")

    def test_abort_preserves_manual_edits_to_an_unmerged_file_after_reopening(self):
        path = "src/[a].txt"
        self.record(path, "base\n")
        self.git.create_branch("topic")
        self.record(path, "main\n")
        self.git.switch_branch("topic")
        self.record(path, "topic\n")
        self.assertEqual(self.git.merge("main").outcome, "conflicted")
        self.write(path, "my unfinished resolution\n")
        before = capture_conflict(self.root, path)
        with self.assertRaises(GitServiceError) as raised:
            GitService.open(self.root).abort_merge()
        self.assertEqual(raised.exception.code, "unsafe_abort")
        self.assertIn(path, raised.exception.message)
        self.assertTrue(self.git.status().merge_in_progress)
        self.assertEqual(capture_conflict(self.root, path), before)

    def test_abort_preserves_unstaged_deletion_of_conflicted_file(self):
        self.record("note", "base\n")
        self.git.create_branch("other")
        self.record("note", "main\n")
        self.git.switch_branch("other")
        self.record("note", "other\n")
        self.assertEqual(self.git.merge("main").outcome, "conflicted")
        (self.root / "note").unlink()
        with self.assertRaises(GitServiceError) as raised:
            self.git.abort_merge()
        self.assertEqual(raised.exception.code, "unsafe_abort")
        self.assertEqual(self.git.status().conflicts, ("note",))
        self.assertFalse((self.root / "note").exists())

    def test_abort_refuses_when_git_has_no_initial_merge_snapshot(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        self.record("a", "main\n")
        self.git.switch_branch("topic")
        self.record("b", "topic\n")
        # Git's resolve strategy leaves MERGE_HEAD but does not record AUTO_MERGE.
        run_git(self.root, ["merge", "--no-commit", "-s", "resolve", "main"])
        self.write("b", "later work\n")
        before = self.git.stage(["b"])
        self.assertTrue(before.merge_in_progress)
        with self.assertRaises(GitServiceError) as raised:
            self.git.abort_merge()
        self.assertEqual(raised.exception.code, "unsafe_abort")
        self.assertEqual(self.git.status(), before)
        self.assertEqual(run_git(self.root, ["show", ":b"]), "later work\n")
        self.assertEqual((self.root / "b").read_text(), "later work\n")

    def test_conflict_is_available_for_review_then_abort_restores_original_state(self):
        self.record("notes", "unchanged\n")
        self.record("src/value.txt", "base\n")
        self.git.create_branch("topic")
        self.record("src/value.txt", "theirs\n")
        self.git.switch_branch("topic")
        self.record("src/value.txt", "ours\n")
        self.write("notes", "keep this edit\n")
        before = self.git.status()
        result = self.git.merge("main")
        self.assertEqual(result.outcome, "conflicted")
        self.assertTrue(result.status.merge_in_progress)
        self.assertEqual(result.status.head, before.head)
        self.assertEqual(result.status.conflicts, ("src/value.txt",))
        self.assertEqual(list(result.status.conflicts), get_conflicting_files(self.root))
        state = capture_conflict(self.root, result.status.conflicts[0])
        self.assertEqual(state.versions, {"base": "base\n", "ours": "ours\n", "theirs": "theirs\n"})
        self.assertIn(b"<<<<<<<", state.working_tree_content)
        for method in (self.git.stage, self.git.unstage):
            with self.assertRaises(GitServiceError) as raised:
                method(["src/value.txt"])
            self.assertEqual(raised.exception.code, "unmerged_path")
        with self.assertRaises(GitServiceError) as active:
            self.git.merge("main")
        self.assertEqual(active.exception.code, "merge_in_progress")
        self.assertEqual(capture_conflict(self.root, "src/value.txt"), state)
        self.assertEqual(GitService.open(self.root).abort_merge(), before)
        self.assertEqual((self.root / "src/value.txt").read_text(), "ours\n")
        self.assertEqual((self.root / "notes").read_text(), "keep this edit\n")

    def test_merge_does_not_silently_choose_a_side_from_branch_config(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        self.record("a", "main\n")
        self.git.switch_branch("topic")
        self.record("a", "topic\n")
        run_git(self.root, ["config", "branch.topic.mergeOptions", "-Xours"])
        run_git(self.root, ["config", "rerere.enabled", "true"])
        result = self.git.merge("main")
        self.assertEqual(result.outcome, "conflicted")
        self.assertEqual(result.status.conflicts, ("a",))
        self.assertFalse((self.root / ".git/rr-cache").exists())
        self.assertEqual(run_git(self.root, ["config", "branch.topic.mergeOptions"]).strip(), "-Xours")
        self.assertEqual(run_git(self.root, ["config", "rerere.enabled"]).strip(), "true")

    def test_modify_delete_conflict_does_not_require_three_index_stages(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        (self.root / "a").unlink()
        self.git.stage(["a"])
        self.git.commit("Remove a")
        self.git.switch_branch("topic")
        self.record("a", "modified\n")
        result = self.git.merge("main")
        self.assertEqual(result.outcome, "conflicted")
        self.assertEqual(result.status.files, (FileStatus("a", "U", "D", conflicted=True),))
        self.assertIsNone(capture_conflict(self.root, "a").theirs)
        self.assertFalse(self.git.abort_merge().merge_in_progress)
        self.assertEqual((self.root / "a").read_text(), "modified\n")

    def test_merge_state_is_local_to_the_linked_worktree(self):
        self.record("a", "base\n")
        self.git.create_branch("topic")
        self.record("a", "main\n")
        other = self.sandbox / "linked"
        run_git(self.root, ["worktree", "add", str(other), "topic"])
        linked = GitService.open(other)
        (other / "a").write_text("topic\n", encoding="utf-8")
        linked.stage(["a"])
        linked.commit("Change topic")
        self.assertEqual(linked.merge("main").outcome, "conflicted")
        self.assertTrue(linked.status().merge_in_progress)
        self.assertFalse(self.git.status().merge_in_progress)
        self.assertFalse(linked.abort_merge().merge_in_progress)
        self.assertEqual((other / "a").read_text(), "topic\n")
        self.assertEqual((self.root / "a").read_text(), "main\n")

    def test_router_skips_seen_evidence_across_requests(self):
        self.record("helpers.py", "def normalize(value):\n    return value / 100\n")
        requests = [
            ContextRequest(type=kind, query="normalize", reason="Check the scaling rule.")
            for kind in ("definition", "text_search")
        ]
        seen = set()
        first = retrieve_context(self.git.root, None, requests, seen_evidence=seen)
        self.assertIn("Symbol: normalize", first)
        self.assertIn("Search results", first)
        self.assertEqual(retrieve_context(self.git.root, None, requests, seen_evidence=seen), "")


if __name__ == "__main__":
    unittest.main()
