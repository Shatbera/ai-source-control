"""Run a live semantic-context merge on a disposable member-portal repository."""

import argparse
import logging
import os
import sys
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError

from experiments.context_engineering.context_experiment import MODEL
from experiments.git_integration.git_experiment import get_conflict_versions, get_conflicting_files, run_git
from experiments.repository_inspection.symbol_index import build_symbol_index, search_symbol_in_index
from experiments.repository_inspection.text_search import search_text
from experiments.resolution_pipeline import resolve_conflict


CONFLICT_PATH = "portal/activity_cards.py"
SOURCE = '''def show_activity_card(
    is_recent: bool, customer_dismissed: bool, has_pending_action: bool,
) -> bool:
    """Decide whether an account activity card appears in the feed."""
    # Eligibility follows a product rule maintained outside this module.
    return {predicate}
'''
PREDICATES = {
    "base": "is_recent",
    "ours": "is_recent and not customer_dismissed",
    "theirs": "is_recent or has_pending_action",
}
EXPECTED_PREDICATE = "has_pending_action or (is_recent and not customer_dismissed)"
FIXTURES = {
    "handbook/support/desk-notes.md": """# Handbook for the member portal

## Bulletin shelf

Keep a notice on the shelf whenever the member still owes a response. That obligation overrides an earlier mute and the ordinary rolling history window.

Once no response is owed, show the bulletin only while it is inside the rolling history window and the member has not muted it.
""",
    "docs/platform/event-schema.md": """# Activity feed telemetry

The activity feed impression event carries `is_recent`, `customer_dismissed`, and `has_pending_action` so support can explain an impression after it occurs. These fields describe the account state at the time of the event.

Support calls the same panel the bulletin shelf. In support terminology, dismissing a card is muting a bulletin, a pending action means the member still owes a response, and recency means the bulletin falls within the rolling history window.
""",
    "handbook/support/mail-settings.md": """# Weekly recap email

Recaps summarize the member's notices for the previous seven days. Muted conversations are skipped in a recap, and members can opt out of the email in their communication preferences.
""",
    "settings/portal.toml": """[member_portal]
cards_per_page = 20
history_window_days = 30

[weekly_recap]
send_hour_utc = 9
""",
}


def create_conflict_repo(repo: Path) -> None:
    run_git(repo, ["init", "--initial-branch=ours", "--template="])
    run_git(repo, ["config", "user.name", "Semantic Merge Experiment"])
    run_git(repo, ["config", "user.email", "semantic-merge@example.invalid"])
    run_git(repo, ["config", "commit.gpgsign", "false"])
    run_git(repo, ["config", "core.hooksPath", os.devnull])

    for path, content in FIXTURES.items():
        file = repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    conflict_file = repo / CONFLICT_PATH
    conflict_file.parent.mkdir()
    conflict_file.write_text(SOURCE.format(predicate=PREDICATES["base"]), encoding="utf-8")
    run_git(repo, ["add", "--all"])
    run_git(repo, ["commit", "-m", "Add account portal and its operating handbook"])
    run_git(repo, ["branch", "theirs"])

    for branch, message in (
        ("ours", "Hide dismissed cards from the activity feed"),
        ("theirs", "Keep cards with a pending action beyond the recency cutoff"),
    ):
        run_git(repo, ["switch", branch])
        conflict_file.write_text(SOURCE.format(predicate=PREDICATES[branch]), encoding="utf-8")
        run_git(repo, ["commit", "-am", message])

    run_git(repo, ["switch", "ours"])
    try:
        run_git(repo, ["merge", "--no-edit", "theirs"])
    except CalledProcessError as error:
        if error.returncode != 1 or get_conflicting_files(repo) != [CONFLICT_PATH]:
            raise
    else:
        raise RuntimeError(f"Expected a merge conflict in {CONFLICT_PATH}.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parents[2]
    load_dotenv(project_root / ".env", override=True)
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(project_root / ".venv" / ".cache" / "tiktoken"))
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="%(message)s")
    logging.getLogger("experiments.resolution_pipeline").setLevel(logging.DEBUG)

    with TemporaryDirectory(prefix="semantic-merge-") as directory:
        repo = Path(directory)
        create_conflict_repo(repo)
        versions = get_conflict_versions(repo, CONFLICT_PATH)
        print(f"Model: {args.model}\nConflicting file: {CONFLICT_PATH}\n", flush=True)
        for version, source in versions.items():
            print(f"{version.upper()}\n{source}")
        print(f"Expected return expression\n{EXPECTED_PREDICATE}\n")

        lexical_index = build_symbol_index(repo)
        definition = search_symbol_in_index(lexical_index, "show_activity_card")
        print(f"Definition lookup outside the conflicted file: {[path for path, _ in definition if path != CONFLICT_PATH]}")
        for query in ("activity feed", "customer_dismissed", "has_pending_action", "pending action overrides dismissal"):
            matches = search_text(str(repo), query, context_lines=0, exclude_path=CONFLICT_PATH)
            print(f"Literal search for {query!r}\n{matches.rstrip() or '(no matches)'}")
        print(flush=True)

        api_key = os.getenv("OPENAI_API_KEY_DEV")
        if not api_key:
            raise SystemExit("Set OPENAI_API_KEY_DEV to run the live experiment.")
        try:
            with OpenAI(api_key=api_key) as client:
                result = resolve_conflict(
                    client, args.model, repo, **versions, symbol_index=lexical_index, conflict_path=CONFLICT_PATH,
                    max_analysis_calls=2,
                )
        except OpenAIError as error:
            status = getattr(error, "status_code", "unavailable")
            raise SystemExit(f"Live model request failed ({type(error).__name__}, HTTP {status}).") from None
        print(f"\nFinal analysis\n{result.model_dump_json(indent=2)}", flush=True)


if __name__ == "__main__":
    main()
