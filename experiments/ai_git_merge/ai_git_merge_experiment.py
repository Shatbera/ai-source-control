import os
from dotenv import load_dotenv

from experiments.git_integration.git_experiment import get_conflicting_files, get_conflict_versions
from experiments.basic_merge.merge_experiment import analyze_conflict

from openai import OpenAI

load_dotenv(override=True)
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY_DEV"))
model = "gpt-6-luna"

repo_path = "/Users/tornike/Documents/GitHub/merge-playground"

conflicting_files = get_conflicting_files(repo_path)
for file_path in conflicting_files:
    conflicts = get_conflict_versions(repo_path, file_path)
    analysis = analyze_conflict(client, model, **conflicts)

    print(f"\n\nConflicting file: {file_path}")
    print(f"status: {analysis.status}")
    print(f"explanation: {analysis.explanation}")
    print(f"merged code: {analysis.merged_code}")
    print("options:")
    for option in analysis.options:
        print(f"    description: {option.description}")
        print(f"    code: {option.code}")
    print("\n")
