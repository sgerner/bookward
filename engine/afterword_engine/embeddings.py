import asyncio
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import ipaddress
import os
import re
import threading
import time
from typing import Any
from urllib.parse import urlparse, urlunsplit
import httpx
import numpy as np
from sklearn.feature_extraction.text import HashingVectorizer
from .config import settings
from .database import SupersededEmbeddingTargetError
from .http_bounds import stream_json_async
from .security import (
    redact_url,
    resolve_public_target,
    safe_error_message,
    sanitize_pinned_error_message,
)

_SAFE_EMBEDDING_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%+:@-]*$")


def embedding_allowed_hosts(raw: str | None = None) -> set[str]:
    source = settings.embedding_allowed_hosts if raw is None else raw
    return {
        host.strip().lower().rstrip(".").strip("[]")
        for host in str(source or "").split(",")
        if host.strip().rstrip(".").strip("[]")
    }


def _canonical_embedding_url(base_url: str, suffix: str) -> tuple[httpx.URL, str]:
    cleaned_base = str(base_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned_base)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Service URL must be a plain HTTP(S) origin") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    base_path = parsed.path.rstrip("/")
    if "\\" in base_path or any(seg in {".", ".."} for seg in base_path.split("/")):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    full_path = f"{base_path}{suffix}"
    if not _SAFE_EMBEDDING_PATH_RE.fullmatch(full_path):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    scheme = parsed.scheme.lower()
    hostname = parsed.hostname.lower().rstrip(".")
    try:
        is_ipv6 = ipaddress.ip_address(hostname).version == 6
    except ValueError:
        is_ipv6 = False
    authority_host = f"[{hostname}]" if is_ipv6 else hostname
    authority = f"{authority_host}:{port}" if port is not None else authority_host
    return httpx.URL(urlunsplit((scheme, authority, full_path, "", ""))), hostname


async def _post_embedding_json(
    base_url: str,
    suffix: str,
    *,
    json_body: dict,
    headers: dict[str, str] | None = None,
):
    original, hostname = _canonical_embedding_url(base_url, suffix)
    request_headers = dict(headers or {})
    if hostname in embedding_allowed_hosts():
        async with httpx.AsyncClient(
            timeout=120,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            _response, payload = await stream_json_async(
                client,
                "POST",
                original,
                headers=request_headers,
                json=json_body,
                max_bytes=settings.embedding_max_bytes,
                size_error="Embedding response is too large",
            )
            return payload

    _, address, resolved_host = await asyncio.to_thread(
        resolve_public_target,
        str(original),
        allow_http=original.scheme == "http",
    )
    pinned = original.copy_with(host=address)
    default_port = 443 if original.scheme == "https" else 80
    host_display = f"[{resolved_host}]" if ":" in resolved_host else resolved_host
    host_header = (
        host_display
        if original.port in (None, default_port)
        else f"{host_display}:{original.port}"
    )
    pinned_headers = {**request_headers, "Host": host_header}
    async with httpx.AsyncClient(
        timeout=120,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        public_request = client.build_request("POST", redact_url(str(original)))
        try:
            _response, payload = await stream_json_async(
                client,
                "POST",
                pinned,
                headers=pinned_headers,
                extensions={"sni_hostname": resolved_host},
                json=json_body,
                max_bytes=settings.embedding_max_bytes,
                size_error="Embedding response is too large",
                public_request=public_request,
            )
            return payload
        except httpx.RequestError as exc:
            sanitized = sanitize_pinned_error_message(
                exc,
                address=address,
                hostname=resolved_host,
            )
            try:
                rewritten = type(exc)(sanitized, request=public_request)
            except TypeError:
                rewritten = httpx.RequestError(sanitized, request=public_request)
            raise rewritten from None


class Embedder:
    name = "base"
    model = ""
    async def embed(self, texts: list[str]) -> list[list[float]]: raise NotImplementedError
    async def health(self):
        started = time.perf_counter()
        try:
            vectors = await self.embed(["Bookward embedding health check"])
            dimensions = len(vectors[0]) if vectors else 0
            if not dimensions: raise ValueError("Provider returned an empty vector")
            return {"ok": True, "backend": self.name, "model": self.model, "dimensions":dimensions, "latency_ms":round((time.perf_counter()-started)*1000)}
        except httpx.HTTPStatusError:
            return {
                "ok": False,
                "backend": self.name,
                "model": self.model,
                "error": "Embedding provider returned an unsuccessful response",
            }
        except Exception as exc:
            return {"ok":False,"backend":self.name,"model":self.model,"error":safe_error_message(exc, limit=500)}

class LocalHashingEmbedder(Embedder):
    name = "local"
    model = "hashing-768"

    def __init__(self):
        self.vectorizer = HashingVectorizer(
            n_features=768,
            alternate_sign=False,
            norm="l2",
            ngram_range=(1, 2),
            stop_words="english",
        )

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        in_worker = threading.current_thread() is not threading.main_thread()
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 16):
            if start and in_worker:
                time.sleep(0.0002)
            batch = (
                self.vectorizer.transform(texts[start : start + 16])
                .toarray()
                .astype("float32")
            )
            vectors.extend(row.tolist() for row in batch)
        return vectors

    def _embed_numpy_sync(self, texts: list[str]) -> list[np.ndarray]:
        if not texts:
            return []
        in_worker = threading.current_thread() is not threading.main_thread()
        vectors: list[np.ndarray] = []
        for start in range(0, len(texts), 16):
            if start and in_worker:
                time.sleep(0.0002)
            batch = (
                self.vectorizer.transform(texts[start : start + 16])
                .toarray()
                .astype("float32")
            )
            vectors.extend(batch[idx].copy() for idx in range(len(batch)))
        return vectors

    async def _embed_numpy(self, texts) -> list[np.ndarray]:
        return await asyncio.to_thread(self._embed_numpy_sync, list(texts))

    async def embed(self, texts):
        return await asyncio.to_thread(self._embed_sync, list(texts))

class FastEmbedder(Embedder):
    name = "fastembed"
    def __init__(self, model):
        from fastembed import TextEmbedding
        self.model = model or "BAAI/bge-small-en-v1.5"
        self.client = TextEmbedding(model_name=self.model, cache_dir=os.getenv("AFTERWORD_MODEL_CACHE", "/data/models"))
    async def embed(self, texts): return await asyncio.to_thread(lambda: [np.asarray(vector, dtype=np.float32).tolist() for vector in self.client.embed(texts)])

class SentenceTransformerEmbedder(Embedder):
    name = "sentence-transformers"
    def __init__(self, model):
        from sentence_transformers import SentenceTransformer
        self.model = model
        self.client = SentenceTransformer(model)
    async def embed(self, texts): return await asyncio.to_thread(lambda: self.client.encode(texts, normalize_embeddings=True).astype("float32").tolist())

class OllamaEmbedder(Embedder):
    name = "ollama"
    def __init__(self, url, model): self.url, self.model = str(url or "").strip().rstrip('/'), model
    async def embed(self, texts):
        payload = await _post_embedding_json(
            self.url,
            "/api/embed",
            json_body={"model": self.model, "input": texts},
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("embeddings"), list):
            raise ValueError("Embedding provider response must contain an embeddings list")
        return payload["embeddings"]


def _ordered_openai_embeddings(payload, expected_count: int) -> list[list[float]]:
    """Return vectors in request order, rejecting ambiguous provider indexes."""

    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Embedding provider response must contain a data list")
    data = payload["data"]
    if len(data) != expected_count:
        raise ValueError("Embedding provider returned the wrong number of vectors")
    if any(not isinstance(item, dict) for item in data):
        raise ValueError("Embedding provider returned malformed vector entries")
    has_indexes = ["index" in item for item in data]
    if not all(has_indexes):
        if not any(has_indexes):
            raise ValueError("Embedding provider response omitted vector indexes")
        raise ValueError("Embedding provider returned incomplete vector indexes")
    if all(has_indexes):
        indexes = [item["index"] for item in data]
        if (
            any(isinstance(index, bool) or not isinstance(index, int) for index in indexes)
            or sorted(indexes) != list(range(expected_count))
        ):
            raise ValueError("Embedding provider returned invalid vector indexes")
        data = sorted(data, key=lambda item: item["index"])
    vectors = [item.get("embedding") for item in data]
    if any(not isinstance(vector, list) or not vector for vector in vectors):
        raise ValueError("Embedding provider returned malformed vectors")
    return vectors

class OpenAICompatibleEmbedder(Embedder):
    name = "openai-compatible"
    def __init__(self, url, model, key): self.url, self.model, self.key = str(url or "").strip().rstrip('/'), model, key
    async def embed(self, texts):
        headers = {"authorization": f"Bearer {self.key}"} if self.key else {}
        suffix = "/embeddings" if self.url.endswith("/v1") else "/v1/embeddings"
        payload = await _post_embedding_json(
            self.url,
            suffix,
            headers=headers,
            json_body={"model": self.model, "input": texts},
        )
        return _ordered_openai_embeddings(payload, len(texts))

EMBEDDING_DEFAULT_MODELS = {
    "local": "hashing-768",
    "fastembed": "BAAI/bge-small-en-v1.5",
    "sentence-transformers": "sentence-transformers/all-MiniLM-L6-v2",
    "ollama": "qwen3-embedding:0.6b",
}


def resolve_embedding_target(backend=None, model=None) -> tuple[str, str]:
    resolved_backend = (
        str(settings.embedding_backend if backend is None else backend).strip()
        or str(settings.embedding_backend).strip()
        or "local"
    )
    raw_model = str(settings.embedding_model if model is None else model).strip()
    if resolved_backend == "local":
        if not raw_model or raw_model in EMBEDDING_DEFAULT_MODELS.values():
            return "local", "hashing-768"
        return "local", raw_model
    resolved_model = (
        EMBEDDING_DEFAULT_MODELS.get(resolved_backend, "")
        if not raw_model or raw_model == "hashing-768"
        else raw_model
    )
    return resolved_backend, resolved_model


EMBEDDING_TARGET_GENERATION_KEY = "embedding_target_generation"


@dataclass(frozen=True)
class EmbeddingTargetFence:
    backend: str
    model: str
    url: str
    generation: int = 0


EmbeddingTargetSupersededError = SupersededEmbeddingTargetError


_ACTIVE_EMBEDDING_TARGET_FENCE: ContextVar[EmbeddingTargetFence | None] = ContextVar(
    "afterword_active_embedding_target_fence",
    default=None,
)


def active_embedding_target_fence() -> EmbeddingTargetFence | None:
    return _ACTIVE_EMBEDDING_TARGET_FENCE.get()


@contextmanager
def embedding_target_fence_scope(fence: EmbeddingTargetFence | None):
    token = _ACTIVE_EMBEDDING_TARGET_FENCE.set(fence)
    try:
        yield fence
    finally:
        _ACTIVE_EMBEDDING_TARGET_FENCE.reset(token)


IN_PROCESS_EMBEDDING_BACKENDS = frozenset(
    {"local", "fastembed", "sentence-transformers"}
)


def normalize_embedding_url(url=None) -> str:
    return str(url or "").strip().rstrip("/")


def _effective_target_url(resolved_backend: str, raw_url: Any) -> str:
    if resolved_backend in IN_PROCESS_EMBEDDING_BACKENDS:
        return ""
    candidate = settings.embedding_url if raw_url is None else raw_url
    normalized = normalize_embedding_url(candidate)
    if not normalized and resolved_backend == "ollama":
        return normalize_embedding_url(settings.embedding_url)
    return normalized


def resolve_embedding_target_spec(
    backend: Any = None,
    model: Any = None,
    url: Any = None,
) -> tuple[str, str, str]:
    if isinstance(backend, Mapping) and model is None and url is None:
        source = backend
        resolved_backend, resolved_model = resolve_embedding_target(
            source.get("embedding_backend", settings.embedding_backend),
            source.get("embedding_model", settings.embedding_model),
        )
        normalized_url = _effective_target_url(
            resolved_backend,
            source.get("embedding_url", settings.embedding_url),
        )
        return resolved_backend, resolved_model, normalized_url
    resolved_backend, resolved_model = resolve_embedding_target(backend, model)
    normalized_url = _effective_target_url(resolved_backend, url)
    return resolved_backend, resolved_model, normalized_url


def embedding_target_fence_from_settings(
    cfg: Mapping[str, Any] | None = None,
) -> EmbeddingTargetFence:
    backend, model, url = resolve_embedding_target_spec(cfg)
    raw_generation = (cfg or {}).get(EMBEDDING_TARGET_GENERATION_KEY, "0")
    try:
        generation = max(0, int(raw_generation))
    except (TypeError, ValueError):
        generation = 0
    return EmbeddingTargetFence(
        backend=backend,
        model=model,
        url=url,
        generation=generation,
    )


def read_embedding_target_fence(con) -> EmbeddingTargetFence:
    stored = {
        str(item[0]): str(item[1] or "")
        for item in con.execute(
            "SELECT key, value FROM settings WHERE key IN ("
            "'embedding_backend', 'embedding_model', 'embedding_url', 'embedding_target_generation'"
            ")"
        ).fetchall()
    }
    return embedding_target_fence_from_settings(stored)


def verify_embedding_target_fence(
    con, expected: EmbeddingTargetFence | None = None
) -> EmbeddingTargetFence:
    target_fence = (
        expected if expected is not None else active_embedding_target_fence()
    )
    actual = read_embedding_target_fence(con)
    if target_fence is not None and actual != target_fence:
        raise EmbeddingTargetSupersededError(
            "Embedding configuration changed during operation"
        )
    return actual


def get_embedder(backend=None, model=None, url=None, api_key=None):
    backend, model = resolve_embedding_target(backend, model)
    if backend == "local": return LocalHashingEmbedder()
    if backend == "fastembed": return FastEmbedder(model or "BAAI/bge-small-en-v1.5")
    if backend == "sentence-transformers": return SentenceTransformerEmbedder(model or "sentence-transformers/all-MiniLM-L6-v2")
    if backend == "ollama": return OllamaEmbedder(url or settings.embedding_url, model or "qwen3-embedding:0.6b")
    if backend == "openai-compatible":
        if not url: raise ValueError("OpenAI-compatible providers require an endpoint URL")
        if not model: raise ValueError("OpenAI-compatible providers require an explicit model name")
        resolved_key = settings.embedding_api_key if api_key is None else api_key
        return OpenAICompatibleEmbedder(url, model, resolved_key)
    raise ValueError(f"Unsupported embedding backend: {backend}")

def cosine(left, right):
    try:
        with np.errstate(over="ignore", invalid="ignore"):
            a = np.asarray(left, dtype=np.float64)
            b = np.asarray(right, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Embedding vectors must contain numeric values") from exc
    if a.ndim != 1 or b.ndim != 1 or a.shape != b.shape or not a.size:
        raise ValueError("Embedding vectors must be non-empty rows with matching dimensions")
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError("Embedding vectors must contain only finite values")
    a_scale, b_scale = np.max(np.abs(a)), np.max(np.abs(b))
    if not a_scale or not b_scale:
        return 0.0
    a = a / a_scale
    b = b / b_scale
    a_norm, b_norm = np.linalg.norm(a), np.linalg.norm(b)
    return float(np.dot(a, b) / (a_norm * b_norm))

def vector_blob(vector): return np.asarray(vector, dtype=np.float32).tobytes()
def content_hash(text): return hashlib.sha256(text.encode()).hexdigest()
