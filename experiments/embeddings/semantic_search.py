"""Incremental semantic search over tracked working-tree text files."""

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from itertools import batched, islice
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import tiktoken
from openai import OpenAI, OpenAIError
from tiktoken import Encoding

from experiments.embeddings.chunking import Chunk, chunk_source
from experiments.git_integration.git_experiment import run_git


DEFAULT_MODEL = "text-embedding-3-small"
Embedder = Callable[[str, list[str]], np.ndarray]


@dataclass(frozen=True)
class SearchResult:
    chunk: Chunk
    score: float


@dataclass(frozen=True)
class _FileSnapshot:
    digest: bytes
    chunks: tuple[Chunk, ...]


def _openai_embeddings(model: str, inputs: list[str]) -> np.ndarray:
    api_key = os.getenv("OPENAI_API_KEY_DEV")
    if not api_key:
        raise RuntimeError("Set OPENAI_API_KEY_DEV to embed uncached text")

    vectors = []
    try:
        with OpenAI(api_key=api_key) as client:
            for batch in batched(inputs, 64):
                response = client.embeddings.create(model=model, input=list(batch), encoding_format="float")
                rows = sorted(response.data, key=lambda row: row.index)
                if [row.index for row in rows] != list(range(len(batch))):
                    raise ValueError("Embedding response contained unexpected indices")
                vectors.extend(row.embedding for row in rows)
    except OpenAIError as error:
        raise RuntimeError(f"OpenAI embedding request failed ({type(error).__name__})") from None
    return np.asarray(vectors, dtype=np.float32)


def _normalize_rows(vectors: np.ndarray) -> np.ndarray:
    magnitudes = np.linalg.norm(vectors, axis=1, keepdims=True)
    return np.divide(vectors, magnitudes, out=np.zeros_like(vectors), where=magnitudes != 0)


def _valid_vector(vector: object) -> bool:
    return (
        isinstance(vector, np.ndarray) and vector.ndim == 1 and vector.size > 0
        and vector.dtype.kind in "fiu" and bool(np.isfinite(vector).all())
    )


class RepositorySearch:
    """Refresh with update(), then search the published working-tree snapshot.

    Cache entries survive file removal and can be shared across instances. An
    injected embedder should return a consistent vector size for each model.
    """

    def __init__(
        self,
        repo_path: Path | str,
        *,
        cache_dir: Path | str,
        model: str = DEFAULT_MODEL,
        chunk_tokens: int = 256,
        overlap: int = 32,
        encoding: Encoding | None = None,
        embedder: Embedder | None = None,
    ):
        if not 0 <= overlap < chunk_tokens:
            raise ValueError("Expected 0 <= overlap < chunk_tokens")

        root = run_git(repo_path, ["rev-parse", "--show-toplevel"]).removesuffix("\n")
        self._root = Path(root).resolve()
        self._cache_dir = Path(cache_dir)
        self._model = model
        self._chunk_tokens = chunk_tokens
        self._overlap = overlap
        self._encoding = encoding if encoding is not None else tiktoken.encoding_for_model(model)
        self._embedder = embedder if embedder is not None else _openai_embeddings
        self._files: dict[str, _FileSnapshot] = {}
        self._chunks: tuple[Chunk, ...] = ()
        self._vectors: dict[str, np.ndarray] = {}
        self._matrix = np.empty((0, 0), dtype=np.float32)

    def _embeddings(self, inputs: list[str]) -> dict[str, np.ndarray]:
        vectors = {}
        missing = {}
        for content in inputs:
            # Match the per-chunk cache key and disk format in 03_chunking.ipynb.
            payload = json.dumps({"model": self._model, "input": content}, ensure_ascii=False)
            path = self._cache_dir / (hashlib.sha256(payload.encode()).hexdigest() + ".npy")
            try:
                with path.open("rb") as cached_file:
                    vector = np.load(cached_file, allow_pickle=False)
            except (FileNotFoundError, ValueError, EOFError):
                missing[content] = path
            else:
                if _valid_vector(vector):
                    vectors[content] = vector.astype(np.float32, copy=False)
                else:
                    missing[content] = path

        if missing:
            batch = np.asarray(self._embedder(self._model, list(missing)), dtype=np.float32)
            if batch.ndim != 2 or len(batch) != len(missing) or batch.shape[1] == 0:
                raise ValueError("Expected one nonempty embedding vector per input")
            if not np.isfinite(batch).all():
                raise ValueError("Embedding vectors must be finite")

            self._cache_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=self._cache_dir) as temp_dir:
                for (content, path), vector in zip(missing.items(), batch, strict=True):
                    temporary_path = Path(temp_dir) / path.name
                    np.save(temporary_path, vector, allow_pickle=False)
                    temporary_path.replace(path)
                    vectors[content] = vector
        return vectors

    def update(self) -> int:
        """Read tracked files, rechunk changed content, and return the current chunk count."""
        files = {}
        tracked = run_git(self._root, ["ls-files", "-z"]).split("\0")
        for relative_path in dict.fromkeys(filter(None, tracked)):
            path = self._root / relative_path
            try:
                if not path.is_file() or path.resolve(strict=True) != path:
                    continue
                raw = path.read_bytes()
            except (FileNotFoundError, NotADirectoryError):
                continue
            if b"\0" in raw:
                continue

            digest = hashlib.sha256(raw).digest()
            previous = self._files.get(relative_path)
            if previous is not None and previous.digest == digest:
                files[relative_path] = previous
                continue

            try:
                source = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            chunks = chunk_source(
                relative_path, source, self._encoding,
                chunk_tokens=self._chunk_tokens, overlap=self._overlap,
            )
            files[relative_path] = _FileSnapshot(digest, chunks)

        if files == self._files:
            return len(self._chunks)

        chunks = tuple(chunk for snapshot in files.values() for chunk in snapshot.chunks)
        texts = dict.fromkeys(chunk.content for chunk in chunks)
        vectors = {content: self._vectors[content] for content in texts if content in self._vectors}
        vectors.update(self._embeddings([content for content in texts if content not in vectors]))
        matrix = np.empty((0, 0), dtype=np.float32)
        if chunks:
            matrix = _normalize_rows(np.stack([vectors[chunk.content] for chunk in chunks]))
        # Publish together so failed reads or embedding calls leave the previous snapshot usable.
        self._files, self._chunks, self._vectors, self._matrix = files, chunks, vectors, matrix
        return len(chunks)

    def search(self, query: str, *, k: int = 5, exclude_path: str | None = None) -> list[SearchResult]:
        """Return up to k chunks ordered by cosine similarity, omitting an optional Git-relative path."""
        if k < 0:
            raise ValueError("k must be nonnegative")
        if k == 0 or not self._chunks:
            return []
        if not query.strip():
            raise ValueError("query must contain text")

        vector = self._vectors.get(query)
        if vector is None:
            vector = self._embeddings([query])[query]
        unit_query = _normalize_rows(vector[np.newaxis, :])[0]
        scores = np.clip(self._matrix @ unit_query, -1.0, 1.0)
        ranked = (
            index for index in np.argsort(-scores, kind="stable")
            if self._chunks[index].path != exclude_path
        )
        return [SearchResult(self._chunks[index], float(scores[index])) for index in islice(ranked, k)]
