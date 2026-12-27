"""Load precisely the offline BGE-small snapshot for the semantic reader comparison."""
from __future__ import annotations

from hashlib import file_digest
from importlib.metadata import version
from pathlib import Path

import numpy as np


MODEL = "BAAI/bge-small-en-v1.5"
REPOSITORY = "Qdrant/bge-small-en-v1.5-onnx-Q"
REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
DIGESTS = {
    "config.json": "13582bcf2effc85b7bf3d3f5532e686bc1c9ce86bb009d10f0ec33cbe92299dd",
    "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
    "special_tokens_map.json": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    "tokenizer_config.json": "0b29c7bfc889e53b36d9dd3e686dd4300f6525110eaa98c76a5dafceb2029f53",
}


def verified_snapshot(cache: Path) -> Path:
    snapshot = cache / ("models--" + REPOSITORY.replace("/", "--")) / "snapshots" / REVISION
    for name, digest in DIGESTS.items():
        with (snapshot / name).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Different embedding file: {name}")
    return snapshot


def offline_model(cache: Path):
    snapshot = verified_snapshot(cache)
    from fastembed import TextEmbedding

    # Point directly at the verified snapshot. A changed local refs/main
    # must not silently switch tokenizer or network between phases.
    return TextEmbedding(
        model_name=MODEL, cache_dir=str(cache), local_files_only=True,
        specific_model_path=str(snapshot), providers=["CPUExecutionProvider"], threads=4,
    )


def runtime() -> dict:
    return {
        "model": MODEL, "repository": REPOSITORY, "revision": REVISION, "sha256": DIGESTS,
        "packages": {k: version(k) for k in ("numpy", "fastembed", "onnxruntime", "tokenizers")},
    }


def validate_vectors(vectors, *, rows):
    array = np.asarray(vectors, dtype=np.float32)
    if (array.shape != (rows, 384) or not np.isfinite(array).all()
            or not np.allclose(np.linalg.norm(array, axis=1), 1, atol=1e-5)):
        raise ValueError("Expected one normalized BGE-small vector per document")
    return array
