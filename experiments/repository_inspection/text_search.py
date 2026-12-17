import subprocess


def search_text(repo_path: str, query: str, context_lines: int = 3, *, exclude_path: str | None = None) -> str:
    command = ["git", "grep", "-n", "-F", "-C", str(context_lines), "-e", query]
    if exclude_path is not None:
        command.extend(["--", f":(exclude,literal){exclude_path}"])
    result = subprocess.run(
        command,
        cwd=repo_path,
        capture_output=True,
        text=True,
    )
    if result.returncode == 1 and not result.stderr:
        return ""

    result.check_returncode()
    if result.stderr:
        raise RuntimeError(result.stderr.rstrip())
    return result.stdout
