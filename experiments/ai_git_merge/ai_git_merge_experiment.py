"""Review AI proposals for unresolved Git conflicts, one file at a time."""

import argparse
import difflib
import os
import sys
from pathlib import Path
from subprocess import CalledProcessError

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError

from experiments.basic_merge.models import ConflictAnalysis
from experiments.git_integration.git_experiment import get_conflicting_files, run_git
from experiments.git_integration.resolution_application import apply_resolution, capture_conflict
from experiments.repository_inspection.symbol_index import build_symbol_index
from experiments.resolution_pipeline import resolve_conflict


MODEL = "gpt-6-luna"


def _display(text: str) -> str:
    """Escape terminal controls in untrusted output while preserving the original proposal."""
    return "".join(
        char if char.isprintable() or char in "\n\t" else repr(char)[1:-1]
        for char in text
    )


def _select_proposal(analysis: ConflictAnalysis) -> str | None:
    print(f"{analysis.status}\n{_display(analysis.explanation)}")
    if analysis.status == "insufficient_context":
        return None
    if analysis.status == "resolvable":
        if analysis.merged_code is not None:
            print(f"\nProposed resolution\n{_display(analysis.merged_code) or '(empty file)'}")
        return analysis.merged_code

    if not analysis.options:
        return None
    choices = {str(number): option for number, option in enumerate(analysis.options, start=1)}
    for number, option in choices.items():
        print(f"\n{number}. {_display(option.description)}")
        print(_display(option.code) or "(empty file)")
    while True:
        choice = input("Choose an option number, or press Enter to skip: ").strip()
        if not choice:
            return None
        if choice in choices:
            return choices[choice].code
        print(f"Choose a number from 1 to {len(analysis.options)}.")


def _preview(path: str, original: str, proposed: str) -> None:
    print("\nWorking tree → proposed resolution")
    if original == proposed:
        print("The contents already match. Approval will stage the current file.")
        return
    for line in difflib.unified_diff(
        original.splitlines(keepends=True), proposed.splitlines(keepends=True),
        fromfile=f"a/{path}", tofile=f"b/{path}",
    ):
        print(_display(line), end="")
        if not line.endswith("\n"):
            print("\n\\ No newline at end of file")


def review_conflicts(client: OpenAI, repo: Path, conflicting_files: list[str]) -> int:
    symbol_index = None
    staged = 0
    for path in conflicting_files:
        print(f"\nConflicting file {path!r}", flush=True)
        try:
            state = capture_conflict(repo, path)
            original = state.working_tree_content.decode("utf-8")
            if symbol_index is None:
                symbol_index = build_symbol_index(repo)
            analysis = resolve_conflict(
                client, MODEL, state.repo_path, **state.versions,
                symbol_index=symbol_index, conflict_path=state.file_path,
            )
            proposed = _select_proposal(analysis)
            if proposed is None:
                print("Skipped.")
                continue

            _preview(path, original, proposed)
            answer = input(f"Apply and stage {path!r}? [y/N] ").strip().lower()
            if answer not in ("y", "yes"):
                print("Skipped.")
                continue
            apply_resolution(state, proposed, approved=True)
            # Later conflicts may depend on a definition in the newly resolved file.
            symbol_index = None
            staged += 1
            print(f"Staged {path!r}.")
        except OpenAIError as error:
            print(f"Analysis failed ({type(error).__name__}).", file=sys.stderr)
        except (CalledProcessError, OSError, RuntimeError, ValueError) as error:
            print(f"Could not resolve {path!r}. {_display(str(error))}", file=sys.stderr)

    print(f"\nConflicting files staged: {staged}/{len(conflicting_files)}")
    return 0 if staged == len(conflicting_files) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "repo", type=Path, nargs="?", default=Path.cwd(), help="Git repository (default: current directory)",
    )
    args = parser.parse_args(argv)
    try:
        repo = Path(run_git(args.repo, ["rev-parse", "--show-toplevel"]).removesuffix("\n"))
        conflicting_files = get_conflicting_files(repo)
    except (CalledProcessError, OSError) as error:
        parser.error(f"Cannot inspect the Git working tree at {str(args.repo)!r} ({type(error).__name__})")
    if not conflicting_files:
        print("No unresolved conflicts.")
        return 0

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    api_key = os.getenv("OPENAI_API_KEY_DEV")
    if not api_key:
        parser.error("Set OPENAI_API_KEY_DEV to analyze conflicts.")
    try:
        with OpenAI(api_key=api_key) as client:
            return review_conflicts(client, repo, conflicting_files)
    except (EOFError, KeyboardInterrupt):
        print("\nReview stopped.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
