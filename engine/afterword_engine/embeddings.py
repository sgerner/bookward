import asyncio
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import hashlib
import ipaddress
import json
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
from .http_bounds import (
    ERROR_BODY_MAX_BYTES,
    JSON_CONTENT_TYPES,
    ResponseBoundsError,
    read_bounded_bytes_async,
    read_bounded_json_async,
    stream_json_async,
)
from .security import (
    parse_allowed_hosts,
    pinned_stream_async,
    redact_url,
    resolve_pinned_target_async,
    safe_error_message,
    sanitize_pinned_error_message,
    send_pinned_json_async,
)

_SAFE_EMBEDDING_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/%+:@-]*$")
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


def looks_like_local_embedding_host(host: str) -> bool:
    cleaned = str(host or "").strip().lower().strip("[]").rstrip(".")
    if not cleaned:
        return False
    try:
        addr = ipaddress.ip_address(cleaned)
        if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
            return False
        return bool(addr.is_loopback or addr.is_private)
    except ValueError:
        pass
    if cleaned == "localhost" or cleaned.endswith(
        (".localhost", ".local", ".internal", ".lan", ".home.arpa")
    ):
        return True
    return "." not in cleaned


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
    if raw_path and not _SAFE_EMBEDDING_PATH_RE.fullmatch(raw_path):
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


def canonical_embedding_url(url: str, backend: str = "") -> str:
    key = canonical_embedding_endpoint_key(url, backend)
    if key is None:
        return ""
    scheme, hostname, port, base_path = key
    try:
        is_ipv6 = ipaddress.ip_address(hostname).version == 6
    except ValueError:
        is_ipv6 = False
    authority_host = f"[{hostname}]" if is_ipv6 else hostname
    default_port = 443 if scheme == "https" else 80
    authority = (
        authority_host if port == default_port else f"{authority_host}:{port}"
    )
    return urlunsplit((scheme, authority, base_path, "", ""))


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
        or port == 0
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    base_path = parsed.path.rstrip("/")
    if "\\" in base_path or "%" in base_path or any(
        seg in {".", ".."} for seg in base_path.split("/")
    ):
        raise ValueError("Service URL must be a plain HTTP(S) origin")
    full_path = f"{base_path}{suffix}" or "/"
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


async def _stream_embedding_json(
    client: httpx.AsyncClient,
    method: str,
    url: httpx.URL,
    *,
    headers: dict[str, str],
    json_body: dict[str, Any] | None = None,
    extensions: dict[str, Any] | None = None,
    max_bytes: int,
    size_error: str,
    public_request: httpx.Request | None = None,
    api_key: str = "",
    pinned_address: str = "",
    logical_host: str = "",
) -> Any:
    request_kwargs: dict[str, Any] = {"headers": headers}
    if json_body is not None:
        request_kwargs["json"] = json_body
    if extensions is not None:
        request_kwargs["extensions"] = extensions

    if stream_json_async is not _DEFAULT_STREAM_JSON_ASYNC:
        extra_kwargs: dict[str, Any] = {}
        if public_request is not None:
            extra_kwargs["public_request"] = public_request
        _response, payload = await stream_json_async(
            client,
            method,
            url,
            max_bytes=max_bytes,
            size_error=size_error,
            **request_kwargs,
            **extra_kwargs,
        )
        return payload

    request = client.build_request(method, url, **request_kwargs)
    response = await client.send(request, stream=True)
    try:
        effective_request = (
            public_request if public_request is not None else response.request
        )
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
    finally:
        await response.aclose()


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
    original, hostname = _canonical_embedding_url(base_url, suffix)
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
        base_url = self.url
        for known_suffix in ("/api/embed", "/api"):
            if base_url.endswith(known_suffix):
                base_url = base_url[: -len(known_suffix)].rstrip("/")
                break
        payload = await _post_embedding_json(
            base_url,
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
        if self.url.endswith("/embeddings"):
            suffix = ""
        elif self.url.endswith("/v1"):
            suffix = "/embeddings"
        else:
            suffix = "/v1/embeddings"
        payload = await _post_embedding_json(
            self.url,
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
