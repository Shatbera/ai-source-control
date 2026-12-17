import ast
from pathlib import Path

from experiments.basic_merge.models import ContextRequest


def _find_definitions(source: str, symbol: str):
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == symbol:
            start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            yield "".join(lines[start - 1:node.end_lineno]).rstrip("\r\n")


def find_symbol(source: str, symbol: str) -> str | None:
    return next(_find_definitions(source, symbol), None)


def find_symbol_in_repo(repo_path: str | Path, symbol: str) -> list[tuple[str, str]]:
    parts = symbol.split(".")
    if not all(part.isidentifier() for part in parts):
        return []
    module_name, name = tuple(parts[:-1]), parts[-1]

    segments = []
    project_dir = Path(repo_path)
    for py_file in sorted(project_dir.rglob("*.py")):
        relative_path = py_file.relative_to(project_dir)
        module_path = relative_path.with_suffix("").parts
        if module_path[-1] == "__init__":
            module_path = module_path[:-1]
        if module_name and module_path[-len(module_name):] != module_name:
            continue

        try:
            source = py_file.read_text(encoding="utf-8")
            file_path = relative_path.as_posix()
            segments.extend((file_path, definition) for definition in _find_definitions(source, name))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
    return segments


def retrieve_context(repo_path: str | Path, requests: list[ContextRequest]) -> str:
    sections = []

    for symbol in dict.fromkeys(request.query for request in requests if request.type == "definition"):
        segments = find_symbol_in_repo(repo_path, symbol)

        for file_path, source in segments:
            sections.append(
                f"File: {file_path}\n"
                f"Symbol: {symbol}\n\n"
                f"{source}"
            )

    return "\n\n".join(sections)
