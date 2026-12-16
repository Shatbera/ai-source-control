"""Compare three repository contexts for the same merge conflict."""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from experiments.basic_merge.merge_experiment import analyze_conflict


MODEL = "gpt-6-luna"
RESULTS_PATH = Path(__file__).with_name("context_experiment_results.json")
CONFLICT = {
    "base": "def prepare_values(values):\n    return normalize(values)",
    "ours": "def prepare_values(values):\n    return normalize(values, clamp=True)",
    "theirs": "def prepare_values(values):\n    return standardize(values)",
}

NORMALIZE = """def normalize(values, clamp=False):
    transformed = [v / 100 for v in values]
    if clamp:
        return [max(-1, min(1, v)) for v in transformed]
    return transformed"""

STANDARDIZE_WITH_CLAMP = """def standardize(values, clamp=False):
    transformed = [(v - 50) / 10 for v in values]
    if clamp:
        return [max(-1, min(1, v)) for v in transformed]
    return transformed"""

STANDARDIZE_WITHOUT_CLAMP = """def standardize(values):
    transformed = [(v - 50) / 10 for v in values]
    return transformed"""

SCENARIOS = (
    ("A", "No context", None),
    ("B", "Compatible context", f"{NORMALIZE}\n\n{STANDARDIZE_WITH_CLAMP}"),
    ("C", "Potentially incompatible context", f"{NORMALIZE}\n\n{STANDARDIZE_WITHOUT_CLAMP}"),
)


def main():
    load_dotenv(override=True)
    results = {"model": MODEL, "conflict": CONFLICT, "scenarios": {}}

    with OpenAI(api_key=os.getenv("OPENAI_API_KEY_DEV")) as client:
        for name, label, context in SCENARIOS:
            analysis = analyze_conflict(client, MODEL, **CONFLICT, context=context)
            if analysis is None:
                raise RuntimeError(f"Scenario {name} returned no parsed response.")

            response = analysis.model_dump(mode="json")
            print(f"\n{name} — {label}", flush=True)
            print(json.dumps(response, indent=2, ensure_ascii=False), flush=True)
            results["scenarios"][name] = {"label": label, "context": context, "response": response}

    RESULTS_PATH.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\nResults saved to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
