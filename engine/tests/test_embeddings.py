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


@pytest.mark.parametrize("invalid_model", ["", "   ", "hashing-768"])
def test_get_embedder_rejects_blank_or_local_sentinel_on_openai_compatible(
    invalid_model,
):
    with pytest.raises(ValueError, match="explicit model name"):
        get_embedder(
            backend="openai-compatible",
            model=invalid_model,
            url="http://127.0.0.1:8080/v1",
        )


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
