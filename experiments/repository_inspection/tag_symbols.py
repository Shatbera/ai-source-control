"""Tree-sitter definition candidates for languages enabled in the symbol index."""

from dataclasses import dataclass
from pathlib import Path

import tree_sitter_language_pack as pack
from tree_sitter import Parser, Query, QueryCursor


TAG_LANGUAGES = {
    ".swift": "swift",
    ".ts": "typescript",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
}


@dataclass(frozen=True)
class TagCandidate:
    """A Git-relative source span with inclusive lines and a half-open UTF-8 byte range."""

    path: str
    name: str
    start_line: int
    end_line: int
    source: str
    start_byte: int
    end_byte: int


def _load_tags(language: str) -> tuple[Parser, Query] | None:
    try:
        rules = pack.get_tags_query(language)
        if not rules:
            return None
        grammar = pack.pack_with_config().language_cache_only(language)
        return Parser(grammar), Query(grammar, rules)
    except (pack.Error, OSError, ValueError):
        # A missing grammar or an incompatible query only disables this language.
        return None


class TagExtractor:
    """Reuse each parser and compiled query for one sequential index build."""

    def __init__(self):
        self._tags: dict[str, tuple[Parser, Query] | None] = {}

    def extract(self, path: str, source: bytes) -> list[TagCandidate]:
        language = TAG_LANGUAGES.get(Path(path).suffix.lower())
        if language is None:
            return []
        if language not in self._tags:
            self._tags[language] = _load_tags(language)
        tags = self._tags[language]
        if tags is None:
            return []

        parser, query = tags
        root = parser.parse(source).root_node
        if root.has_error:
            return []

        definitions = {}
        for _, captures in QueryCursor(query).matches(root):
            names = captures.get("name", [])
            if len(names) != 1:
                continue
            name = names[0].text.decode("utf-8")
            for tag, nodes in captures.items():
                if not tag.startswith("definition."):
                    continue
                for node in nodes:
                    # A method can also match the free-function rule in Swift and Rust.
                    definitions[node.start_byte, node.end_byte, name] = node

        return [
            TagCandidate(
                path=path,
                name=name,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + int(node.end_point.column > 0),
                source=source[start:end].decode("utf-8"),
                start_byte=start,
                end_byte=end,
            )
            for (start, end, name), node in sorted(definitions.items())
        ]
