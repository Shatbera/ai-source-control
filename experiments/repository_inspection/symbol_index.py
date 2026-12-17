from functools import partial
from pathlib import Path

from experiments.git_integration.git_experiment import run_git
from experiments.repository_inspection.python_symbols import extract_python_symbols
from experiments.repository_inspection.tree_sitter_experiment import extract_csharp_symbols


EXTRACTORS = {
    ".py": extract_python_symbols,
    ".cs": partial(extract_csharp_symbols, include_qualified=True),
}

SymbolIndex = dict[str, list[tuple[str, str]]]


def build_symbol_index(repo_path: str | Path) -> SymbolIndex:
    result: SymbolIndex = {}
    project_dir = Path(repo_path).resolve()

    output = run_git(project_dir, ["ls-files", "-z"])
    for file in dict.fromkeys(output.split("\0")):
        file_path = project_dir / file
        extract_symbols = EXTRACTORS.get(file_path.suffix)
        if extract_symbols is None:
            continue

        try:
            if file_path.resolve(strict=True) != file_path or not file_path.is_file():
                continue
        except (OSError, RuntimeError):
            continue

        try:
            source = file_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

        for name, definition in extract_symbols(source):
            result.setdefault(name, []).append((file, definition))

    return result


def search_symbol_in_index(symbol_index: SymbolIndex, symbol: str) -> list[tuple[str, str]]:
    qualifier, separator, name = symbol.rpartition(".")
    matches = symbol_index.get(symbol, [])
    if not separator:
        return matches

    module_name = tuple(qualifier.split("."))
    python_matches = []
    for path, definition in symbol_index.get(name, []):
        file_path = Path(path)
        if file_path.suffix != ".py":
            continue
        module_path = file_path.with_suffix("").parts
        if module_path[-1] == "__init__":
            module_path = module_path[:-1]
        if module_path[-len(module_name):] == module_name:
            python_matches.append((path, definition))
    return matches + python_matches
