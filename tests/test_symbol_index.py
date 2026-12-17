import ast
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

from experiments.git_integration.git_experiment import run_git
from experiments.repository_inspection import symbol_index
from experiments.repository_inspection.tree_sitter_experiment import extract_csharp_symbols


class CSharpExtractionTests(unittest.TestCase):
    def test_extracts_nested_declarations_with_complete_unicode_source(self):
        count = "public int Count() => 1;"
        nested = f"private class Nested\r\n    {{\r\n        {count}\r\n    }}"
        label = '[Obsolete]\r\n    public string Label() { return "π"; }'
        outer = f"[Serializable]\r\npublic class Café<T>\r\n{{\r\n    {nested}\r\n    {label}\r\n}}"
        source = f"namespace Tools;\r\n// résumé\r\n{outer}\r\n"

        self.assertEqual(extract_csharp_symbols(source), [
            ("Café", outer),
            ("Nested", nested),
            ("Count", count),
            ("Label", label),
        ])

    def test_skips_csharp_source_with_syntax_errors(self):
        source = "class Good { void Run() {} }\nclass Broken { void F( { }"

        self.assertEqual(extract_csharp_symbols(source), [])


class SymbolIndexTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory(prefix="symbol-index-test-"))).resolve()
        self.repo = self.directory / "repo"
        self.repo.mkdir()
        run_git(self.repo, ["init", "--template="])

    def test_reads_and_parses_each_unique_tracked_python_path_once(self):
        first = "@memoize\ndef shared(value):\n    return value\n"
        second = (
            "class Container:\n"
            "    async def shared(self, value):\n"
            "        return value\n\n"
            "def shared(value):\n"
            "    return value + 1\n"
        )
        (self.repo / "first.py").write_text(first, encoding="utf-8")
        (self.repo / "second.py").write_text(second, encoding="utf-8")
        (self.repo / "untracked.py").write_text("def untracked(): pass\n", encoding="utf-8")
        (self.repo / "notes.txt").write_text("def ignored(): pass\n", encoding="utf-8")
        reads = Counter()
        read_text = Path.read_text

        def record_read(path, **kwargs):
            reads[path.name] += 1
            return read_text(path, **kwargs)

        listed_paths = "first.py\0first.py\0notes.txt\0second.py\0first.py\0"
        with (
            patch.object(symbol_index, "run_git", return_value=listed_paths) as git,
            patch.object(Path, "read_text", autospec=True, side_effect=record_read),
            patch.object(ast, "parse", wraps=ast.parse) as parse,
        ):
            index = symbol_index.build_symbol_index(self.repo)

        git.assert_called_once_with(self.repo, ["ls-files", "-z"])
        self.assertEqual(reads, {"first.py": 1, "second.py": 1})
        self.assertEqual(parse.call_args_list, [call(first), call(second)])
        self.assertCountEqual(symbol_index.search_symbol_in_index(index, "shared"), [
            ("first.py", first.rstrip()),
            ("second.py", "    async def shared(self, value):\n        return value"),
            ("second.py", "def shared(value):\n    return value + 1"),
        ])
        self.assertEqual(set(index), {"shared", "Container"})
        self.assertEqual(symbol_index.search_symbol_in_index(index, "missing"), [])

    def test_indexes_python_and_csharp_duplicates_and_overloads(self):
        python_method = "    def Run(self):\n        return 0"
        python_class = f"class Tool:\n{python_method}"
        csharp_methods = ["public int Run() => 0;", "public int Run(int value) { return value; }"]
        csharp_class = "public class Tool {\n    " + "\n    ".join(csharp_methods) + "\n}"
        (self.repo / "tool.py").write_text(python_class + "\n", encoding="utf-8")
        (self.repo / "Tool.cs").write_text(csharp_class + "\n", encoding="utf-8")
        (self.repo / "Untracked.cs").write_text("class Untracked {}\n", encoding="utf-8")
        run_git(self.repo, ["add", "--", "tool.py", "Tool.cs"])

        index = symbol_index.build_symbol_index(self.repo)

        self.assertCountEqual(symbol_index.search_symbol_in_index(index, "Tool"), [
            ("tool.py", python_class),
            ("Tool.cs", csharp_class),
        ])
        self.assertCountEqual(symbol_index.search_symbol_in_index(index, "Run"), [
            ("tool.py", python_method),
            *(("Tool.cs", method) for method in csharp_methods),
        ])
        self.assertEqual(symbol_index.search_symbol_in_index(index, "Untracked"), [])

    def test_looks_up_qualified_python_modules_and_csharp_types(self):
        (self.repo / "tools").mkdir()
        (self.repo / "tools/__init__.py").write_text("def Run(): pass\n", encoding="utf-8")
        (self.repo / "other.py").write_text("def Run(): pass\n", encoding="utf-8")
        (self.repo / "Helpers.cs").write_text(
            "namespace Example; class Tool { public void Run() {} } class Other { public void Run() {} }\n",
            encoding="utf-8",
        )
        run_git(self.repo, ["add", "--", "tools/__init__.py", "other.py", "Helpers.cs"])

        index = symbol_index.build_symbol_index(self.repo)

        self.assertEqual(symbol_index.search_symbol_in_index(index, "tools.Run"), [
            ("tools/__init__.py", "def Run(): pass"),
        ])
        for query in ("Tool.Run", "Example.Tool.Run"):
            self.assertEqual(symbol_index.search_symbol_in_index(index, query), [
                ("Helpers.cs", "public void Run() {}"),
            ])

    def test_skips_invalid_unreadable_and_missing_sources(self):
        sources = {
            "valid.py": b"def valid(): pass\n",
            "invalid.py": b"def broken(\n",
            "invalid.cs": b"class Broken { void F( { }",
            "unreadable.py": b"def unreadable(): pass\n",
            "undecodable.py": b"\xff",
            "missing.py": b"def missing(): pass\n",
        }
        for name, content in sources.items():
            (self.repo / name).write_bytes(content)
        run_git(self.repo, ["add", "--", *sources])
        (self.repo / "missing.py").unlink()
        read_text = Path.read_text

        def read_source(path, **kwargs):
            if path.name == "unreadable.py":
                raise PermissionError("Test permission failure")
            return read_text(path, **kwargs)

        with patch.object(Path, "read_text", autospec=True, side_effect=read_source):
            index = symbol_index.build_symbol_index(self.repo)

        self.assertEqual(index, {"valid": [("valid.py", "def valid(): pass")]})

    def test_skips_file_and_parent_directory_symlinks(self):
        outside = self.directory / "outside"
        outside.mkdir()
        (outside / "module.py").write_text("def external(): pass\n", encoding="utf-8")
        (self.repo / "alias.py").symlink_to(outside / "module.py")
        (self.repo / "nested").mkdir()
        (self.repo / "nested/module.py").write_text("def tracked(): pass\n", encoding="utf-8")
        (self.repo / "valid.py").write_text("def valid(): pass\n", encoding="utf-8")
        run_git(self.repo, ["add", "--", "alias.py", "nested/module.py", "valid.py"])
        (self.repo / "nested").rename(self.directory / "original-directory")
        (self.repo / "nested").symlink_to(outside, target_is_directory=True)

        index = symbol_index.build_symbol_index(self.repo)

        self.assertEqual(index, {"valid": [("valid.py", "def valid(): pass")]})
