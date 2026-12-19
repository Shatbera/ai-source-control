"""Run two-pass conflict resolution on a disposable Git repository."""

import logging
import os
import sys
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from openai import OpenAI

from experiments.context_engineering.context_experiment import CONFLICT, MODEL, NORMALIZE, STANDARDIZE_WITH_CLAMP
from experiments.git_integration.git_experiment import get_conflict_versions, get_conflicting_files, run_git
from experiments.resolution_pipeline import resolve_conflict


CONFLICT_FILE = "prepare_values.py"
HELPERS_FILE = "transforms.py"
HELPER_IMPORT = "from transforms import normalize, standardize\n\n\n"


def create_conflicted_repo(repo_path: Path) -> None:
    run_git(repo_path, ["init", "--initial-branch=ours", "--template="])
    run_git(repo_path, ["config", "user.name", "Merge Experiment"])
    run_git(repo_path, ["config", "user.email", "merge-experiment@example.invalid"])
    run_git(repo_path, ["config", "commit.gpgsign", "false"])
    run_git(repo_path, ["config", "core.hooksPath", os.devnull])

    conflict_file = repo_path / CONFLICT_FILE
    conflict_file.write_text(HELPER_IMPORT + CONFLICT["base"] + "\n", encoding="utf-8")
    (repo_path / HELPERS_FILE).write_text(f"{NORMALIZE}\n\n\n{STANDARDIZE_WITH_CLAMP}\n", encoding="utf-8")
    run_git(repo_path, ["add", CONFLICT_FILE, HELPERS_FILE])
    run_git(repo_path, ["commit", "-m", "Add transformation helpers and base call"])
    run_git(repo_path, ["branch", "theirs"])

    for branch in ("ours", "theirs"):
        run_git(repo_path, ["switch", branch])
        conflict_file.write_text(HELPER_IMPORT + CONFLICT[branch] + "\n", encoding="utf-8")
        run_git(repo_path, ["commit", "-am", f"Update prepare_values on {branch}"])

    run_git(repo_path, ["switch", "ours"])
    try:
        run_git(repo_path, ["merge", "--no-edit", "theirs"])
    except CalledProcessError as error:
        if error.returncode != 1 or get_conflicting_files(repo_path) != [CONFLICT_FILE]:
            raise
    else:
        raise RuntimeError(f"Expected a merge conflict in {CONFLICT_FILE}.")


def main():
    load_dotenv(override=True)
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="%(message)s")
    logging.getLogger("experiments.resolution_pipeline").setLevel(logging.DEBUG)

    with TemporaryDirectory(prefix="two-pass-merge-") as directory:
        repo_path = Path(directory)
        create_conflicted_repo(repo_path)
        conflicts = get_conflict_versions(repo_path, CONFLICT_FILE)
        print(f"Conflicting file {CONFLICT_FILE}", flush=True)
        with OpenAI(api_key=os.getenv("OPENAI_API_KEY_DEV")) as client:
            analysis = resolve_conflict(client, MODEL, repo_path, **conflicts, max_analysis_calls=2)

        print(f"Final analysis\n{analysis.model_dump_json(indent=2)}", flush=True)


if __name__ == "__main__":
    main()
