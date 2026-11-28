import { describe, expect, it } from "vitest";
import {
  EMBEDDING_DEFAULT_MODELS,
  embeddingModelPlaceholder,
  resolveEmbeddingModel,
  transitionEmbeddingProviderModel,
} from "./embedding-settings";

describe("embedding-settings helpers", () => {
  it("resolves built-in provider defaults when model is blank or local sentinel", () => {
    expect(resolveEmbeddingModel("local", "")).toBe("hashing-768");
    expect(resolveEmbeddingModel("local", "custom-model")).toBe("hashing-768");
    expect(resolveEmbeddingModel("ollama", "")).toBe("qwen3-embedding:0.6b");
    expect(resolveEmbeddingModel("ollama", "hashing-768")).toBe(
      "qwen3-embedding:0.6b",
    );
    expect(resolveEmbeddingModel("fastembed", "")).toBe(
      "BAAI/bge-small-en-v1.5",
    );
    expect(resolveEmbeddingModel("fastembed", "hashing-768")).toBe(
      "BAAI/bge-small-en-v1.5",
    );
    expect(resolveEmbeddingModel("openai-compatible", "")).toBe("");
    expect(resolveEmbeddingModel("openai-compatible", "hashing-768")).toBe("");
    expect(
      resolveEmbeddingModel("openai-compatible", "text-embedding-3-small"),
    ).toBe("text-embedding-3-small");
  });

  it("provides provider-appropriate model placeholders", () => {
    expect(embeddingModelPlaceholder("local")).toBe("hashing-768");
    expect(embeddingModelPlaceholder("fastembed")).toBe(
      "BAAI/bge-small-en-v1.5",
    );
    expect(embeddingModelPlaceholder("ollama")).toBe("qwen3-embedding:0.6b");
    expect(embeddingModelPlaceholder("openai-compatible")).toBe(
      "text-embedding-3-small",
    );
  });

  it("resets untouched default models across built-in providers and clears local sentinel on openai-compatible", () => {
    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "local",
        nextBackend: "ollama",
        currentModel: EMBEDDING_DEFAULT_MODELS.local,
        modelTouched: false,
      }),
    ).toBe("qwen3-embedding:0.6b");

    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "ollama",
        nextBackend: "fastembed",
        currentModel: EMBEDDING_DEFAULT_MODELS.ollama,
        modelTouched: false,
      }),
    ).toBe("BAAI/bge-small-en-v1.5");

    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "local",
        nextBackend: "openai-compatible",
        currentModel: "hashing-768",
        modelTouched: false,
      }),
    ).toBe("");

    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "ollama",
        nextBackend: "openai-compatible",
        currentModel: "qwen3-embedding:0.6b",
        modelTouched: false,
      }),
    ).toBe("");

    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "fastembed",
        nextBackend: "local",
        currentModel: "BAAI/bge-small-en-v1.5",
        modelTouched: false,
      }),
    ).toBe("hashing-768");
  });

  it("preserves custom typed models when switching non-local providers except sentinel hashing-768", () => {
    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "ollama",
        nextBackend: "openai-compatible",
        currentModel: "nomic-embed-text",
        modelTouched: true,
      }),
    ).toBe("nomic-embed-text");

    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "openai-compatible",
        nextBackend: "ollama",
        currentModel: "custom-embed-v2",
        modelTouched: true,
      }),
    ).toBe("custom-embed-v2");

    expect(
      transitionEmbeddingProviderModel({
        previousBackend: "local",
        nextBackend: "openai-compatible",
        currentModel: "hashing-768",
        modelTouched: true,
      }),
    ).toBe("");
  });
});
