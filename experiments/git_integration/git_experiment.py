import subprocess


def run_git(repo_path, args, *, text=True):
    result = subprocess.run(
        ["git", *args],
        cwd=repo_path,
        capture_output=True,
        text=text,
        check=True
    )
    return result.stdout

def get_conflicting_files(repo_path):
    paths = run_git(repo_path, ["diff", "--name-only", "--diff-filter=U", "-z"])
    return [path for path in paths.split("\0") if path]

def get_conflict_versions(repo_path, file_path):
    return {
        "base": run_git(repo_path, ["show", f":1:{file_path}"]),
        "ours": run_git(repo_path, ["show", f":2:{file_path}"]),
        "theirs": run_git(repo_path, ["show", f":3:{file_path}"])
    }

def print_conflicts(repo_path):
    conflicting_files = get_conflicting_files(repo_path)

    for file_path in conflicting_files:
        print(f"Conflicting file: {file_path}\n")

        versions = get_conflict_versions(repo_path, file_path)

        for name, code in versions.items():
            print(f"{name.upper()}:")
            print(code)


if __name__ == "__main__":
    print_conflicts("/Users/tornike/Documents/GitHub/merge-playground")
