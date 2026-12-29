import asyncio
import sys
import threading
import time
import types

import numpy as np
import pytest

from afterword_engine import embeddings
from afterword_engine.config import settings
from afterword_engine.embeddings import (
    FastEmbedder,
    LocalHashingEmbedder,
    OllamaEmbedder,
    OpenAICompatibleEmbedder,
    SentenceTransformerEmbedder,
    _ordered_openai_embeddings,
    clear_local_embedder_cache,
    get_embedder,
    resolve_embedding_target,
)


@pytest.fixture(autouse=True)
def _isolate_local_embedder_cache():
    clear_local_embedder_cache()
    yield
    clear_local_embedder_cache()


def test_openai_embeddings_are_restored_to_request_order():
    response = {
        "data": [
            {"index": 1, "embedding": [0.0, 1.0]},
            {"index": 0, "embedding": [1.0, 0.0]},
        ]
    }
    assert _ordered_openai_embeddings(response, 2) == [[1.0, 0.0], [0.0, 1.0]]


def test_openai_embeddings_without_indexes_are_rejected_as_ambiguous():
    response = {"data": [{"embedding": [1.0]}, {"embedding": [2.0]}]}
    with pytest.raises(ValueError, match="omitted vector indexes"):
        _ordered_openai_embeddings(response, 2)


@pytest.mark.parametrize(
    ("response", "expected_count", "message"),
    [
        ({"data": [{"index": 0, "embedding": [1]}, {"index": 0, "embedding": [2]}]}, 2, "indexes"),
        ({"data": [{"index": 0, "embedding": [1]}, {"embedding": [2]}]}, 2, "incomplete"),
        ({"data": [{"index": 0, "embedding": [1]}]}, 2, "number"),
        ({"data": [{"index": 0}]}, 1, "malformed vectors"),
    ],
)
def test_openai_embeddings_reject_ambiguous_or_malformed_responses(
    response, expected_count, message
):
    with pytest.raises(ValueError, match=message):
        _ordered_openai_embeddings(response, expected_count)


def test_resolve_embedding_target_resolves_provider_defaults_without_side_effects(
    monkeypatch,
):
    monkeypatch.setattr(settings, "embedding_backend", "ollama")
    monkeypatch.setattr(settings, "embedding_model", "hashing-768")
    assert resolve_embedding_target() == ("ollama", "qwen3-embedding:0.6b")
    assert resolve_embedding_target("fastembed", "hashing-768") == (
        "fastembed",
        "BAAI/bge-small-en-v1.5",
    )
    assert resolve_embedding_target("local", "") == ("local", "hashing-768")
    assert resolve_embedding_target("local", "qwen3-embedding:0.6b") == (
        "local",
        "hashing-768",
    )
    assert resolve_embedding_target("local", "test-model") == ("local", "test-model")
    assert resolve_embedding_target(
        "sentence-transformers", "hashing-768"
    ) == ("sentence-transformers", "sentence-transformers/all-MiniLM-L6-v2")
    assert resolve_embedding_target("openai-compatible", "hashing-768") == (
        "openai-compatible",
        "",
    )
    assert resolve_embedding_target("openai-compatible", "") == (
        "openai-compatible",
        "",
    )
    assert resolve_embedding_target(
        "openai-compatible", "text-embedding-3-small"
    ) == ("openai-compatible", "text-embedding-3-small")


def test_get_embedder_respects_cleared_api_key_over_env_default(monkeypatch):
    monkeypatch.setattr(settings, "embedding_api_key", "k-env")

    default_embedder = get_embedder(
        "openai-compatible", "bge-m3", "http://vllm:8000", None
    )
    assert isinstance(default_embedder, OpenAICompatibleEmbedder)
    assert default_embedder.key == "k-env"

    cleared_embedder = get_embedder(
        "openai-compatible", "bge-m3", "http://vllm:8000", ""
    )
    assert isinstance(cleared_embedder, OpenAICompatibleEmbedder)
    assert cleared_embedder.key == ""


def test_openai_compatible_embedder_omits_bearer_header_when_key_is_blank(monkeypatch):
    monkeypatch.setattr(embeddings.settings, "embedding_allowed_hosts", "vllm")
    captured_headers: list[dict] = []

    async def fake_stream_json_async(_client, _method, _url, *, headers, **_kwargs):
        captured_headers.append(dict(headers))
        return None, {"data": [{"index": 0, "embedding": [0.5, 0.5]}]}

    monkeypatch.setattr(embeddings, "stream_json_async", fake_stream_json_async)

    keyless = OpenAICompatibleEmbedder("http://vllm:8000/v1", "bge-m3", "")
    assert asyncio.run(keyless.embed(["hello"])) == [[0.5, 0.5]]
    assert captured_headers[-1] == {}

    authenticated = OpenAICompatibleEmbedder("http://vllm:8000/v1", "bge-m3", "k-tok")
    assert asyncio.run(authenticated.embed(["hello"])) == [[0.5, 0.5]]
    assert captured_headers[-1] == {"authorization": "Bearer k-tok"}


def test_canonical_embedding_endpoint_key_normalizes_suffixes_and_isolates_origins():
    assert embeddings.canonical_embedding_endpoint_key(
        "http://OLLAMA.:11434/api/embed/", "ollama"
    ) == ("http", "ollama", 11434, "")
    assert embeddings.canonical_embedding_endpoint_key(
        "https://api.openai.com/v1", "openai-compatible"
    ) == embeddings.canonical_embedding_endpoint_key(
        "https://api.openai.com/v1/embeddings", "openai-compatible"
    )
    assert embeddings.canonical_embedding_endpoint_key(
        "https://proxy.example/tenant-a/v1", "openai-compatible"
    ) != embeddings.canonical_embedding_endpoint_key(
        "https://proxy.example/tenant-b/v1", "openai-compatible"
    )
    assert (
        embeddings.canonical_embedding_endpoint_key(
            "https://user:pass@api.openai.com/v1", "openai-compatible"
        )
        is None
    )


def test_embedder_health_unmasks_http_401_404_429_and_redacts_secrets(monkeypatch):
    import httpx
    import respx

    monkeypatch.setattr(embeddings.settings, "embedding_allowed_hosts", "vllm,ollama")

    with respx.mock:
        respx.post("http://vllm:8000/v1/embeddings").mock(
            side_effect=[
                httpx.Response(
                    401,
                    json={
                        "error": {
                            "message": "Invalid key sk-supersecret123456 for Bearer tok-abc"
                        }
                    },
                ),
                httpx.Response(
                    429,
                    json={"error": {"message": "Rate limit exceeded for embeddings"}},
                ),
            ]
        )
        respx.post("http://ollama:11434/api/embed").mock(
            return_value=httpx.Response(
                404,
                json={"error": "model 'missing-embed:latest' not found"},
            )
        )

        auth_embedder = OpenAICompatibleEmbedder(
            "http://vllm:8000/v1", "text-embedding-3-small", "my-custom-key"
        )
        res_401 = asyncio.run(auth_embedder.health())
        assert res_401["ok"] is False
        assert res_401["error"].startswith("HTTP 401: Invalid key [redacted]")
        assert "sk-supersecret123456" not in res_401["error"]
        assert "tok-abc" not in res_401["error"]

        res_429 = asyncio.run(auth_embedder.health())
        assert res_429["ok"] is False
        assert res_429["error"] == "HTTP 429: Rate limit exceeded for embeddings"

        ollama_embedder = embeddings.OllamaEmbedder(
            "http://ollama:11434", "missing-embed:latest"
        )
        res_404 = asyncio.run(ollama_embedder.health())
        assert res_404["ok"] is False
        assert res_404["error"] == "HTTP 404: model 'missing-embed:latest' not found"


def test_discover_embedding_models_pins_public_ip_and_parses_ollama_and_openai(
    monkeypatch,
):
    import socket
    import httpx
    import respx

    public_ip = "93.184.216.34"
    monkeypatch.setattr(embeddings.settings, "embedding_allowed_hosts", "ollama")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, 443))
        ],
    )

    with respx.mock:
        ollama_tags = respx.get("http://ollama:11434/api/tags").mock(
            return_value=httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen3-embedding:0.6b"},
                        {"name": "nomic-embed-text:latest"},
                    ]
                },
            )
        )
        openai_models = respx.get(f"https://{public_ip}/v1/models").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "text-embedding-3-large"},
                        {"id": "text-embedding-3-small"},
                    ]
                },
            )
        )

        discovered_ollama = asyncio.run(
            embeddings.discover_embedding_models(
                backend="ollama",
                url="http://ollama:11434",
            )
        )
        assert [m["id"] for m in discovered_ollama] == [
            "nomic-embed-text:latest",
            "qwen3-embedding:0.6b",
        ]
        assert ollama_tags.call_count == 1

        discovered_openai = asyncio.run(
            embeddings.discover_embedding_models(
                backend="openai-compatible",
                url="https://embeddings.example/v1/embeddings",
                api_key="sk-disc-secret123",
            )
        )
        assert [m["id"] for m in discovered_openai] == [
            "text-embedding-3-large",
            "text-embedding-3-small",
        ]
        assert openai_models.call_count == 1
        sent = openai_models.calls[0].request
        assert sent.url.host == public_ip
        assert sent.headers["host"] == "embeddings.example"
        assert sent.headers["authorization"] == "Bearer sk-disc-secret123"
        assert sent.extensions["sni_hostname"] == "embeddings.example"


@pytest.mark.parametrize(
    ("raw_url", "expected_base"),
    [
        ("http://ollama:11434", "http://ollama:11434"),
        ("http://ollama:11434/", "http://ollama:11434"),
        ("http://ollama:11434/api/embed", "http://ollama:11434"),
        ("http://ollama:11434/api/embed/", "http://ollama:11434"),
        ("http://ollama:11434/api/embeddings", "http://ollama:11434"),
        ("http://ollama:11434/api/tags", "http://ollama:11434"),
        ("http://ollama:11434/v1/embeddings", "http://ollama:11434"),
        ("http://ollama:11434/v1/models", "http://ollama:11434"),
        ("http://ollama:11434/api", "http://ollama:11434"),
        ("http://ollama:11434/v1", "http://ollama:11434"),
        ("http://ollama:11434/v1/", "http://ollama:11434"),
        ("http://ollama:11434/proxy", "http://ollama:11434/proxy"),
        ("http://ollama:11434/proxy/api/embeddings", "http://ollama:11434/proxy"),
        ("http://ollama:11434/proxy/v1/models/", "http://ollama:11434/proxy"),
    ],
)
def test_ollama_discovery_and_embed_health_normalize_all_known_suffixes(
    monkeypatch,
    raw_url: str,
    expected_base: str,
):
    import httpx
    import respx

    monkeypatch.setattr(embeddings.settings, "embedding_allowed_hosts", "ollama")

    with respx.mock:
        tags_route = respx.get(f"{expected_base}/api/tags").mock(
            return_value=httpx.Response(
                200,
                json={"models": [{"name": "qwen3-embedding:0.6b"}]},
            )
        )
        embed_route = respx.post(f"{expected_base}/api/embed").mock(
            return_value=httpx.Response(
                200,
                json={"embeddings": [[0.1, 0.2, 0.3]]},
            )
        )

        discovered = asyncio.run(
            embeddings.discover_embedding_models(backend="ollama", url=raw_url)
        )
        assert [m["id"] for m in discovered] == ["qwen3-embedding:0.6b"]
        assert tags_route.call_count == 1

        health = asyncio.run(
            OllamaEmbedder(raw_url, "qwen3-embedding:0.6b").health()
        )
        assert health["ok"] is True
        assert health["dimensions"] == 3
        assert embed_route.call_count == 1

        discovery_req_url = str(tags_route.calls[0].request.url)
        embed_req_url = str(embed_route.calls[0].request.url)
        assert discovery_req_url.removesuffix("/api/tags") == embed_req_url.removesuffix(
            "/api/embed"
        )


@pytest.mark.parametrize(
    ("raw_url", "expected_base"),
    [
        ("http://vllm:8000", "http://vllm:8000/v1"),
        ("http://vllm:8000/", "http://vllm:8000/v1"),
        ("http://vllm:8000/v1", "http://vllm:8000/v1"),
        ("http://vllm:8000/v1/", "http://vllm:8000/v1"),
        ("http://vllm:8000/v1/embeddings", "http://vllm:8000/v1"),
        ("http://vllm:8000/v1/embeddings/", "http://vllm:8000/v1"),
        ("http://vllm:8000/v1/models", "http://vllm:8000/v1"),
        ("http://vllm:8000/v1/models/", "http://vllm:8000/v1"),
        ("http://vllm:8000/embeddings", "http://vllm:8000"),
        ("http://vllm:8000/embeddings/", "http://vllm:8000"),
        ("http://vllm:8000/models", "http://vllm:8000"),
        ("http://vllm:8000/models/", "http://vllm:8000"),
        ("http://vllm:8000/v2/models", "http://vllm:8000/v2"),
        ("http://vllm:8000/v2/embeddings", "http://vllm:8000/v2"),
        ("http://vllm:8000/proxy", "http://vllm:8000/proxy/v1"),
        ("http://vllm:8000/proxy/v1", "http://vllm:8000/proxy/v1"),
        ("http://vllm:8000/proxy/v1/models", "http://vllm:8000/proxy/v1"),
        ("http://vllm:8000/proxy/v1/embeddings", "http://vllm:8000/proxy/v1"),
        ("http://vllm:8000/proxy/models/", "http://vllm:8000/proxy"),
    ],
)
def test_openai_compatible_discovery_and_embed_health_normalize_all_known_suffixes(
    monkeypatch,
    raw_url: str,
    expected_base: str,
):
    import httpx
    import respx

    monkeypatch.setattr(embeddings.settings, "embedding_allowed_hosts", "vllm")

    with respx.mock:
        models_route = respx.get(f"{expected_base}/models").mock(
            return_value=httpx.Response(
                200,
                json={"data": [{"id": "bge-m3"}]},
            )
        )
        embed_route = respx.post(f"{expected_base}/embeddings").mock(
            return_value=httpx.Response(
                200,
                json={"data": [{"index": 0, "embedding": [0.25, 0.75]}]},
            )
        )

        discovered = asyncio.run(
            embeddings.discover_embedding_models(
                backend="openai-compatible", url=raw_url
            )
        )
        assert [m["id"] for m in discovered] == ["bge-m3"]
        assert models_route.call_count == 1

        health = asyncio.run(
            OpenAICompatibleEmbedder(raw_url, "bge-m3", "").health()
        )
        assert health["ok"] is True
        assert health["dimensions"] == 2
        assert embed_route.call_count == 1

        discovery_req_url = str(models_route.calls[0].request.url)
        embed_req_url = str(embed_route.calls[0].request.url)
        assert discovery_req_url.removesuffix("/models") == embed_req_url.removesuffix(
            "/embeddings"
        )


@pytest.mark.parametrize("backend", ["ollama", "openai-compatible"])
@pytest.mark.parametrize(
    "invalid_url",
    [
        "",
        "   ",
        "http://user:pass@ollama:11434/v1",
        "http://ollama:11434/v1?api_version=1",
        "http://ollama:11434/v1#section",
        "ftp://ollama:11434/v1",
    ],
)
def test_embed_base_and_suffix_rejects_invalid_urls(backend: str, invalid_url: str):
    with pytest.raises(ValueError, match="Service URL must be a plain HTTP\\(S\\) origin"):
        embeddings._embed_base_and_suffix(backend, invalid_url)

    embedder = (
        OllamaEmbedder(invalid_url, "qwen3-embedding:0.6b")
        if backend == "ollama"
        else OpenAICompatibleEmbedder(invalid_url, "bge-m3", "")
    )
    with pytest.raises(ValueError, match="Service URL must be a plain HTTP\\(S\\) origin"):
        asyncio.run(embedder.embed(["probe"]))


def _install_fake_fastembed(
    monkeypatch: pytest.MonkeyPatch,
    *,
    init_delay: float = 0.0,
    embed_delay: float = 0.0,
) -> dict:
    state: dict = {
        "init_calls": [],
        "embed_calls": [],
        "active_inferences": 0,
        "max_active_inferences": 0,
        "state_lock": threading.Lock(),
    }

    class FakeTextEmbedding:
        def __init__(self, *, model_name: str, cache_dir: str, threads: int) -> None:
            if init_delay:
                time.sleep(init_delay)
            with state["state_lock"]:
                state["init_calls"].append(
                    {
                        "model_name": model_name,
                        "cache_dir": cache_dir,
                        "threads": threads,
                    }
                )
            self.model_name = model_name

        def embed(self, texts: list[str]):
            with state["state_lock"]:
                state["active_inferences"] += 1
                state["max_active_inferences"] = max(
                    state["max_active_inferences"], state["active_inferences"]
                )
                state["embed_calls"].append(list(texts))
            try:
                if embed_delay:
                    time.sleep(embed_delay)
                for text in texts:
                    yield np.array([float(len(text)), 1.0], dtype=np.float32)
            finally:
                with state["state_lock"]:
                    state["active_inferences"] -= 1

    fake_module = types.ModuleType("fastembed")
    fake_module.TextEmbedding = FakeTextEmbedding  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", fake_module)
    return state


def _install_fake_sentence_transformers(monkeypatch: pytest.MonkeyPatch) -> dict:
    state: dict = {"init_calls": [], "encode_calls": []}

    class FakeSentenceTransformer:
        def __init__(self, model: str) -> None:
            state["init_calls"].append(model)
            self.model = model

        def encode(self, texts: list[str], normalize_embeddings: bool = True):
            state["encode_calls"].append((list(texts), normalize_embeddings))
            return np.array(
                [[float(len(text)), 1.0] for text in texts],
                dtype=np.float32,
            )

    fake_module = types.ModuleType("sentence_transformers")
    fake_module.SentenceTransformer = FakeSentenceTransformer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)
    return state


def test_fastembed_cache_lazy_loading_and_explicit_threads(monkeypatch):
    state = _install_fake_fastembed(monkeypatch)
    monkeypatch.setattr(settings, "model_cache", "/tmp/bookward-models")
    monkeypatch.setattr(settings, "embedding_threads", 2)

    first = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    second = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")

    assert isinstance(first, FastEmbedder)
    assert first is second
    assert state["init_calls"] == []

    assert asyncio.run(first.embed([])) == []
    assert state["init_calls"] == []

    vectors = asyncio.run(first.embed(["hello"]))
    assert vectors == [[5.0, 1.0]]
    assert state["init_calls"] == [
        {
            "model_name": "BAAI/bge-small-en-v1.5",
            "cache_dir": "/tmp/bookward-models",
            "threads": 2,
        }
    ]

    health = asyncio.run(second.health())
    assert health["ok"] is True
    assert health["dimensions"] == 2
    assert len(state["init_calls"]) == 1


def test_sentence_transformer_cache_and_lazy_loading(monkeypatch):
    state = _install_fake_sentence_transformers(monkeypatch)

    first = get_embedder(
        "sentence-transformers", "sentence-transformers/all-MiniLM-L6-v2"
    )
    second = get_embedder(
        "sentence-transformers", "sentence-transformers/all-MiniLM-L6-v2"
    )

    assert isinstance(first, SentenceTransformerEmbedder)
    assert first is second
    assert state["init_calls"] == []

    assert asyncio.run(first.embed([])) == []
    assert state["init_calls"] == []

    health = asyncio.run(first.health())
    assert health["ok"] is True
    assert state["init_calls"] == ["sentence-transformers/all-MiniLM-L6-v2"]

    vectors = asyncio.run(second.embed(["book"]))
    assert vectors == [[4.0, 1.0]]
    assert len(state["init_calls"]) == 1


def test_concurrent_local_embedder_cold_start_and_serialized_inference(monkeypatch):
    state = _install_fake_fastembed(
        monkeypatch,
        init_delay=0.04,
        embed_delay=0.03,
    )

    async def _run() -> tuple[list[FastEmbedder], list[list[list[float]]], int]:
        stop = asyncio.Event()
        ticks = 0

        async def _heartbeat() -> None:
            nonlocal ticks
            while not stop.is_set():
                ticks += 1
                await asyncio.sleep(0.005)

        async def _worker(index: int) -> tuple[FastEmbedder, list[list[float]]]:
            embedder = await asyncio.to_thread(
                get_embedder, "fastembed", "BAAI/bge-small-en-v1.5"
            )
            vectors = await embedder.embed([f"item-{index}"])
            return embedder, vectors

        heartbeat_task = asyncio.create_task(_heartbeat())
        try:
            results = await asyncio.gather(*(_worker(idx) for idx in range(4)))
        finally:
            stop.set()
            await heartbeat_task

        return (
            [item[0] for item in results],
            [item[1] for item in results],
            ticks,
        )

    embedders, vectors, ticks = asyncio.run(_run())
    assert len({id(item) for item in embedders}) == 1
    assert len(state["init_calls"]) == 1
    assert state["max_active_inferences"] == 1
    assert len(vectors) == 4
    assert ticks >= 2


def test_local_embedder_lru_eviction_and_cache_key_isolation(monkeypatch):
    _install_fake_fastembed(monkeypatch)
    monkeypatch.setattr(settings, "local_embedder_cache_size", 1)

    model_a = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    model_b = get_embedder("fastembed", "BAAI/bge-base-en-v1.5")
    assert model_a is not model_b
    assert get_embedder("fastembed", "BAAI/bge-small-en-v1.5") is not model_a

    clear_local_embedder_cache()
    monkeypatch.setattr(settings, "local_embedder_cache_size", 2)

    cached_a = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    cached_b = get_embedder("fastembed", "BAAI/bge-base-en-v1.5")
    assert get_embedder("fastembed", "BAAI/bge-small-en-v1.5") is cached_a
    cached_c = get_embedder("fastembed", "BAAI/bge-large-en-v1.5")

    assert get_embedder("fastembed", "BAAI/bge-small-en-v1.5") is cached_a
    assert get_embedder("fastembed", "BAAI/bge-large-en-v1.5") is cached_c
    assert get_embedder("fastembed", "BAAI/bge-base-en-v1.5") is not cached_b

    clear_local_embedder_cache()
    monkeypatch.setattr(settings, "local_embedder_cache_size", 1)
    monkeypatch.setattr(settings, "embedding_threads", 1)
    monkeypatch.setattr(settings, "model_cache", "/tmp/cache-a")

    with_cache_a = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    monkeypatch.setattr(settings, "model_cache", "/tmp/cache-b")
    with_cache_b = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    assert with_cache_b is not with_cache_a

    monkeypatch.setattr(settings, "embedding_threads", 3)
    with_threads_3 = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    assert with_threads_3 is not with_cache_b
    assert isinstance(with_threads_3, FastEmbedder)
    assert with_threads_3.threads == 3
    assert with_threads_3.cache_dir == "/tmp/cache-b"


def test_non_ml_embedders_remain_uncached():
    local_a = get_embedder("local", "hashing-768")
    local_b = get_embedder("local", "hashing-768")
    assert isinstance(local_a, LocalHashingEmbedder)
    assert local_a is not local_b

    ollama_a = get_embedder("ollama", "qwen3-embedding:0.6b", "http://ollama:11434")
    ollama_b = get_embedder("ollama", "qwen3-embedding:0.6b", "http://ollama:11434")
    assert isinstance(ollama_a, OllamaEmbedder)
    assert ollama_a is not ollama_b

    openai_a = get_embedder(
        "openai-compatible", "bge-m3", "http://vllm:8000", "key-a"
    )
    openai_b = get_embedder(
        "openai-compatible", "bge-m3", "http://vllm:8000", "key-a"
    )
    assert isinstance(openai_a, OpenAICompatibleEmbedder)
    assert openai_a is not openai_b


def test_local_embedder_runtime_zero_settings_clamp_to_one(monkeypatch):
    state = _install_fake_fastembed(monkeypatch)
    monkeypatch.setattr(settings, "embedding_threads", 0)
    monkeypatch.setattr(settings, "local_embedder_cache_size", 0)

    first = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    second = get_embedder("fastembed", "BAAI/bge-small-en-v1.5")
    assert first is second
    assert isinstance(first, FastEmbedder)
    assert first.threads == 1

    asyncio.run(first.embed(["clamp-check"]))
    assert state["init_calls"][0]["threads"] == 1

    other = get_embedder("fastembed", "BAAI/bge-base-en-v1.5")
    assert other is not first
    assert get_embedder("fastembed", "BAAI/bge-small-en-v1.5") is not first


def test_embedding_job_failure_persists_sanitized_status_backoff_and_clears_on_success(
    tmp_path, monkeypatch
):
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient

    from afterword_engine import main as main_module
    from afterword_engine import profiles
    from afterword_engine.database import initialize, private_settings, transaction, upsert_settings
    from afterword_engine.tenancy import profile_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "service_secret", "test-service-secret")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("embed-admin", "test-passphrase-123456")
    session_id, _ = profiles.create_session(admin["id"])
    headers = {
        "x-bookward-service": "test-service-secret",
        "x-bookward-session": session_id,
    }

    secret_key = "sk-live-secret-embed-key-987654321"
    with profile_scope(admin["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            upsert_settings(
                {
                    "embedding_backend": "openai-compatible",
                    "embedding_model": "text-embedding-3-small",
                    "embedding_url": "http://vllm:8000/v1",
                    "embedding_api_key": secret_key,
                },
                connection=con,
            )

        async def fail_score(*_args, **_kwargs):
            raise RuntimeError(
                f"Connection failed with key {secret_key} and Bearer sk-extra-token-1234567890"
            )

        monkeypatch.setattr(main_module, "score_all", fail_score)

        # 1. score job failure persists sanitized error and 10m initial backoff
        with pytest.raises(RuntimeError, match="Connection failed"):
            asyncio.run(main_module.handle_job("score"))

        stored = private_settings()
        assert stored["embedding_last_status"] == "failed"
        assert stored["embedding_last_failed_job_kind"] == "score"
        assert stored["embedding_failure_count"] == "1"
        assert secret_key not in stored["embedding_last_error"]
        assert "sk-extra-token-1234567890" not in stored["embedding_last_error"]
        assert "[redacted]" in stored["embedding_last_error"]
        attempt_1 = datetime.fromisoformat(stored["embedding_last_attempt_at"])
        retry_1 = datetime.fromisoformat(stored["embedding_next_retry_at"])
        assert retry_1 - attempt_1 == timedelta(minutes=10)

        # 2. _score_all_for_current_settings failure increments count and doubles backoff to 20m
        with pytest.raises(RuntimeError, match="Connection failed"):
            asyncio.run(main_module._score_all_for_current_settings())

        stored = private_settings()
        assert stored["embedding_failure_count"] == "2"
        attempt_2 = datetime.fromisoformat(stored["embedding_last_attempt_at"])
        retry_2 = datetime.fromisoformat(stored["embedding_next_retry_at"])
        assert retry_2 - attempt_2 == timedelta(minutes=20)

        # 3. rebuild_embeddings failure increments count to 3 (40m) and records rebuild_embeddings kind
        async def fail_rebuild(*_args, **_kwargs):
            raise RuntimeError("Could not connect to http://vllm:8000/v1")

        monkeypatch.setattr(main_module, "rebuild_all_embeddings", fail_rebuild)
        with pytest.raises(RuntimeError, match="Could not connect"):
            asyncio.run(main_module.handle_job("rebuild_embeddings"))

        stored = private_settings()
        assert stored["embedding_failure_count"] == "3"
        assert stored["embedding_last_failed_job_kind"] == "rebuild_embeddings"
        attempt_3 = datetime.fromisoformat(stored["embedding_last_attempt_at"])
        retry_3 = datetime.fromisoformat(stored["embedding_next_retry_at"])
        assert retry_3 - attempt_3 == timedelta(minutes=40)

        # Verify bounded exponential backoff cap at 6 hours
        assert main_module._embedding_retry_backoff_seconds(1) == 600
        assert main_module._embedding_retry_backoff_seconds(2) == 1200
        assert main_module._embedding_retry_backoff_seconds(6) == 19200
        assert main_module._embedding_retry_backoff_seconds(7) == 21600
        assert main_module._embedding_retry_backoff_seconds(25) == 21600

        # 4. GET /api/settings exposes all embedding status fields
        with TestClient(main_module.app) as client:
            resp = client.get("/api/settings", headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["embedding_last_status"] == "failed"
            assert data["embedding_failure_count"] == 3
            assert data["embedding_last_failed_job_kind"] == "rebuild_embeddings"
            assert data["embedding_last_attempt_at"]
            assert data["embedding_next_retry_at"]
            assert "Could not connect" in data["embedding_last_error"]

        # 5. Success clears failure fields and sets ok + last_success_at
        async def ok_score(*_args, **_kwargs):
            return 5

        monkeypatch.setattr(main_module, "score_all", ok_score)
        result = asyncio.run(main_module.handle_job("score"))
        assert result["scored"] == 5

        stored_ok = private_settings()
        assert stored_ok["embedding_last_status"] == "ok"
        assert stored_ok["embedding_last_success_at"]
        assert stored_ok["embedding_last_error"] == ""
        assert stored_ok["embedding_failure_count"] == ""
        assert stored_ok["embedding_next_retry_at"] == ""
        assert stored_ok["embedding_last_failed_job_kind"] == ""
        assert datetime.fromisoformat(stored_ok["embedding_last_success_at"]).tzinfo == UTC


@pytest.mark.parametrize("change_mode", ["target", "api_key"])
def test_embedding_failure_is_suppressed_when_target_or_key_changes_mid_flight(
    tmp_path, monkeypatch, change_mode
):
    from afterword_engine import main as main_module
    from afterword_engine import profiles
    from afterword_engine.database import initialize, private_settings, transaction, upsert_settings
    from afterword_engine.tenancy import profile_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("embed-fence-admin", "test-passphrase-123456")

    with profile_scope(admin["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            upsert_settings(
                {
                    "embedding_backend": "openai-compatible",
                    "embedding_model": "text-embedding-3-small",
                    "embedding_url": "http://vllm:8000/v1",
                    "embedding_api_key": "initial-key-value",
                },
                connection=con,
            )

        async def fail_after_change(*_args, **_kwargs):
            with transaction() as con:
                if change_mode == "target":
                    upsert_settings(
                        {
                            "embedding_backend": "local",
                            "embedding_model": "hashing-768",
                            "embedding_url": "",
                        },
                        connection=con,
                    )
                else:
                    upsert_settings(
                        {"embedding_api_key": "rotated-key-value"},
                        connection=con,
                    )
            raise RuntimeError("stale provider error")

        monkeypatch.setattr(main_module, "score_all", fail_after_change)
        with pytest.raises(RuntimeError, match="stale provider error"):
            asyncio.run(main_module.handle_job("score"))

        stored = private_settings()
        assert stored.get("embedding_last_status", "") == ""
        assert stored.get("embedding_last_error", "") == ""
        assert stored.get("embedding_failure_count", "") == ""


def test_put_settings_clears_embedding_failure_status_and_returns_cleared_fields(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from afterword_engine import main as main_module
    from afterword_engine import profiles
    from afterword_engine.database import initialize, transaction, upsert_settings
    from afterword_engine.tenancy import profile_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "service_secret", "test-service-secret")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("embed-put-admin", "test-passphrase-123456")
    session_id, _ = profiles.create_session(admin["id"])
    headers = {
        "x-bookward-service": "test-service-secret",
        "x-bookward-session": session_id,
    }

    with profile_scope(admin["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            upsert_settings(
                {
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama:11434",
                    "embedding_last_status": "failed",
                    "embedding_last_attempt_at": "2026-12-29T11:42:10+00:00",
                    "embedding_last_error": "Could not connect to http://ollama:11434",
                    "embedding_failure_count": "2",
                    "embedding_next_retry_at": "2026-12-29T12:02:10+00:00",
                    "embedding_last_failed_job_kind": "score",
                },
                connection=con,
            )

        with TestClient(main_module.app) as client:
            updated = client.put(
                "/api/settings",
                headers=headers,
                json={
                    "embedding_backend": "local",
                    "embedding_model": "hashing-768",
                    "embedding_url": "",
                },
            )
            assert updated.status_code == 200
            put_settings = updated.json()["settings"]
            assert put_settings["embedding_last_status"] == ""
            assert put_settings["embedding_last_error"] == ""
            assert put_settings["embedding_failure_count"] == 0
            assert put_settings["embedding_next_retry_at"] == ""
            assert put_settings["embedding_last_failed_job_kind"] == ""

            fetched = client.get("/api/settings", headers=headers).json()
            assert fetched["embedding_last_status"] == ""
            assert fetched["embedding_last_error"] == ""
            assert fetched["embedding_failure_count"] == 0
            assert fetched["embedding_next_retry_at"] == ""
            assert fetched["embedding_last_failed_job_kind"] == ""



def _failed_embedding_profile(tmp_path, monkeypatch):
    from afterword_engine import profiles
    from afterword_engine.database import initialize, transaction, upsert_settings
    from afterword_engine.tenancy import profile_scope

    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "service_secret", "test-service-secret")
    monkeypatch.delenv("AFTERWORD_SECRET_KEY", raising=False)
    profiles.initialize_auth()
    admin = profiles.create_first_admin("embed-cap-admin", "test-passphrase-123456")
    session_id, _ = profiles.create_session(admin["id"])
    headers = {
        "x-bookward-service": "test-service-secret",
        "x-bookward-session": session_id,
    }
    with profile_scope(admin["profile_id"]):
        initialize(seed_demo=False)
        with transaction() as con:
            upsert_settings(
                {
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama:11434",
                    "embedding_last_status": "failed",
                    "embedding_last_error": "Request failed",
                    "embedding_failure_count": "2",
                    "embedding_last_failed_job_kind": "score",
                },
                connection=con,
            )
    return admin, headers


def test_embedding_automatic_retries_stop_after_limit(tmp_path, monkeypatch):
    from afterword_engine import main as main_module
    from afterword_engine.database import private_settings
    from afterword_engine.tenancy import profile_scope

    admin, _ = _failed_embedding_profile(tmp_path, monkeypatch)
    with profile_scope(admin["profile_id"]):
        fence = main_module.embedding_target_fence_from_settings(private_settings())
        for _ in range(getattr(main_module, "EMBEDDING_MAX_AUTO_RETRIES", 30)):
            main_module._record_embedding_failure(fence, job_kind="score", error="boom")
        stored = private_settings()
        assert stored["embedding_last_status"] == "failed"
        assert stored["embedding_next_retry_at"] == ""


def test_put_settings_without_changes_keeps_embedding_failure(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from afterword_engine import main as main_module
    from afterword_engine.database import private_settings
    from afterword_engine.tenancy import profile_scope

    admin, headers = _failed_embedding_profile(tmp_path, monkeypatch)
    with profile_scope(admin["profile_id"]):
        with TestClient(main_module.app) as client:
            response = client.put(
                "/api/settings",
                headers=headers,
                json={
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama:11434",
                    "embedding_api_key": "",
                },
            )
        assert response.status_code == 200, response.text
        assert private_settings()["embedding_last_status"] == "failed"


def test_put_settings_with_new_key_reruns_the_failed_embedding_job(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from afterword_engine import main as main_module
    from afterword_engine.database import private_settings, rows
    from afterword_engine.tenancy import profile_scope

    admin, headers = _failed_embedding_profile(tmp_path, monkeypatch)

    class HealthyEmbedder:
        model = "qwen3-embedding:0.6b"

        async def health(self):
            return {"ok": True, "model": self.model}

    monkeypatch.setattr(main_module, "get_embedder", lambda *a, **k: HealthyEmbedder())
    with profile_scope(admin["profile_id"]):
        with TestClient(main_module.app) as client:
            response = client.put(
                "/api/settings",
                headers=headers,
                json={
                    "embedding_backend": "ollama",
                    "embedding_model": "qwen3-embedding:0.6b",
                    "embedding_url": "http://ollama:11434",
                    "embedding_api_key": "replacement-key",
                },
            )
        assert response.status_code == 200, response.text
        assert private_settings()["embedding_last_status"] == ""
        assert [r["kind"] for r in rows("SELECT kind FROM jobs WHERE status='queued'")] == ["score"]
