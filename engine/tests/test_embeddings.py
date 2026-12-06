import asyncio

import pytest

from afterword_engine import embeddings
from afterword_engine.config import settings
from afterword_engine.embeddings import (
    OpenAICompatibleEmbedder,
    _ordered_openai_embeddings,
    get_embedder,
    resolve_embedding_target,
)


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
