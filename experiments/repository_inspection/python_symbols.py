import ast


def extract_python_symbols(source: str) -> list[tuple[str, str]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    symbols = []
    lines = source.splitlines(keepends=True)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            segment = "".join(lines[start - 1:node.end_lineno]).rstrip("\r\n")
            symbols.append((node.name, segment))
    return symbols
