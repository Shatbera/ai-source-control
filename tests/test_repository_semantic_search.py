import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from tiktoken import Encoding

from experiments.embeddings.chunking import chunk_source
from experiments.embeddings.semantic_search import RepositorySearch
from experiments.git_integration.git_experiment import run_git


# A local vocabulary keeps the real tokenizer's offset logic testable offline.
TEST_ENCODING = Encoding(
    name="test-bytes",
    pat_str=r"(?s).",
    mergeable_ranks={bytes([value]): value for value in range(256)},
    special_tokens={},
)


class ChunkingTests(unittest.TestCase):
    def chunk(self, path, source, width, overlap=0):
        return chunk_source(path, source, TEST_ENCODING, chunk_tokens=width, overlap=overlap)

    def test_short_file_and_line_metadata(self):
        source = "[http]\r\nretries = 4\r\n"
        chunk, = self.chunk("ops/network.toml", source, 64)
        self.assertEqual(chunk.content, source)
        self.assertEqual((chunk.path, chunk.language, chunk.start_line, chunk.end_line),
                         ("ops/network.toml", "TOML", 1, 2))
        self.assertIsNone(chunk.symbol)

    def test_python_keeps_decorators_unicode_and_nondeclaration_source(self):
        source = (
            "import math\nSCALE = 2\n\n"
            "@trace\ndef first(x):\n    return f'é{x}'\n\n"
            "# Apply SCALE everywhere.\n\n"
            "async def second(value):\n    return math.ceil(value)\n\n"
            "READY = True\n"
        )
        chunks = self.chunk("src/math_helpers.py", source, 58)
        self.assertEqual("".join(chunk.content for chunk in chunks), source)
        definitions = [chunk for chunk in chunks if chunk.symbol]
        self.assertEqual([chunk.symbol for chunk in definitions], ["first", "second"])
        self.assertIn("@trace", definitions[0].content)
        self.assertIn("f'é{x}'", definitions[0].content)
        self.assertEqual((definitions[0].start_line, definitions[0].end_line), (4, 6))

    def test_csharp_keeps_methods_fields_and_class_header(self):
        source = (
            "using System;\nclass Meter {\n"
            "    private readonly string unit = \"µV\";\n"
            "    public int Clamp(int n) => Math.Min(n, 5);\n"
            "    public string Unit() => unit;\n"
            "}\n"
        )
        chunks = self.chunk("src/Meter.cs", source, 55)
        self.assertEqual("".join(chunk.content for chunk in chunks), source)
        self.assertIn("class Meter", chunks[0].content)
        self.assertTrue(all(chunk.language == "C#" for chunk in chunks))
        definitions = {chunk.symbol: chunk for chunk in chunks if chunk.symbol}
        self.assertEqual(set(definitions), {"Clamp", "Unit"})
        self.assertEqual(definitions["Clamp"].end_line, 4)
        self.assertIn("Math.Min", definitions["Clamp"].content)

    def test_invalid_and_unsupported_files_use_overlapping_windows(self):
        invalid = {"bad.py": "def broken(\n", "bad.cs": "class Broken {\n", "README": "Development\n"}
        for path, header in invalid.items():
            with self.subTest(path=path):
                source = header + "abcdefghijklmnopqrstuvwxyz"
                chunks = self.chunk(path, source, 14, overlap=4)
                self.assertTrue(all(chunk.symbol is None for chunk in chunks))
                self.assertEqual(chunks[0].content, source[:14])
                self.assertEqual(chunks[1].content, source[10:24])
                self.assertEqual(chunks[-1].end_line, 2)
                self.assertEqual(chunks[-1].content[-4:], "wxyz")

    def test_oversized_declaration_retains_symbol_and_all_text(self):
        source = 'def fetch():\n    return "' + 'word ' * 24 + '"\n'
        chunks = self.chunk("large.py", source, 45)
        self.assertGreater(len(chunks), 1)
        self.assertEqual({chunk.symbol for chunk in chunks}, {"fetch"})
        self.assertEqual("".join(chunk.content for chunk in chunks), source)


class RepositorySearchTests(unittest.TestCase):
    def setUp(self):
        temporary_directory = TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        root = Path(temporary_directory.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.cache = root / "cache"
        run_git(self.repo, ["init", "--quiet", "--template="])
        self.calls = []
        self.embeddings = {}

    def embed(self, model, inputs):
        self.calls.append((model, inputs))
        return np.asarray([self.embeddings.get(text, [1, 0]) for text in inputs])

    def index(self, **kwargs):
        return RepositorySearch(
            self.repo, cache_dir=self.cache, encoding=TEST_ENCODING, embedder=self.embed, **kwargs,
        )

    def write(self, name, source):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def stage(self, *names):
        run_git(self.repo, ["add", "--", *names])

    def test_cache_reuse_with_duplicate_content_queries_and_model_names(self):
        source = "# retry policy\n"
        self.write("a.md", source)
        self.write("b.md", source)
        self.stage("a.md", "b.md")
        index = self.index(model="model-one")
        self.assertEqual(index.update(), 2)
        self.assertEqual(index.update(), 2)
        self.assertEqual([hit.chunk.path for hit in index.search("backoff")], ["a.md", "b.md"])
        self.assertEqual(self.calls, [("model-one", [source]), ("model-one", ["backoff"])])

        self.calls.clear()
        reopened = self.index(model="model-one")
        reopened.update()
        reopened.search("backoff")
        self.assertEqual(self.calls, [])

        self.index(model="model-two").update()
        self.assertEqual(self.calls, [("model-two", [source])])

    def test_updates_only_embed_new_content_and_drop_deleted_files(self):
        unchanged = "def lower(value):\n    return value.lower()\n"
        old = "def upper(value):\n    return value.upper()\n"
        self.write("a.py", unchanged + "\n" + old)
        self.write("b.md", "Archive guide\n")
        self.write("untracked.txt", "Never index this file\n")
        (self.repo / "binary.dat").write_bytes(b"embedded\0byte")
        (self.repo / "link").symlink_to("untracked.txt")
        self.stage("a.py", "b.md", "binary.dat", "link")
        index = self.index(chunk_tokens=55, overlap=5)
        self.assertEqual(index.update(), 3)
        index.search("query")
        self.calls.clear()

        replacement = "def title(value):\n    return value.title()\n"
        self.write("a.py", unchanged + "\n" + replacement)
        (self.repo / "b.md").unlink()
        self.assertEqual(index.update(), 2)
        (model, new_inputs), = self.calls
        self.assertEqual(len(new_inputs), 1)
        self.assertIn(replacement, new_inputs[0])
        self.assertEqual([hit.chunk.symbol for hit in index.search("query")], ["lower", "title"])

        self.calls.clear()
        self.stage("a.py", "b.md")
        self.assertEqual(index.update(), 2)
        run_git(self.repo, ["rm", "--cached", "--", "a.py"])
        self.assertEqual(index.update(), 0)
        self.assertEqual(index.search("query"), [])
        self.assertEqual(self.calls, [])

    def test_cosine_ranking_preserves_metadata_and_handles_zero_vectors(self):
        fixtures = {
            "docs/recover.md": ("Copy the previous archive to restore preferences.\n", [1, 0]),
            "src/inventory.cs": ("class Stock { int Count() => 2; }\n", [50, 50]),
            "src/empty.py": ("# empty implementation\n", [0, 0]),
            "src/new.py": ("def reset(): return 'factory defaults'\n", [-2, 0]),
        }
        query = "Undo customization"
        self.embeddings[query] = [2, 0]
        for path, (source, embedding) in fixtures.items():
            self.write(path, source)
            self.embeddings[source] = embedding
        self.stage(*fixtures)
        index = self.index()
        self.assertEqual(index.update(), 4)
        results = index.search(query, k=4)
        self.assertEqual([result.chunk.path for result in results], list(fixtures))
        np.testing.assert_allclose([result.score for result in results], [1, 2**-0.5, 0, -1])
        first = results[0].chunk
        self.assertEqual((first.language, first.start_line, first.end_line), ("Markdown", 1, 1))
        self.assertEqual(first.content, fixtures[first.path][0])
        self.assertEqual(index.search(query, k=2), results[:2])
        self.assertEqual(index.search(query, k=3, exclude_path=first.path), results[1:])

    def test_failed_refresh_keeps_previous_searchable_snapshot(self):
        self.write("guide.md", "Original guidance\n")
        self.stage("guide.md")
        index = self.index()
        index.update()
        initial_results = index.search("query")

        self.write("guide.md", "New guidance\n")
        self.embeddings["New guidance\n"] = [float("nan"), 0]
        with self.assertRaisesRegex(ValueError, "must be finite"):
            index.update()
        self.assertEqual(index.search("query"), initial_results)

        self.embeddings["New guidance\n"] = [0, 1]
        index.update()
        self.assertEqual(index.search("query")[0].chunk.content, "New guidance\n")


if __name__ == "__main__":
    unittest.main()
