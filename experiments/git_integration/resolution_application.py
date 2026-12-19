"""Capture a Git conflict and apply explicitly approved text to that same file."""

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from subprocess import CalledProcessError
from tempfile import NamedTemporaryFile

from experiments.git_integration.git_experiment import run_git


class StaleConflictError(RuntimeError):
    """The captured conflict must be reviewed again before applying a resolution."""


@dataclass(frozen=True)
class ConflictState:
    repo_path: Path
    file_path: str
    base: str | None
    ours: str | None
    theirs: str | None
    working_tree_content: bytes = field(repr=False)
    _index_entries: str = field(repr=False)
    _file_mode: int = field(repr=False)

    @property
    def versions(self) -> dict[str, str | None]:
        return {"base": self.base, "ours": self.ours, "theirs": self.theirs}


def _safe_path(repo: Path, file_path: str) -> Path:
    parts = file_path.split("/")
    if (
        any(part in ("", ".", "..") or part.rstrip(" .").casefold() == ".git" for part in parts)
        or any(char in file_path for char in "\0\r\n\\")
        or PureWindowsPath(file_path).drive
    ):
        raise ValueError(f"Expected a safe Git-relative file path, got {file_path!r}")

    path = repo.joinpath(*parts)
    if path.resolve() != path:
        raise ValueError(f"Symlinks are unsafe for resolution application: {file_path!r}")
    return path


def _unmerged_entries(repo: Path, file_path: str) -> str:
    return run_git(repo, [
        "-c", "core.fsmonitor=false", "--literal-pathspecs",
        "ls-files", "--unmerged", "-z", "--", file_path,
    ])


def _read_regular_file(path: Path) -> tuple[bytes, int]:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Resolution requires a regular working-tree file: {path.name!r}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as file:
        opened = os.fstat(file.fileno())
        if not stat.S_ISREG(opened.st_mode):
            raise ValueError(f"Resolution requires a regular working-tree file: {path.name!r}")
        content = file.read()
        current = path.lstat()
        if (
            not os.path.samestat(opened, current)
            or opened.st_mtime_ns != current.st_mtime_ns
            or opened.st_ctime_ns != current.st_ctime_ns
        ):
            raise StaleConflictError(f"Working-tree file changed while reading: {path.name!r}")
        return content, stat.S_IMODE(opened.st_mode)


def capture_conflict(repo_path: str | Path, file_path: str | Path) -> ConflictState:
    """Snapshot the unmerged stages and raw working-tree bytes before analysis."""
    file_path = os.fspath(file_path)
    repo = Path(run_git(repo_path, ["rev-parse", "--show-toplevel"]).removesuffix("\n")).resolve()
    _safe_path(repo, file_path)
    entries = _unmerged_entries(repo, file_path)
    if not entries:
        raise StaleConflictError(f"No unmerged index entries for {file_path!r}")

    versions = {}
    for entry in entries.rstrip("\0").split("\0"):
        metadata, entry_path = entry.split("\t", 1)
        mode, object_id, stage = metadata.split()
        if entry_path != file_path or mode not in ("100644", "100755"):
            raise ValueError(f"Resolution requires a regular Git file conflict: {file_path!r}")
        versions[stage] = run_git(repo, ["cat-file", "blob", object_id], text=False).decode("utf-8")

    working_tree, mode = _read_regular_file(_safe_path(repo, file_path))
    if _unmerged_entries(repo, file_path) != entries:
        raise StaleConflictError(f"Unmerged index entries changed while capturing {file_path!r}")
    return ConflictState(
        repo, file_path, versions.get("1"), versions.get("2"), versions.get("3"), working_tree, entries, mode,
    )


def _verify_current(state: ConflictState, expected_content: bytes) -> Path:
    path = _safe_path(state.repo_path, state.file_path)
    entries = _unmerged_entries(state.repo_path, state.file_path)
    if not entries or entries != state._index_entries:
        raise StaleConflictError(f"Unmerged index entries changed for {state.file_path!r}")
    try:
        current = _read_regular_file(path)
    except (FileNotFoundError, NotADirectoryError) as error:
        raise StaleConflictError(f"Working-tree file disappeared: {state.file_path!r}") from error
    if current != (expected_content, state._file_mode):
        raise StaleConflictError(f"Working-tree file changed for {state.file_path!r}")
    return path


@contextmanager
def _prepared_write(path: Path, contents: bytes, mode: int) -> Iterator[Path]:
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".resolution-", delete=False) as file:
            temporary_path = Path(file.name)
            file.write(contents)
            file.flush()
            os.fsync(file.fileno())
        temporary_path.chmod(mode)
        yield temporary_path
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _reject_external_filters(repo: Path, file_path: str) -> None:
    result = run_git(repo, ["--literal-pathspecs", "check-attr", "-z", "filter", "--", file_path])
    _, _, driver, _ = result.split("\0")
    config_keys = set(run_git(repo, ["config", "--null", "--name-only", "--list"]).split("\0"))
    if config_keys.intersection((f"filter.{driver}.clean", f"filter.{driver}.process")):
        raise ValueError(f"Resolution staging would run an external filter for {file_path!r}")


def apply_resolution(state: ConflictState, approved_code: str, *, approved: bool = False) -> None:
    """Replace and stage one still-current conflict after explicit approval."""
    if approved is not True:
        raise PermissionError("Explicit approval is required to apply a resolution")

    contents = approved_code.encode("utf-8")
    path = _verify_current(state, state.working_tree_content)
    with _prepared_write(path, contents, state._file_mode) as temporary:
        temporary.replace(_verify_current(state, state.working_tree_content))

    try:
        _reject_external_filters(state.repo_path, state.file_path)
        _verify_current(state, contents)
        run_git(state.repo_path, [
            "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false",
            "--literal-pathspecs", "add", "--", state.file_path,
        ])
    except (CalledProcessError, OSError, ValueError, StaleConflictError) as error:
        try:
            _verify_current(state, contents)
            with _prepared_write(path, state.working_tree_content, state._file_mode) as original:
                original.replace(_verify_current(state, contents))
        except (CalledProcessError, OSError, ValueError, StaleConflictError) as restore_error:
            error.add_note(f"Could not restore the captured working-tree file: {restore_error}")
        raise
