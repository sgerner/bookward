import asyncio
from collections import OrderedDict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import json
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
from .http_bounds import (
    ERROR_BODY_MAX_BYTES,
    JSON_CONTENT_TYPES,
    ResponseBoundsError,
    read_bounded_bytes_async,
    read_bounded_json_async,
    stream_json_async,
)
from .security import (
    SAFE_SERVICE_PATH_RE,
    canonical_service_url,
    parse_allowed_hosts,
    pinned_stream_async,
    resolve_pinned_target_async,
    safe_error_message,
    sanitize_pinned_error_message,
    send_pinned_json_async,
)

_BEARER_SECRET_RE = re.compile(r"(?i)\bbearer\s+[^\s,;\"']+")
_KEY_TOKEN_RE = re.compile(r"\b(?:sk|rk|pk|gsk|xai|AIza)[A-Za-z0-9_-]{8,}\b")
_DEFAULT_STREAM_JSON_ASYNC = stream_json_async

_OLLAMA_EMBEDDING_KNOWN_SUFFIXES: tuple[str, ...] = (
    "/api/embed",
    "/api/embeddings",
    "/api/tags",
    "/v1/embeddings",
    "/v1/models",
    "/api",
    "/v1",
)
_OPENAI_EMBEDDING_KNOWN_SUFFIXES: tuple[str, ...] = (
    "/v1/embeddings",
    "/embeddings",
    "/v1/models",
    "/models",
    "/v1",
)

FASTEMBED_MODEL_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "BAAI/bge-small-en-v1.5",
        "name": "BGE Small EN v1.5 · 384d (fast default)",
        "dimensions": 384,
    },
    {
        "id": "BAAI/bge-base-en-v1.5",
        "name": "BGE Base EN v1.5 · 768d (balanced)",
        "dimensions": 768,
    },
    {
        "id": "BAAI/bge-large-en-v1.5",
        "name": "BGE Large EN v1.5 · 1024d (highest quality)",
        "dimensions": 1024,
    },
    {
        "id": "sentence-transformers/all-MiniLM-L6-v2",
        "name": "All-MiniLM-L6-v2 · 384d (lightweight)",
        "dimensions": 384,
    },
    {
        "id": "snowflake/snowflake-arctic-embed-s",
        "name": "Snowflake Arctic Embed S · 384d",
        "dimensions": 384,
    },
    {
        "id": "snowflake/snowflake-arctic-embed-m",
        "name": "Snowflake Arctic Embed M · 768d",
        "dimensions": 768,
    },
    {
        "id": "jinaai/jina-embeddings-v2-small-en",
        "name": "Jina Embeddings v2 Small EN · 512d (8k context)",
        "dimensions": 512,
    },
    {
        "id": "jinaai/jina-embeddings-v2-base-en",
        "name": "Jina Embeddings v2 Base EN · 768d (8k context)",
        "dimensions": 768,
    },
    {
        "id": "mixedbread-ai/mxbai-embed-large-v1",
        "name": "Mixedbread Embed Large v1 · 1024d",
        "dimensions": 1024,
    },
)


def embedding_allowed_hosts(raw: str | None = None) -> set[str]:
    source = settings.embedding_allowed_hosts if raw is None else raw
    return parse_allowed_hosts(source)


def sanitize_embedding_error(
    error: object,
    *,
    api_key: str = "",
    limit: int = 500,
) -> str:
    cleaned = safe_error_message(error, limit=max(limit * 2, 1000))
    secret = str(api_key or "").strip()
    if secret:
        cleaned = cleaned.replace(secret, "[redacted]")
    cleaned = _BEARER_SECRET_RE.sub("Bearer [redacted]", cleaned)
    cleaned = _KEY_TOKEN_RE.sub("[redacted]", cleaned)
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", cleaned).strip()
    return (cleaned or "Request failed")[:limit]


def _strip_embedding_known_suffix(path: str, backend: str) -> str:
    cleaned = (path or "").rstrip("/")
    if not cleaned:
        return ""
    norm_backend = str(backend or "").strip().lower()
    suffixes = (
        _OLLAMA_EMBEDDING_KNOWN_SUFFIXES
        if norm_backend == "ollama"
        else _OPENAI_EMBEDDING_KNOWN_SUFFIXES
        if norm_backend == "openai-compatible"
        else ()
    )
    for suffix in suffixes:
        if cleaned.endswith(suffix):
            return cleaned[: -len(suffix)].rstrip("/")
    return cleaned


def canonical_embedding_endpoint_key(
    url: str,
    backend: str = "",
) -> tuple[str, str, int, str] | None:
    raw = str(url or "").strip()
    if not raw or "\\" in raw:
        return None
    parsed = urlparse(raw)
    try:
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or port == 0
    ):
        return None
    raw_path = parsed.path or ""
    if "%" in raw_path or any(seg in {".", ".."} for seg in raw_path.split("/")):
        return None
    if raw_path and not SAFE_SERVICE_PATH_RE.fullmatch(raw_path):
        return None
    scheme = parsed.scheme.lower()
    hostname = parsed.hostname.lower().rstrip(".")
    if not hostname:
        return None
    resolved_port = (
        int(port)
        if port is not None
        else (443 if scheme == "https" else 80)
    )
    base_path = _strip_embedding_known_suffix(raw_path, backend)
    return (scheme, hostname, resolved_port, base_path)


def _extract_error_detail_from_bytes(
    err_raw: bytes,
    *,
    api_key: str = "",
    pinned_address: str = "",
    logical_host: str = "",
) -> str:
    if not err_raw or not err_raw.strip():
        return ""
    try:
        err_body = json.loads(err_raw)
    except Exception:
        return ""
    detail = ""
    if isinstance(err_body, Mapping):
        raw_err = err_body.get("error")
        if isinstance(raw_err, Mapping):
            detail = str(raw_err.get("message") or "").strip()
        elif isinstance(raw_err, str):
            detail = raw_err.strip()
    if not detail:
        return ""
    if pinned_address and logical_host and pinned_address != logical_host:
        detail = sanitize_pinned_error_message(
            detail,
            address=pinned_address,
            hostname=logical_host,
            limit=300,
        )
    return sanitize_embedding_error(detail, api_key=api_key, limit=300)


def _format_embedding_http_status_error(
    exc: httpx.HTTPStatusError,
    *,
    api_key: str = "",
) -> str:
    raw_msg = str(exc or "").strip()
    if raw_msg.startswith("HTTP "):
        return sanitize_embedding_error(raw_msg, api_key=api_key, limit=500)
    response = getattr(exc, "response", None)
    status_code = int(getattr(response, "status_code", 0) or 0)
    if 300 <= status_code < 400 or getattr(response, "is_redirect", False):
        return "Redirects are not allowed for the embedding endpoint"
    if status_code >= 400:
        detail = ""
        if response is not None:
            try:
                content = response.content[:ERROR_BODY_MAX_BYTES]
                detail = _extract_error_detail_from_bytes(content, api_key=api_key)
            except Exception:
                detail = ""
        return f"HTTP {status_code}: {detail}" if detail else f"HTTP {status_code}"
    return "Embedding provider returned an unsuccessful response"


async def _consume_embedding_response(
    response: httpx.Response,
    *,
    max_bytes: int,
    size_error: str,
    api_key: str = "",
    pinned_address: str = "",
    logical_host: str = "",
) -> Any:
    effective_request = response.request
    status_code = int(getattr(response, "status_code", 200))
    if 300 <= status_code < 400 or getattr(response, "is_redirect", False):
        raise ValueError("Redirects are not allowed for the embedding endpoint")
    if status_code >= 400:
        detail = ""
        error_cap = min(max_bytes, ERROR_BODY_MAX_BYTES)
        if error_cap > 0:
            try:
                err_raw = await read_bounded_bytes_async(
                    response,
                    max_bytes=error_cap,
                    allowed_content_types=JSON_CONTENT_TYPES,
                    allow_missing_content_type=True,
                )
                detail = _extract_error_detail_from_bytes(
                    err_raw,
                    api_key=api_key,
                    pinned_address=pinned_address,
                    logical_host=logical_host,
                )
            except Exception:
                detail = ""
        msg = f"HTTP {status_code}: {detail}" if detail else f"HTTP {status_code}"
        sanitized_response = httpx.Response(status_code, request=effective_request)
        raise httpx.HTTPStatusError(
            msg,
            request=effective_request,
            response=sanitized_response,
        )
    return await read_bounded_json_async(
        response,
        max_bytes=max_bytes,
        allowed_content_types=JSON_CONTENT_TYPES,
        allow_missing_content_type=True,
        size_error=size_error,
    )


async def _request_embedding_json(
    method: str,
    base_url: str,
    suffix: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    api_key: str = "",
    timeout_seconds: float = 120.0,
    size_error: str = "Embedding response is too large",
) -> Any:
    verb = method.strip().upper() or "POST"
    original, hostname = canonical_service_url(
        base_url,
        suffix,
        reject_percent_in_base_path=True,
        default_root_path=True,
    )
    target = await resolve_pinned_target_async(
        original,
        allow_http=original.scheme == "http",
        allowed_hosts=embedding_allowed_hosts(),
    )
    extra_kwargs: dict[str, Any] = {}
    if json_body is not None:
        extra_kwargs["json"] = json_body

    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=False,
        trust_env=False,
    ) as client:
        if stream_json_async is not _DEFAULT_STREAM_JSON_ASYNC:
            _response, payload = await send_pinned_json_async(
                verb,
                target,
                client=client,
                max_bytes=settings.embedding_max_bytes,
                size_error=size_error,
                headers=headers,
                json_requester=stream_json_async,
                **extra_kwargs,
            )
            return payload
        async with pinned_stream_async(
            client,
            verb,
            target,
            headers=headers,
            **extra_kwargs,
        ) as (response, active_address):
            return await _consume_embedding_response(
                response,
                max_bytes=settings.embedding_max_bytes,
                size_error=size_error,
                api_key=api_key,
                pinned_address=active_address or "",
                logical_host=target.hostname or hostname,
            )



async def _post_embedding_json(
    base_url: str,
    suffix: str,
    *,
    json_body: dict,
    headers: dict[str, str] | None = None,
    api_key: str = "",
):
    return await _request_embedding_json(
        "POST",
        base_url,
        suffix,
        json_body=json_body,
        headers=headers,
        api_key=api_key,
    )


def _parse_discovered_embedding_models(
    backend: str,
    payload: Any,
) -> list[dict[str, str]]:
    if not isinstance(payload, Mapping):
        if backend == "ollama":
            raise ValueError("Ollama /api/tags response must be a JSON object")
        raise ValueError("Models endpoint response must be a JSON object")

    raw_items: Any
    if backend == "ollama":
        raw_items = payload.get("models")
        if not isinstance(raw_items, list):
            raise ValueError("Ollama /api/tags response must contain a models list")
    else:
        raw_items = payload.get("data")
        if not isinstance(raw_items, list):
            raw_items = payload.get("models")
        if not isinstance(raw_items, list):
            raise ValueError("Models endpoint response must contain a data list")

    seen: set[str] = set()
    models: list[dict[str, str]] = []
    for item in raw_items:
        if not isinstance(item, Mapping):
            continue
        if backend == "ollama":
            model_id = str(item.get("name") or item.get("model") or "").strip()
            display_name = str(item.get("name") or model_id).strip()
        else:
            model_id = str(item.get("id") or item.get("name") or "").strip()
            display_name = str(item.get("name") or model_id).strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "name": display_name or model_id})
    models.sort(key=lambda entry: entry["name"].casefold())
    return models


def _discovery_base_and_suffix(backend: str, raw_url: str) -> tuple[str, str]:
    cleaned = str(raw_url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("Enter an endpoint URL to load models")
    parsed = urlparse(cleaned)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    base_path = _strip_embedding_known_suffix(parsed.path or "", backend)
    base = urlunsplit((parsed.scheme, parsed.netloc, base_path, "", "")).rstrip("/")
    if backend == "ollama":
        return base, "/api/tags"
    if (parsed.path or "").rstrip("/").endswith("/models"):
        return cleaned, ""
    if (parsed.path or "").rstrip("/").endswith("/embeddings"):
        trimmed_path = (parsed.path or "").rstrip("/")[: -len("/embeddings")]
        return (
            urlunsplit((parsed.scheme, parsed.netloc, trimmed_path, "", "")).rstrip("/"),
            "/models",
        )
    if (parsed.path or "").rstrip("/").endswith("/v1"):
        return cleaned, "/models"
    return base, "/v1/models"


def _embed_base_and_suffix(backend: str, raw_url: str) -> tuple[str, str]:
    cleaned = str(raw_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if (
        not cleaned
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    cleaned_path = (parsed.path or "").rstrip("/")
    base_path = _strip_embedding_known_suffix(cleaned_path, backend)
    base = urlunsplit((parsed.scheme, parsed.netloc, base_path, "", "")).rstrip("/")
    if backend == "ollama":
        return base, "/api/embed"
    if cleaned_path.endswith("/embeddings"):
        return cleaned, ""
    if cleaned_path.endswith("/models"):
        trimmed_path = cleaned_path[: -len("/models")]
        return (
            urlunsplit((parsed.scheme, parsed.netloc, trimmed_path, "", "")).rstrip("/"),
            "/embeddings",
        )
    if cleaned_path.endswith("/v1"):
        return cleaned, "/embeddings"
    return base, "/v1/embeddings"


async def discover_embedding_models(
    *,
    backend: str,
    url: str,
    api_key: str = "",
    timeout_seconds: float = 10.0,
) -> list[dict[str, str]]:
    norm_backend = str(backend or "").strip().lower()
    if norm_backend not in {"ollama", "openai-compatible"}:
        raise ValueError(
            "Remote embedding model discovery is supported for ollama and openai-compatible backends"
        )
    key = str(api_key or "").strip()
    base_url, suffix = _discovery_base_and_suffix(norm_backend, url)
    headers: dict[str, str] = {"accept": "application/json"}
    if key:
        headers["authorization"] = f"Bearer {key}"
    try:
        payload = await _request_embedding_json(
            "GET",
            base_url,
            suffix,
            headers=headers,
            api_key=key,
            timeout_seconds=timeout_seconds,
            size_error="Embedding model discovery response is too large",
        )
        return _parse_discovered_embedding_models(norm_backend, payload)
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            _format_embedding_http_status_error(exc, api_key=key)
        ) from exc
    except ResponseBoundsError:
        raise
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(sanitize_embedding_error(exc, api_key=key)) from exc


class Embedder:
    name = "base"
    model = ""
    async def embed(self, texts: list[str]) -> list[list[float]]: raise NotImplementedError
    async def health(self):
        started = time.perf_counter()
        api_key = str(getattr(self, "key", "") or "")
        try:
            vectors = await self.embed(["Bookward embedding health check"])
            dimensions = len(vectors[0]) if vectors else 0
            if not dimensions: raise ValueError("Provider returned an empty vector")
            return {"ok": True, "backend": self.name, "model": self.model, "dimensions":dimensions, "latency_ms":round((time.perf_counter()-started)*1000)}
        except httpx.HTTPStatusError as exc:
            return {
                "ok": False,
                "backend": self.name,
                "model": self.model,
                "error": _format_embedding_http_status_error(exc, api_key=api_key),
            }
        except Exception as exc:
            return {"ok":False,"backend":self.name,"model":self.model,"error":sanitize_embedding_error(exc, api_key=api_key, limit=500)}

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

def _configured_model_cache(cache_dir: str | None = None) -> str:
    raw = settings.model_cache if cache_dir is None else cache_dir
    cleaned = str(raw).strip()
    return cleaned if cleaned else "/data/models"


def _configured_embedding_threads(threads: int | None = None) -> int:
    raw = settings.embedding_threads if threads is None else threads
    return max(1, int(raw))


def _configured_local_embedder_cache_size() -> int:
    return max(1, int(settings.local_embedder_cache_size))


@contextmanager
def _acquire_local_embedder_lock(
    lock: threading.Lock,
    deadline: float | None,
) -> Iterator[None]:
    if deadline is None:
        lock.acquire()
    else:
        remaining = deadline - time.monotonic()
        if remaining <= 0.0 or not lock.acquire(timeout=remaining):
            raise TimeoutError("Local embedding timed out waiting for embedder lock")
    try:
        yield
    finally:
        lock.release()


class FastEmbedder(Embedder):
    name = "fastembed"

    def __init__(
        self,
        model: str,
        *,
        cache_dir: str | None = None,
        threads: int | None = None,
    ) -> None:
        self.model = model or EMBEDDING_DEFAULT_MODELS["fastembed"]
        self.cache_dir = _configured_model_cache(cache_dir)
        self.threads = _configured_embedding_threads(threads)
        self._client: Any | None = None
        self._lock = threading.Lock()

    def _ensure_client(self) -> Any:
        if self._client is None:
            from fastembed import TextEmbedding

            self._client = TextEmbedding(
                model_name=self.model,
                cache_dir=self.cache_dir,
                threads=self.threads,
            )
        return self._client

    def _embed_sync(
        self,
        texts: list[str],
        timeout: float | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        deadline = (
            None
            if timeout is None
            else time.monotonic() + max(0.0, float(timeout))
        )
        with _acquire_local_embedder_lock(self._lock, deadline):
            client = self._ensure_client()
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("Local embedding timed out before inference")
            return [
                np.asarray(vector, dtype=np.float32).tolist()
                for vector in client.embed(texts)
            ]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self._embed_sync, list(texts))


class SentenceTransformerEmbedder(Embedder):
    name = "sentence-transformers"

    def __init__(self, model: str) -> None:
        self.model = model or EMBEDDING_DEFAULT_MODELS["sentence-transformers"]
        self._client: Any | None = None
        self._lock = threading.Lock()

    def _ensure_client(self) -> Any:
        if self._client is None:
            from sentence_transformers import SentenceTransformer

            self._client = SentenceTransformer(self.model)
        return self._client

    def _embed_sync(
        self,
        texts: list[str],
        timeout: float | None = None,
    ) -> list[list[float]]:
        if not texts:
            return []
        deadline = (
            None
            if timeout is None
            else time.monotonic() + max(0.0, float(timeout))
        )
        with _acquire_local_embedder_lock(self._lock, deadline):
            client = self._ensure_client()
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("Local embedding timed out before inference")
            return (
                client.encode(texts, normalize_embeddings=True)
                .astype("float32")
                .tolist()
            )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self._embed_sync, list(texts))

class OllamaEmbedder(Embedder):
    name = "ollama"
    def __init__(self, url, model): self.url, self.model = str(url or "").strip().rstrip('/'), model
    async def embed(self, texts):
        base_url, suffix = _embed_base_and_suffix("ollama", self.url)
        payload = await _post_embedding_json(
            base_url,
            suffix,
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
        base_url, suffix = _embed_base_and_suffix("openai-compatible", self.url)
        payload = await _post_embedding_json(
            base_url,
            suffix,
            headers=headers,
            json_body={"model": self.model, "input": texts},
            api_key=self.key or "",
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


_LOCAL_EMBEDDER_CACHE: OrderedDict[tuple[str, str, str, int], Embedder] = OrderedDict()
_LOCAL_EMBEDDER_CACHE_LOCK = threading.Lock()


def clear_local_embedder_cache() -> None:
    """Clear cached local ML embedder instances."""
    with _LOCAL_EMBEDDER_CACHE_LOCK:
        _LOCAL_EMBEDDER_CACHE.clear()


def _get_cached_local_embedder(backend: str, model: str) -> Embedder:
    if backend == "fastembed":
        resolved_model = model or EMBEDDING_DEFAULT_MODELS["fastembed"]
        key = (
            backend,
            resolved_model,
            _configured_model_cache(),
            _configured_embedding_threads(),
        )
    elif backend == "sentence-transformers":
        resolved_model = model or EMBEDDING_DEFAULT_MODELS["sentence-transformers"]
        key = (backend, resolved_model, "", 0)
    else:
        raise ValueError(f"Unsupported local ML embedding backend: {backend}")

    max_size = _configured_local_embedder_cache_size()
    with _LOCAL_EMBEDDER_CACHE_LOCK:
        cached = _LOCAL_EMBEDDER_CACHE.get(key)
        if cached is not None:
            _LOCAL_EMBEDDER_CACHE.move_to_end(key)
            while len(_LOCAL_EMBEDDER_CACHE) > max_size:
                _LOCAL_EMBEDDER_CACHE.popitem(last=False)
            return cached
        if backend == "fastembed":
            embedder: Embedder = FastEmbedder(resolved_model)
        else:
            embedder = SentenceTransformerEmbedder(resolved_model)
        _LOCAL_EMBEDDER_CACHE[key] = embedder
        while len(_LOCAL_EMBEDDER_CACHE) > max_size:
            _LOCAL_EMBEDDER_CACHE.popitem(last=False)
        return embedder


def get_embedder(backend=None, model=None, url=None, api_key=None):
    backend, model = resolve_embedding_target(backend, model)
    if backend == "local": return LocalHashingEmbedder()
    if backend == "fastembed": return _get_cached_local_embedder(backend, model)
    if backend == "sentence-transformers": return _get_cached_local_embedder(backend, model)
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

SEMANTIC_QUERY_CACHE_MAX_SIZE = 128
SEMANTIC_QUERY_TIMEOUT_SECONDS = 15.0
SEMANTIC_SEARCH_MIN_SIMILARITY = 0.15

_SEMANTIC_QUERY_VECTOR_CACHE: OrderedDict[
    tuple[str, str, str, int, str], np.ndarray
] = OrderedDict()
_SEMANTIC_QUERY_VECTOR_CACHE_LOCK = threading.Lock()


def normalize_semantic_query_text(query: str) -> str:
    return " ".join(str(query or "").strip().split())


def clear_semantic_query_vector_cache() -> None:
    """Clear cached semantic search query vectors."""
    with _SEMANTIC_QUERY_VECTOR_CACHE_LOCK:
        _SEMANTIC_QUERY_VECTOR_CACHE.clear()


def _semantic_query_cache_key(
    fence: EmbeddingTargetFence, normalized_query: str
) -> tuple[str, str, str, int, str]:
    return (
        fence.backend,
        fence.model,
        fence.url,
        int(fence.generation),
        normalized_query.casefold(),
    )


def get_cached_semantic_query_vector(
    fence: EmbeddingTargetFence, normalized_query: str
) -> np.ndarray | None:
    key = _semantic_query_cache_key(fence, normalized_query)
    with _SEMANTIC_QUERY_VECTOR_CACHE_LOCK:
        cached = _SEMANTIC_QUERY_VECTOR_CACHE.get(key)
        if cached is None:
            return None
        _SEMANTIC_QUERY_VECTOR_CACHE.move_to_end(key)
        return cached.copy()


def put_cached_semantic_query_vector(
    fence: EmbeddingTargetFence,
    normalized_query: str,
    vector: np.ndarray,
    *,
    max_size: int = SEMANTIC_QUERY_CACHE_MAX_SIZE,
) -> None:
    bounded_max = max(1, int(max_size))
    key = _semantic_query_cache_key(fence, normalized_query)
    stored = np.asarray(vector, dtype=np.float32).copy()
    with _SEMANTIC_QUERY_VECTOR_CACHE_LOCK:
        _SEMANTIC_QUERY_VECTOR_CACHE[key] = stored
        _SEMANTIC_QUERY_VECTOR_CACHE.move_to_end(key)
        while len(_SEMANTIC_QUERY_VECTOR_CACHE) > bounded_max:
            _SEMANTIC_QUERY_VECTOR_CACHE.popitem(last=False)


def vector_blob(vector): return np.asarray(vector, dtype=np.float32).tobytes()
def content_hash(text): return hashlib.sha256(text.encode()).hexdigest()
