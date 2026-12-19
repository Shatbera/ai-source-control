"""Local working-tree operations for CLI and desktop callers. No UI or AI calls."""

import os
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path, PurePosixPath
from subprocess import CalledProcessError
from typing import Literal

from experiments.git_integration.git_experiment import run_git


class GitServiceError(Exception):
    """A stable category for callers, plus Git's diagnostic for display."""

    def __init__(self, operation: str, code: str, message: str, exit_code: int | None = None):
        super().__init__(message)
        self.operation = operation
        self.code = code
        self.message = message
        self.exit_code = exit_code


@dataclass(frozen=True)
class FileStatus:
    path: str
    index: str
    worktree: str
    original_path: str | None = None
    conflicted: bool = False


@dataclass(frozen=True)
class RepositoryStatus:
    branch: str | None
    head: str | None
    files: tuple[FileStatus, ...]
    merge_in_progress: bool

    @property
    def conflicts(self) -> tuple[str, ...]:
        return tuple(file.path for file in self.files if file.conflicted)


@dataclass(frozen=True)
class Branch:
    name: str
    oid: str
    current: bool


@dataclass(frozen=True)
class Diff:
    staged: bool
    paths: tuple[str, ...]
    patch: str


@dataclass(frozen=True)
class Commit:
    oid: str
    parents: tuple[str, ...]
    author_name: str
    author_email: str
    authored_at: str
    message: str


@dataclass(frozen=True)
class MergeResult:
    outcome: Literal["up_to_date", "fast_forward", "pending_commit", "conflicted"]
    status: RepositoryStatus


def _git(root: Path, operation: str, *args: str) -> str:
    try:
        output = run_git(root, ["--literal-pathspecs", *args], text=False)
    except CalledProcessError as error:
        # diff --no-index exits with 1 when it successfully produces a patch.
        if args[:2] == ("diff", "--no-index") and error.returncode == 1 and error.stdout and not error.stderr:
            output = error.stdout
        else:
            detail = (error.stderr or error.stdout).decode("utf-8", "replace").strip()
            raise GitServiceError(operation, "git_failed", detail, error.returncode) from error
    except OSError as error:
        raise GitServiceError(operation, "os_error", str(error)) from error
    except ValueError as error:
        raise GitServiceError(operation, "invalid_argument", str(error)) from error
    return output.decode("utf-8", "surrogateescape")


def _paths(operation: str, paths: Sequence[str]) -> tuple[str, ...]:
    selected = () if isinstance(paths, (str, bytes)) else tuple(paths)
    if not selected:
        raise GitServiceError(operation, "invalid_path", "Select one or more repository files.")
    for path in selected:
        if not isinstance(path, str) or "\0" in path or any(
            part in ("", ".", "..") or part.casefold() == ".git" for part in path.split("/")
        ):
            raise GitServiceError(operation, "invalid_path", f"Invalid repository path: {path!r}")
    return selected


@dataclass(frozen=True)
class GitService:
    """Use init() or open() to bind the service to a local worktree.

    Paths are literal Git paths relative to root. Results are snapshots.
    Use status().conflicts to start the existing conflict review workflow.
    Git failures raise GitServiceError, while merge conflicts are normal results.
    """

    root: Path

    @classmethod
    def init(cls, path: str | Path, *, initial_branch: str | None = None) -> "GitService":
        args = [] if initial_branch is None else [f"--initial-branch={initial_branch}"]
        _git(Path.cwd(), "init", "init", "--quiet", *args, "--", os.fspath(path))
        return cls.open(path)

    @classmethod
    def open(cls, path: str | Path) -> "GitService":
        root = _git(Path(path), "open", "rev-parse", "--show-toplevel")
        return cls(Path(root.removesuffix("\n")))

    def _merging(self) -> bool:
        path = _git(self.root, "status", "rev-parse", "--git-path", "MERGE_HEAD")
        return (self.root / path.removesuffix("\n")).is_file()

    def status(self) -> RepositoryStatus:
        """Porcelain v2 XY codes use '.' for unchanged and '?' for untracked."""
        data = _git(self.root, "status", "--no-optional-locks", "status", "--porcelain=v2",
                    "--branch", "--no-ahead-behind", "--untracked-files=all", "-z")
        branch = head = None
        files = []
        # NUL-delimited records preserve spaces, tabs and newlines in filenames.
        records = iter(data.split("\0"))
        for record in records:
            if record.startswith("# branch.head "):
                name = record.removeprefix("# branch.head ")
                branch = None if name == "(detached)" else name
            elif record.startswith("# branch.oid "):
                oid = record.removeprefix("# branch.oid ")
                head = None if oid == "(initial)" else oid
            elif record.startswith("? "):
                files.append(FileStatus(record[2:], "?", "?"))
            elif record.startswith(("1 ", "2 ", "u ")):
                kind = record[0]
                fields = {"1": 8, "2": 9, "u": 10}[kind]
                path = record.split(" ", fields)[-1]
                original = next(records) if kind == "2" else None
                files.append(FileStatus(path, record[2], record[3], original, kind == "u"))
        return RepositoryStatus(branch, head, tuple(files), self._merging())

    def current_branch(self) -> str | None:
        """Return the branch name, including before the first commit, or None if detached."""
        name = _git(self.root, "current_branch", "branch", "--show-current")
        return name.removesuffix("\n") or None

    def list_branches(self) -> tuple[Branch, ...]:
        data = _git(self.root, "list_branches", "for-each-ref", "--sort=refname",
                    "--format=%(refname:lstrip=2)%00%(objectname)%00%(HEAD)", "refs/heads/")
        branches = []
        for line in data.split("\n"):
            if line:
                name, oid, marker = line.split("\0")
                branches.append(Branch(name, oid, marker == "*"))
        return tuple(branches)

    def _local_branch(self, operation: str, name: str) -> Branch:
        for branch in self.list_branches():
            if branch.name == name:
                return branch
        raise GitServiceError(operation, "branch_not_found", f"No local branch named {name!r}.")

    def create_branch(self, name: str) -> Branch:
        """Create at HEAD without switching or setting a remote upstream."""
        if not name or name.startswith("-") or "@{" in name:
            raise GitServiceError("create_branch", "invalid_branch", f"Invalid branch name: {name!r}")
        _git(self.root, "create_branch", "branch", "--no-track", "--", name)
        return self._local_branch("create_branch", name)

    def switch_branch(self, name: str) -> RepositoryStatus:
        self._local_branch("switch_branch", name)
        _git(self.root, "switch_branch", "switch", "--no-guess", "--no-overwrite-ignore",
             "--no-recurse-submodules", "--", name)
        return self.status()

    def diff(self, *, staged: bool = False, paths: Sequence[str] | None = None) -> Diff:
        """Preview worktree changes including untracked files, or just staged changes."""
        selected = () if paths is None else _paths("diff", paths)
        flags = ["--no-ext-diff", "--no-textconv", "--no-color"]
        if staged:
            flags.append("--cached")
        patches = [_git(self.root, "diff", "diff", *flags, "--", *selected)]
        if not staged:
            untracked = _git(self.root, "diff", "ls-files", "--others", "--exclude-standard",
                             "-z", "--", *selected)
            for path in untracked.split("\0"):
                target = self.root / path
                if not path or target.is_symlink() or not target.is_file():
                    continue
                # A bare "-" means stdin to diff --no-index.
                name = "./-" if path == "-" else path
                patches.append(_git(self.root, "diff", "diff", "--no-index", *flags, "--", os.devnull, name))
        return Diff(staged, selected, "".join(patches))

    def _selection(self, operation: str, paths: Sequence[str]) -> tuple[tuple[str, ...], RepositoryStatus]:
        selected = _paths(operation, paths)
        status = self.status()
        targets = set(selected)
        # Even a literal directory path can match a whole subtree, including deleted files.
        for file in status.files:
            if file.conflicted and file.path in targets:
                raise GitServiceError(operation, "unmerged_path", f"Review the conflict first: {file.path!r}")
            for name in (file.path, file.original_path):
                if name and any(str(parent) in targets for parent in PurePosixPath(name).parents):
                    raise GitServiceError(operation, "invalid_path", "Select individual files.")
        for path in selected:
            target = self.root / path
            if not target.is_symlink() and target.is_dir():
                raise GitServiceError(operation, "invalid_path", f"Select individual files: {path!r}")
        return selected, status

    def stage(self, paths: Sequence[str]) -> RepositoryStatus:
        selected, _ = self._selection("stage", paths)
        _git(self.root, "stage", "add", "--", *selected)
        return self.status()

    def unstage(self, paths: Sequence[str]) -> RepositoryStatus:
        """Restore only selected index entries, including on an unborn branch."""
        selected, status = self._selection("unstage", paths)
        # Before the first commit the baseline is Git's empty tree, in the repo's hash format.
        source = status.head or _git(self.root, "unstage", "hash-object", "-t", "tree", os.devnull).strip()
        _git(self.root, "unstage", "restore", "--staged", f"--source={source}", "--", *selected)
        return self.status()

    def commit(self, message: str) -> Commit:
        if not message.strip():
            raise GitServiceError("commit", "invalid_message", "A commit message is required.")
        _git(self.root, "commit", "commit", "--message", message)
        return self.history(limit=1)[0]

    def history(self, limit: int = 50, *, skip: int = 0) -> tuple[Commit, ...]:
        if limit < 1 or skip < 0:
            raise GitServiceError("history", "invalid_range", "Use a positive limit and nonnegative skip.")
        head = _git(self.root, "history", "rev-parse", "--revs-only", "HEAD").strip()
        if not head:
            return ()
        data = _git(self.root, "history", "log", "--no-decorate", "--no-color", "--no-show-signature",
                    "-z", "--format=%H%x00%P%x00%an%x00%ae%x00%aI%x00%B",
                    f"--max-count={limit}", f"--skip={skip}", head, "--")
        if not data:
            return ()
        return tuple(
            Commit(oid, tuple(parents.split()), author, email, date, message.removesuffix("\n"))
            for oid, parents, author, email, date, message in batched(data.removesuffix("\0").split("\0"), 6)
        )

    def merge(self, name: str) -> MergeResult:
        """Allow fast-forwards. Leave divergent merges open for review and an explicit commit."""
        self._local_branch("merge", name)
        before = self.status()
        if before.merge_in_progress or before.conflicts:
            raise GitServiceError("merge", "merge_in_progress", "Finish the current conflict or merge first.")
        # Do not silently reuse a recorded resolution or a branch preference such as -Xours.
        options = ["-c", "rerere.enabled=false"]
        if before.branch:
            options.extend(["-c", f"branch.{before.branch}.mergeOptions="])
        try:
            _git(self.root, "merge", *options, "merge", "--ff", "--no-commit",
                 "--no-edit", "--no-autostash", "--no-overwrite-ignore", "--", f"refs/heads/{name}")
        except GitServiceError as error:
            if error.exit_code == 1:
                after = self.status()
                if after.merge_in_progress and after.conflicts:
                    return MergeResult("conflicted", after)
            raise

        after = self.status()
        if after.merge_in_progress:
            return MergeResult("pending_commit", after)
        return MergeResult("up_to_date" if before.head == after.head else "fast_forward", after)

    def abort_merge(self) -> RepositoryStatus:
        """Protect staged work and edits to unresolved files made during the merge."""
        if not self._merging():
            raise GitServiceError("abort_merge", "no_merge", "There is no merge to abort.")
        try:
            baseline = _git(self.root, "abort_merge", "show-ref", "--verify", "--hash", "AUTO_MERGE").strip()
        except GitServiceError as error:
            raise GitServiceError(
                "abort_merge", "unsafe_abort", "Cannot verify the initial merge result. Merge left in progress.",
                error.exit_code,
            ) from error

        # Lowercase 'u' excludes unmerged entries. Git already staged the clean parts
        # of the merge, so comparing against HEAD would also flag those changes.
        changed = _git(self.root, "abort_merge", "diff", "--cached", "--name-only", "-z",
                       "--diff-filter=u", "--no-renames", "--ignore-submodules=none", baseline, "--")
        if changed:
            paths = ", ".join(repr(path) for path in changed.split("\0") if path)
            raise GitServiceError(
                "abort_merge", "unsafe_abort", f"Aborting could discard changes staged during the merge: {paths}",
            )
        # Unmerged paths can contain manual work that exists only on disk.
        # Compare those files with the original merge output, including its markers.
        conflicts = self.status().conflicts
        if conflicts:
            edited = _git(self.root, "abort_merge", "diff", "--name-only", "-z",
                          "--no-ext-diff", "--no-textconv", "--no-renames",
                          "--ignore-submodules=none", baseline, "--", *conflicts)
            if edited:
                paths = ", ".join(repr(path) for path in edited.split("\0") if path)
                raise GitServiceError(
                    "abort_merge", "unsafe_abort", f"Aborting could discard edits to conflicted files: {paths}",
                )
        _git(self.root, "abort_merge", "merge", "--abort")
        return self.status()
