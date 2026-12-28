"""Reproducible public-study embeddings with resumable, input-bound checkpoints."""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from itertools import batched
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
import numpy as np

from afterword_engine.lexical import document
from evaluate_embedding_representations import QWEN_DIGEST, QWEN_MODEL
from semantic_embeddings import offline_model, runtime as bge_runtime

BGE = "bge"
OLLAMA = {
    "small": ("qwen3-embedding:0.6b", "ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d", 1024),
    "qwen": (QWEN_MODEL, QWEN_DIGEST, 2560),
}
BACKENDS = (BGE, *OLLAMA)


def _checked(array, n, width):
    x = np.asarray(array, dtype=np.float32)
    if (x.shape != (n, width) or not np.isfinite(x).all()
            or not np.allclose(np.linalg.norm(x, axis=1), 1, atol=1e-4)):
        raise ValueError("Expected one normalized vector per study document")
    return x


def _key(*parts):
    return sha256(json.dumps(parts, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _batch(path: Path, version: str, texts: list[str], width: int, encode):
    """Only checkpoint a complete, verified response. A failed batch is retryable."""
    key = _key(version, texts)
    if path.exists():
        with np.load(path, allow_pickle=False) as data:
            vectors = _checked(data["vectors"], len(texts), width)
            if str(data["key"]) != key or str(data["digest"]) != sha256(vectors.tobytes()).hexdigest():
                raise ValueError("Different study inputs or damaged embedding cache")
            return vectors
    vectors = _checked(encode(texts), len(texts), width)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            np.savez(stream, vectors=vectors, key=key, digest=sha256(vectors.tobytes()).hexdigest())
            stream.flush()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    return vectors


def _verify_model(client, name, digest, *, loaded=False):
    endpoint = "/api/ps" if loaded else "/api/tags"
    models = client.get(endpoint).raise_for_status().json()["models"]
    if [r.get("digest") for r in models if r.get("name") == name] != [digest]:
        raise ValueError("Expected the exact local model manifest")


@contextmanager
def encoder(backend: str, cache: Path | None, port: int):
    if backend == BGE:
        if cache is None:
            raise ValueError("BGE-small requires a verified local snapshot")
        model = offline_model(cache)
        yield {**bge_runtime(), "dimensions": 384}, lambda texts: list(model.embed(texts, batch_size=64))
        return

    if not 1 <= port <= 65535:
        raise ValueError("Expected a loopback port")
    name, digest, width = OLLAMA[backend]
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}", timeout=300, trust_env=False, follow_redirects=False,
    ) as client:
        _verify_model(client, name, digest)
        version = client.get("/api/version").raise_for_status().json()["version"]

        def encode(texts):
            _verify_model(client, name, digest)
            payload = {"model": name, "input": texts, "truncate": False, "keep_alive": "2m"}
            answer = client.post("/api/embed", json=payload).raise_for_status().json()
            if answer["model"] != name:
                raise ValueError("Unexpected embedding model")
            _verify_model(client, name, digest, loaded=True)
            return answer["embeddings"]

        yield {"model": name, "digest": digest, "dimensions": width, "ollama": version}, encode


def embeddings(cache, version, sample, trials, catalog, encode, *, include_seed_listings=True):
    """Use the serving document, with one table per query shape and no identities on disk."""
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    anchors = sorted({key for trial in trials for _, key, _ in trial.history})
    listings = sorted(catalog) if include_seed_listings else sorted({
        key for trial in trials for _, key, _ in trial.target
    })
    width = version["embedding"]["dimensions"]
    size = 512 if version["backend"] == BGE else 32

    def table(kind, keys):
        fingerprint = _key(version, sample, kind, keys)
        result = {}
        for index, chunk in enumerate(batched(keys, size)):
            texts = []
            for key in chunk:
                row = catalog[key]
                if kind == "read":
                    row = {"title": row["title"], "author": row["author"], "rating": None}
                texts.append(document(row))
            path = cache / f"{kind}-{index:06d}.npz"
            vectors = _batch(path, fingerprint, texts, width, encode)
            result.update(zip(chunk, vectors, strict=True))
            if index * size % 4096 == 0:
                print(f"{kind} vectors {len(result)} of {len(keys)}", flush=True)
        return result

    return table("read", anchors), table("listing", listings)
