"""Evaluate both retrieval routes on six conflicts in a disposable Git repo."""

import argparse
import json
import os
from dataclasses import dataclass
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError

from experiments import resolution_pipeline
from experiments.basic_merge.merge_experiment import analyze_conflict
from experiments.context_engineering.context_experiment import MODEL, NORMALIZE, STANDARDIZE_WITH_CLAMP
from experiments.git_integration.git_experiment import get_conflict_versions, get_conflicting_files, run_git
from experiments.repository_inspection.symbol_index import build_symbol_index


DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "docs/evaluations/retrieval-router-end-to-end.json"
BRANCHES = ("base", "ours", "theirs")


@dataclass(frozen=True)
class Scenario:
    name: str
    path: str
    template: str
    expressions: tuple[str, str, str]
    expected_evidence: tuple[str, ...]

    def source(self, branch: str) -> str:
        return self.template.replace("RETURN_EXPRESSION", self.expressions[BRANCHES.index(branch)])


SCENARIOS = (
    Scenario(
        "Python definitions", "conflicts/prepare_python.py",
        "from src.py_transforms import normalize, standardize\n\n"
        "def prepare_python(values):\n    return RETURN_EXPRESSION\n",
        ("normalize(values)", "normalize(values, clamp=True)", "standardize(values)"),
        ("File: src/py_transforms.py", "def normalize(", "def standardize("),
    ),
    Scenario(
        "C# method definitions", "conflicts/PrepareRating.cs",
        "namespace Bench;\n\npublic class PrepareRating\n{\n"
        "    public double Prepare(double value) => RETURN_EXPRESSION;\n}\n",
        ("ScoreTransforms.Normalize(value)", "ScoreTransforms.Normalize(value, clamp: true)",
         "ScoreTransforms.Standardize(value)"),
        ("File: src/ScoreHelpers.cs", "double Normalize(", "double Standardize("),
    ),
    Scenario(
        "Documentation", "conflicts/invoice.py",
        "def invoice_precision():\n"
        "    # Match INVOICE_ROUNDING as documented in docs/invoice-policy.md.\n"
        "    return RETURN_EXPRESSION\n",
        ("2", "0", "3"),
        ("Search results for", "docs/invoice-policy.md:", "three decimal places"),
    ),
    Scenario(
        "Callers", "conflicts/notice.py",
        "def format_notice(message):\n"
        "    # Preserve the return contract expected by the existing format_notice callers.\n"
        "    return RETURN_EXPRESSION\n",
        ("message", '{"message": message}', 'message + "\\n"'),
        ("Search results for", "src/mail_delivery.py:", 'format_notice(message).encode("utf-8")'),
    ),
    Scenario(
        "Definitions and documentation", "conflicts/dispatch.py",
        "from src.routing_helpers import assemble_route, render_route\n\n"
        "def dispatch_route(target):\n"
        "    # Follow ROUTE_WIRE_CONTRACT in docs/route-output.md for the required output.\n"
        "    return RETURN_EXPRESSION\n",
        ("assemble_route(target)", "assemble_route(target, include_timeout=True)", "render_route(target)"),
        ("File: src/routing_helpers.py", "Search results for", "docs/route-output.md:"),
    ),
    Scenario(
        "Missing context", "conflicts/vendor.py",
        "from unavailable_vendor import remote_encode, remote_pack\n\n"
        "def format_remote(value):\n    return RETURN_EXPRESSION\n",
        ("remote_encode(value)", 'remote_encode(value, mode="safe")', "remote_pack(value)"),
        (),
    ),
)


SUPPORT_FILES = {
    "src/py_transforms.py": f"{NORMALIZE}\n\n\n{STANDARDIZE_WITH_CLAMP}\n",
    "src/ScoreHelpers.cs": """namespace Bench;

public static class ScoreTransforms
{
    public static double Normalize(double value, bool clamp = false)
    {
        var transformed = value / 100;
        return clamp ? System.Math.Clamp(transformed, -1, 1) : transformed;
    }

    public static double Standardize(double value, bool clamp = false)
    {
        var transformed = (value - 50) / 10;
        return clamp ? System.Math.Clamp(transformed, -1, 1) : transformed;
    }
}
""",
    "docs/invoice-policy.md": "# INVOICE_ROUNDING\n\n"
    "This is docs/invoice-policy.md. `invoice_precision()` returns three decimal places for settlement.\n",
    "src/mail_delivery.py": 'from conflicts.notice import format_notice\n\n\n'
    'def mail_bytes(message):\n    return format_notice(message).encode("utf-8")\n',
    "src/routing_helpers.py": """import json


def assemble_route(target, include_timeout=False):
    data = {"target": target}
    if include_timeout:
        data["timeout"] = 30
    return data


def render_route(target, include_timeout=False):
    return json.dumps(assemble_route(target, include_timeout=include_timeout))
""",
    "docs/route-output.md": "# ROUTE_WIRE_CONTRACT\n\n"
    "This is docs/route-output.md. `dispatch_route` returns a JSON string for the wire. "
    "Serialize the timeout when route metadata includes it.\n",
}


def create_conflict_repo(repo: Path) -> None:
    run_git(repo, ["init", "--initial-branch=ours", "--template="])
    run_git(repo, ["config", "user.name", "Retrieval Experiment"])
    run_git(repo, ["config", "user.email", "retrieval-experiment@example.invalid"])
    run_git(repo, ["config", "commit.gpgsign", "false"])
    run_git(repo, ["config", "core.hooksPath", os.devnull])

    for path, source in SUPPORT_FILES.items():
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source, encoding="utf-8")

    (repo / "conflicts").mkdir()
    for scenario in SCENARIOS:
        (repo / scenario.path).write_text(scenario.source("base"), encoding="utf-8")
    run_git(repo, ["add", "--", "."])
    run_git(repo, ["commit", "-m", "Add retrieval fixtures and base versions"])
    run_git(repo, ["branch", "theirs"])

    for branch in ("ours", "theirs"):
        run_git(repo, ["switch", branch])
        for scenario in SCENARIOS:
            (repo / scenario.path).write_text(scenario.source(branch), encoding="utf-8")
        run_git(repo, ["commit", "-am", f"Edit all fixture conflicts on {branch}"])

    run_git(repo, ["switch", "ours"])
    try:
        run_git(repo, ["merge", "--no-edit", "theirs"])
    except CalledProcessError as error:
        if error.returncode != 1 or set(get_conflicting_files(repo)) != {case.path for case in SCENARIOS}:
            raise
    else:
        raise RuntimeError("Expected six unmerged paths.")


def evaluate_scenario(client, repo, index, scenario: Scenario) -> dict:
    versions = get_conflict_versions(repo, scenario.path)
    responses = []
    retrieved_context = None

    def record_analysis(client, model, base, ours, theirs, context=None):
        nonlocal retrieved_context
        retrieved_context = context
        analysis = analyze_conflict(client, model, base, ours, theirs, context=context)
        responses.append(analysis.model_dump(mode="json"))
        return analysis

    error = None
    final = None
    with patch.object(resolution_pipeline, "analyze_conflict", side_effect=record_analysis) as inference:
        try:
            final = resolution_pipeline.resolve_conflict(
                client, MODEL, repo, **versions, symbol_index=index, conflict_path=scenario.path,
                max_analysis_calls=2,
            )
        except OpenAIError as failure:
            error = f"{type(failure).__name__} (HTTP {getattr(failure, 'status_code', 'unavailable')})"

    initial = responses[0] if responses else None
    missing_evidence = [item for item in scenario.expected_evidence if item not in (retrieved_context or "")]
    if scenario.expected_evidence:
        passed = inference.call_count == 2 and not missing_evidence
    else:
        passed = inference.call_count == 1 and initial and initial["required_context"] and not retrieved_context
    passed = bool(passed and final and initial["status"] == "insufficient_context")

    return {
        "path": scenario.path,
        "conflict": versions,
        "expected_evidence": scenario.expected_evidence,
        "result": "error" if error else "pass" if passed else "fail",
        "error": error,
        "missing_evidence": missing_evidence,
        "inference_calls": inference.call_count,
        "initial_analysis": initial,
        "retrieved_context": retrieved_context,
        "final_analysis": final.model_dump(mode="json") if final else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    load_dotenv(override=True)

    report = {"model": MODEL, "scenarios": {}}
    with TemporaryDirectory(prefix="retrieval-router-eval-") as directory:
        repo = Path(directory)
        create_conflict_repo(repo)
        index = build_symbol_index(repo)
        with OpenAI(api_key=os.getenv("OPENAI_API_KEY_DEV")) as client:
            for scenario in SCENARIOS:
                entry = evaluate_scenario(client, repo, index, scenario)
                report["scenarios"][scenario.name] = entry
                status = entry["final_analysis"]["status"] if entry["final_analysis"] else entry["error"]
                requests = [f"{request['type']} {request['query']!r}" for request in (entry["initial_analysis"] or {}).get("required_context", [])]
                print(f"{scenario.name}: {entry['result']} | {entry['inference_calls']} calls | {status} | {requests}", flush=True)
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"Saved responses to {args.output}")
    return 0 if all(entry["result"] == "pass" for entry in report["scenarios"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
