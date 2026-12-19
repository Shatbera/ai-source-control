import ast
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

import tree_sitter_language_pack as pack

from experiments.git_integration.git_experiment import run_git
from experiments.repository_inspection import prefetch_parsers, symbol_index
from experiments.repository_inspection.tag_symbols import TAG_LANGUAGES
from experiments.repository_inspection.text_search import search_text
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

    def require_parser(self, language):
        try:
            pack.pack_with_config().language_cache_only(language)
        except pack.CacheMissError:
            self.skipTest(f"Prefetch the {language} parser to run this integration test")

    def test_setup_prefetches_and_verifies_each_enabled_grammar_once(self):
        languages = sorted(set(TAG_LANGUAGES.values()))
        with patch.object(pack, "pack_with_config") as create_pack, patch("builtins.print"):
            prefetch_parsers.main()
        parsers = create_pack.return_value
        parsers.prefetch.assert_called_once_with(languages)
        self.assertEqual(parsers.language_cache_only.call_args_list, [call(name) for name in languages])

    def assert_indexed_method(self, language, path, name, prefix, method, suffix):
        self.require_parser(language)
        source = f"// café 🪙\n{prefix}{method}{suffix}\n".encode()
        (self.repo / path).write_bytes(source)
        run_git(self.repo, ["add", "--", path])
        candidates = []
        index = symbol_index.build_symbol_index(self.repo, tag_candidates=candidates)

        # Each fixture also calls the method. Only its declaration belongs in the index.
        self.assertEqual(symbol_index.search_symbol_in_index(index, name), [(path, method)])
        candidate, = [item for item in candidates if item.name == name]
        first_line = 2 + prefix.count("\n")
        self.assertEqual((candidate.path, candidate.start_line, candidate.end_line),
                         (path, first_line, first_line + method.count("\n")))
        self.assertEqual(source[candidate.start_byte:candidate.end_byte], method.encode())

    def test_javascript_exported_class_method(self):
        self.assert_indexed_method(
            "javascript", "wallet.js", "allow",
            "export class Wallet {\n    ",
            "allow(amount) {\n        return amount <= this.balance;\n    }",
            "\n}\nnew Wallet().allow(1);",
        )

    def test_java_public_method(self):
        self.assert_indexed_method(
            "java", "Wallet.java", "allow",
            "class Wallet {\n    private int balance;\n    ",
            "public boolean allow(int amount) {\n        return amount <= balance;\n    }",
            "\n    boolean check() { return allow(1); }\n}",
        )

    def test_go_pointer_receiver_method(self):
        self.assert_indexed_method(
            "go", "wallet.go", "Allow",
            "package billing\ntype Wallet struct { Balance int }\n",
            "func (w *Wallet) Allow(amount int) bool {\n    return amount <= w.Balance\n}",
            "\nfunc check(w *Wallet) bool { return w.Allow(1) }",
        )

    def test_rust_impl_method_has_one_definition(self):
        self.assert_indexed_method(
            "rust", "wallet.rs", "allow",
            "struct Wallet { balance: u32 }\nimpl Wallet {\n    ",
            "pub fn allow(&self, amount: u32) -> bool {\n        amount <= self.balance\n    }",
            "\n}\nfn check(w: &Wallet) -> bool { w.allow(1) }",
        )

    def test_cpp_const_member_function(self):
        self.assert_indexed_method(
            "cpp", "wallet.cpp", "allow",
            "class Wallet {\n    int balance;\npublic:\n    ",
            "bool allow(int amount) const {\n        return amount <= balance;\n    }",
            "\n    bool check() const { return allow(1); }\n};",
        )

    def test_tag_methods_keep_unicode_exact_source_and_git_relative_ranges(self):
        methods = {
            "swift": ("swift", "func crédit(_ x: Int) -> Bool {\r\n        return x >= 0\r\n    }"),
            "ts": ("typescript", "crédit(x: number): boolean {\r\n        return x >= 0;\r\n    }"),
        }
        (self.repo / "src").mkdir()
        for extension, (language, method) in methods.items():
            with self.subTest(language=language):
                self.require_parser(language)
                path = f"src/Wallet.{extension}"
                source = f"// café 🪙\r\nclass Wallet {{\r\n    {method}\r\n}}\r\n".encode()
                (self.repo / path).write_bytes(source)
                run_git(self.repo, ["add", "--", path])
                candidates = []
                index = symbol_index.build_symbol_index(self.repo, tag_candidates=candidates)

                hits = symbol_index.search_symbol_in_index(index, "crédit")
                self.assertEqual([hit for hit in hits if hit[0] == path], [(path, method)])
                match, = [item for item in candidates if item.path == path and item.name == "crédit"]
                self.assertEqual((match.start_line, match.end_line), (3, 5))
                self.assertEqual(source[match.start_byte:match.end_byte], method.encode())
                self.assertEqual(match.source, method)
                self.assertEqual(symbol_index.search_symbol_in_index(index, "Other.crédit"), [])

    def test_swift_overloads_and_identical_methods_survive_duplicate_tag_captures(self):
        self.require_parser("swift")
        method = "func check(_ x: Int) -> Bool { return x > 0 }"
        overload = "func check(_ x: Double) -> Bool { return x > 0 }"
        source = f"struct A {{ {method} }}; struct B {{ {method}\n    {overload}\n}}\n"
        (self.repo / "Checks.swift").write_text(source, encoding="utf-8")
        run_git(self.repo, ["add", "--", "Checks.swift"])
        candidates = []
        index = symbol_index.build_symbol_index(self.repo, tag_candidates=candidates)

        self.assertEqual(symbol_index.search_symbol_in_index(index, "check"), [
            ("Checks.swift", method), ("Checks.swift", method), ("Checks.swift", overload),
        ])
        checks = [item for item in candidates if item.name == "check"]
        self.assertEqual(len({item.start_byte for item in checks}), 3)

    def test_typescript_indexes_overloads_and_methods_but_skips_references(self):
        self.require_parser("typescript")
        source = (
            "class First {\n"
            "  check(x: number): boolean;\n"
            "  check(x: string): boolean;\n"
            "  check(x: number | string): boolean { return !!x; }\n"
            "}\n"
            "class Second { check(): boolean { return true; } }\n"
            "new First().check(42);\n"
        )
        (self.repo / "checks.ts").write_text(source, encoding="utf-8")
        run_git(self.repo, ["add", "--", "checks.ts"])
        index = symbol_index.build_symbol_index(self.repo)
        self.assertEqual(symbol_index.search_symbol_in_index(index, "check"), [
            ("checks.ts", "check(x: number): boolean"),
            ("checks.ts", "check(x: string): boolean"),
            ("checks.ts", "check(x: number | string): boolean { return !!x; }"),
            ("checks.ts", "check(): boolean { return true; }"),
        ])

    def test_malformed_pack_sources_and_unsupported_files_remain_text_searchable(self):
        sources = {
            "broken.swift": "func visible() {}\nfunc broken(\n",
            "broken.ts": "function visible() {}\nclass Broken { method(\n",
            "unsupported.qzxxyz": "function visible() {}\n",
        }
        for path, source in sources.items():
            (self.repo / path).write_text(source, encoding="utf-8")
        run_git(self.repo, ["add", "--", *sources])
        self.assertEqual(symbol_index.build_symbol_index(self.repo), {})
        matches = search_text(str(self.repo), "visible", context_lines=0)
        for path in sources:
            self.assertIn(f"{path}:1:", matches)

    def test_empty_parser_cache_keeps_existing_extractors_and_text_search_available(self):
        sources = {
            "A.swift": "func missingSwift() {}",
            "a.ts": "function missingTs() {}",
            "a.py": "def existing(): pass",
            "A.cs": "class Existing {}",
        }
        for path, source in sources.items():
            (self.repo / path).write_text(source, encoding="utf-8")
        run_git(self.repo, ["add", "--", *sources])
        offline = pack.pack_with_config(pack.PackConfig(cache_dir=str(self.directory / "empty")))
        with (
            patch.object(pack, "pack_with_config", return_value=offline),
            patch.object(pack, "get_language", side_effect=AssertionError("Unexpected parser acquisition")),
        ):
            index = symbol_index.build_symbol_index(self.repo)
        self.assertEqual(set(index), {"existing", "Existing"})
        self.assertIn("A.swift:1:func missingSwift()", search_text(str(self.repo), "missingSwift"))
        self.assertEqual(offline.downloaded_languages(), [])

    def test_missing_tags_query_skips_only_the_unsupported_language(self):
        (self.repo / "a.ts").write_text("function example() {}", encoding="utf-8")
        (self.repo / "a.py").write_text("def existing(): pass", encoding="utf-8")
        run_git(self.repo, ["add", "--", "a.ts", "a.py"])
        with patch.object(pack, "get_tags_query", return_value=None), patch.object(pack, "pack_with_config") as load:
            index = symbol_index.build_symbol_index(self.repo)
        load.assert_not_called()
        self.assertEqual(index, {"existing": [("a.py", "def existing(): pass")]})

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
