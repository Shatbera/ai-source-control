import ast
import re
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from tiktoken import Encoding
from tree_sitter import Parser, Query, QueryCursor

from experiments.repository_inspection.tree_sitter_experiment import CSHARP_LANGUAGE


LANGUAGES = {
    ".py": "Python",
    ".cs": "C#",
    ".md": "Markdown",
    ".toml": "TOML",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
}
CSHARP_DECLARATIONS = Query(
    CSHARP_LANGUAGE,
    "(class_declaration) @definition (method_declaration) @definition",
)


@dataclass(frozen=True)
class Chunk:
    """A verbatim excerpt with a Git-relative path and inclusive, one-based lines."""

    path: str
    start_line: int
    end_line: int
    content: str
    language: str
    symbol: str | None = None


def _python_declarations(source: str, line_starts: list[int]) -> Iterator[tuple[int, int, str]]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, RecursionError):
        return

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first_line = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            start = line_starts[first_line - 1]
            last_line = line_starts[node.end_lineno - 1]
            end_line = source[last_line:line_starts[node.end_lineno]]
            # Python's AST columns are UTF-8 byte offsets.
            end = last_line + len(end_line.encode()[:node.end_col_offset].decode())
            yield start, end, node.name


def _csharp_declarations(source: str) -> Iterator[tuple[int, int, str]]:
    source_bytes = source.encode()
    root = Parser(CSHARP_LANGUAGE).parse(source_bytes).root_node
    if root.has_error:
        return

    nodes = QueryCursor(CSHARP_DECLARATIONS).captures(root).get("definition", [])
    byte_lines = source_bytes.split(b"\n")
    line_starts = [0, *(match.end() for match in re.finditer("\n", source))]
    for node in nodes:
        name = node.child_by_field_name("name")
        if name is not None:
            start_row, start_column = node.start_point
            end_row, end_column = node.end_point
            start = line_starts[start_row] + len(byte_lines[start_row][:start_column].decode())
            end = line_starts[end_row] + len(byte_lines[end_row][:end_column].decode())
            yield start, end, name.text.decode()


def _source_regions(
    source: str, declarations: Iterable[tuple[int, int, str]], encoding: Encoding, chunk_tokens: int,
) -> list[tuple[int, int, str | None]]:
    """Keep declarations and the source between them in source order."""
    declarations = sorted(declarations, key=lambda span: (span[0], -span[1]))
    regions = []
    cursor = 0
    for index, (start, end, symbol) in enumerate(declarations):
        if start < cursor:
            continue

        next_index = index + 1
        if next_index < len(declarations) and declarations[next_index][1] <= end:
            if len(encoding.encode_ordinary(source[start:end])) > chunk_tokens:
                continue  # Keep the nested declarations individually when the parent is too large.

        if source[cursor:start].strip():
            regions.append((cursor, start, None))
        else:
            start = cursor
        regions.append((start, end, symbol))
        cursor = end

    if cursor < len(source):
        if regions and not source[cursor:].strip():
            start, _, symbol = regions[-1]
            regions[-1] = (start, len(source), symbol)
        else:
            regions.append((cursor, len(source), None))
    return regions


def _token_windows(
    content: str, tokens: list[int], encoding: Encoding, width: int, overlap: int,
) -> Iterator[tuple[int, int]]:
    if len(tokens) <= width:
        yield 0, len(content)
        return

    _, offsets = encoding.decode_with_offsets(tokens)
    offsets.append(len(content))
    for first in range(0, len(tokens), width - overlap):
        last = min(first + width, len(tokens))
        if offsets[first] < offsets[last]:
            yield offsets[first], offsets[last]
        if last == len(tokens):
            break


def chunk_source(
    path: str, source: str, encoding: Encoding, *, chunk_tokens: int, overlap: int
) -> tuple[Chunk, ...]:
    if not 0 <= overlap < chunk_tokens:
        raise ValueError("Expected 0 <= overlap < chunk_tokens")
    if not source.strip():
        return ()

    language = LANGUAGES.get(PurePosixPath(path).suffix.lower(), "Text")
    line_starts = [0, *(match.end() for match in re.finditer(r"\r\n?|\n", source))]
    tokens = encoding.encode_ordinary(source)
    if len(tokens) <= chunk_tokens:
        return (Chunk(path, 1, bisect_right(line_starts, len(source) - 1), source, language),)

    if language == "Python":
        declarations = _python_declarations(source, [*line_starts, len(source)])
    elif language == "C#":
        declarations = _csharp_declarations(source)
    else:
        declarations = ()

    chunks = []
    for start, end, symbol in _source_regions(source, declarations, encoding, chunk_tokens):
        content = source[start:end]
        region_tokens = tokens if start == 0 and end == len(source) else encoding.encode_ordinary(content)
        for first, last in _token_windows(content, region_tokens, encoding, chunk_tokens, overlap):
            excerpt = content[first:last]
            if excerpt.strip():
                chunks.append(Chunk(
                    path, bisect_right(line_starts, start + first),
                    bisect_right(line_starts, start + last - 1), excerpt, language, symbol,
                ))
    return tuple(chunks)
