# Repository semantic search test results

The demo used `text-embedding-3-small` and indexed 9 chunks from 4 tracked files in the disposable synthetic repository. The chunk budget was 52 tokens with 12 tokens of overlap for split regions.

## Retrieval results

### Exact function name

The query `clamp_readings` found the expected function in `src/scaling.py` **at rank 1**.

| Rank | File and source range | Symbol | Cosine similarity |
| ---: | --- | --- | ---: |
| 1 | `src/scaling.py:6–8` | `clamp_readings` | 0.3772 |
| 2 | `src/Preferences.cs:10–11` | | 0.2877 |
| 3 | `src/scaling.py:8–13` | `average_readings` | 0.2271 |

### Natural-language description

“Prevent sensor measurements from exceeding either endpoint” found the expected `clamp_readings` function in `src/scaling.py` **at rank 1**.

| Rank | File and source range | Symbol | Cosine similarity |
| ---: | --- | --- | ---: |
| 1 | `src/scaling.py:6–8` | `clamp_readings` | 0.4416 |
| 2 | `src/scaling.py:8–13` | `average_readings` | 0.2434 |
| 3 | `ops/network.toml:1–4` | | 0.2340 |

### No relevant answer

The fixture has no source relevant to “Generate a QR code from a URL.” **None of the three returned excerpts answered the query.** Search returns the nearest chunks without applying a relevance threshold.

| Rank | File and source range | Symbol | Cosine similarity |
| ---: | --- | --- | ---: |
| 1 | `src/Preferences.cs:10–11` | | 0.1786 |
| 2 | `ops/network.toml:1–4` | | 0.1307 |
| 3 | `src/Preferences.cs:1–6` | | 0.0958 |

## Built-in demonstration

The four built-in queries achieved **Hit@1 of 4/4** and **Hit@3 of 4/4**.

| Built-in query | First result | Cosine similarity |
| --- | --- | ---: |
| Prevent sensor measurements from exceeding either endpoint | `src/scaling.py:6–8` · `clamp_readings` | 0.4416 |
| Persist the user's chosen appearance to disk | `src/Preferences.cs:6–7` · `SaveSettings` | 0.3683 |
| Undo a settings change by restoring an earlier copy | `docs/recovery.md:1–4` | 0.5739 |
| Where are exponential backoff and retry limits configured? | `ops/network.toml:1–4` | 0.6272 |

## Repeated update without repository changes

A separate check used the same synthetic repository, a temporary empty cache, and a counting embedder. Both updates returned 9 chunks. All 9 cache files kept their original modification times after the second update.

| Update | Chunks | Embedder calls | Inputs embedded |
| --- | ---: | ---: | ---: |
| First update with an empty cache | 9 | 1 | 9 |
| Second update without repository changes | 9 | 0 | 0 |

## Automated tests

**9 passed.**

| Test | Result |
| --- | --- |
| `test_csharp_keeps_methods_fields_and_class_header` | Pass |
| `test_invalid_and_unsupported_files_use_overlapping_windows` | Pass |
| `test_oversized_declaration_retains_symbol_and_all_text` | Pass |
| `test_python_keeps_decorators_unicode_and_nondeclaration_source` | Pass |
| `test_short_file_and_line_metadata` | Pass |
| `test_cache_reuse_with_duplicate_content_queries_and_model_names` | Pass |
| `test_cosine_ranking_preserves_metadata_and_handles_zero_vectors` | Pass |
| `test_failed_refresh_keeps_previous_searchable_snapshot` | Pass |
| `test_updates_only_embed_new_content_and_drop_deleted_files` | Pass |

```sh
uv run --offline --no-sync python -B -m unittest discover -s tests -p test_repository_semantic_search.py -v
uv run python -m experiments.embeddings.semantic_search_demo
uv run python -m experiments.embeddings.semantic_search_demo 'clamp_readings'
uv run python -m experiments.embeddings.semantic_search_demo 'Prevent sensor measurements from exceeding either endpoint'
uv run python -m experiments.embeddings.semantic_search_demo 'Generate a QR code from a URL'
```
