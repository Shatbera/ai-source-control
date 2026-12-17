import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from experiments.git_integration.git_experiment import get_conflicting_files, get_conflict_versions
from experiments.repository_inspection.symbol_index import build_symbol_index
from experiments.resolution_pipeline import resolve_conflict


MODEL = "gpt-6-luna"
REPO_PATH = Path("/Users/tornike/Documents/GitHub/merge-playground")


def main():
    conflicting_files = get_conflicting_files(REPO_PATH)
    if not conflicting_files:
        return

    symbol_index = build_symbol_index(REPO_PATH)
    load_dotenv(override=True)
    with OpenAI(api_key=os.getenv("OPENAI_API_KEY_DEV")) as client:
        for file_path in conflicting_files:
            conflicts = get_conflict_versions(REPO_PATH, file_path)
            analysis = resolve_conflict(
                client, MODEL, REPO_PATH, **conflicts, symbol_index=symbol_index, conflict_path=file_path,
            )
            print(f"\nConflicting file {file_path}\n{analysis.model_dump_json(indent=2)}")


if __name__ == "__main__":
    main()
