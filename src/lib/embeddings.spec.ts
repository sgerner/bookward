import { describe, expect, it } from "vitest";
import {
  checkEmbeddingHostGuidance,
  FASTEMBED_MODEL_PRESETS,
  isInProcessEmbeddingBackend,
  isLocalOrPrivateEmbeddingHostname,
  normalizedEmbeddingEndpointKey,
  parseEmbeddingBackend,
} from "./embeddings.js";

describe("embeddings helpers", () => {
  it("parses supported embedding backends and identifies in-process modes", () => {
    expect(parseEmbeddingBackend("local")).toBe("local");
    expect(parseEmbeddingBackend(" FastEmbed ")).toBe("fastembed");
    expect(parseEmbeddingBackend("OLLAMA")).toBe("ollama");
    expect(parseEmbeddingBackend("openai-compatible")).toBe(
      "openai-compatible",
    );
    expect(parseEmbeddingBackend("", "ollama")).toBe("ollama");
    expect(parseEmbeddingBackend("bogus")).toBeNull();

    expect(isInProcessEmbeddingBackend("local")).toBe(true);
    expect(isInProcessEmbeddingBackend("fastembed")).toBe(true);
    expect(isInProcessEmbeddingBackend("ollama")).toBe(false);
    expect(isInProcessEmbeddingBackend("openai-compatible")).toBe(false);
    expect(FASTEMBED_MODEL_PRESETS.map((p) => p.id)).toContain(
      "BAAI/bge-small-en-v1.5",
    );
  });

  it("normalizes canonical embedding endpoint keys and isolates changed origins or tenant paths", () => {
    expect(
      normalizedEmbeddingEndpointKey("http://ollama:11434", "ollama"),
    ).toBe("http://ollama:11434");
    expect(
      normalizedEmbeddingEndpointKey("http://OLLAMA.:11434/api/embed/", "ollama"),
    ).toBe("http://ollama:11434");
    expect(
      normalizedEmbeddingEndpointKey("https://api.openai.com/v1", "openai-compatible"),
    ).toBe("https://api.openai.com:443");
    expect(
      normalizedEmbeddingEndpointKey(
        "https://api.openai.com/v1/embeddings",
        "openai-compatible",
      ),
    ).toBe("https://api.openai.com:443");
    expect(
      normalizedEmbeddingEndpointKey(
        "https://proxy.example/tenant-a/v1/embeddings",
        "openai-compatible",
      ),
    ).not.toBe(
      normalizedEmbeddingEndpointKey(
        "https://proxy.example/tenant-b/v1/embeddings",
        "openai-compatible",
      ),
    );
    expect(
      normalizedEmbeddingEndpointKey(
        "https://user:pass@api.openai.com/v1",
        "openai-compatible",
      ),
    ).toBeNull();
    expect(
      normalizedEmbeddingEndpointKey(
        "https://api.openai.com/v1?x=1",
        "openai-compatible",
      ),
    ).toBeNull();
  });

  it("warns on unallowlisted private, loopback, and container hosts while allowing default ollama and public hosts", () => {
    expect(isLocalOrPrivateEmbeddingHostname("localhost")).toBe(true);
    expect(isLocalOrPrivateEmbeddingHostname("127.0.0.1")).toBe(true);
    expect(isLocalOrPrivateEmbeddingHostname("192.168.1.42")).toBe(true);
    expect(isLocalOrPrivateEmbeddingHostname("host.docker.internal")).toBe(true);
    expect(isLocalOrPrivateEmbeddingHostname("vllm")).toBe(true);
    expect(isLocalOrPrivateEmbeddingHostname("api.openai.com")).toBe(false);

    expect(
      checkEmbeddingHostGuidance({
        backend: "local",
        url: "http://127.0.0.1:11434",
      }).warningMessage,
    ).toBeNull();
    expect(
      checkEmbeddingHostGuidance({
        backend: "fastembed",
        url: "http://localhost:8000",
      }).warningMessage,
    ).toBeNull();
    expect(
      checkEmbeddingHostGuidance({
        backend: "ollama",
        url: "http://ollama:11434",
      }).warningMessage,
    ).toBeNull();
    expect(
      checkEmbeddingHostGuidance({
        backend: "openai-compatible",
        url: "https://api.openai.com/v1",
      }).warningMessage,
    ).toBeNull();

    for (const url of [
      "http://localhost:11434",
      "http://127.0.0.1:11434",
      "http://host.docker.internal:11434",
      "http://192.168.1.10:8000/v1",
      "http://vllm:8000/v1",
    ]) {
      const guidance = checkEmbeddingHostGuidance({
        backend: "openai-compatible",
        url,
      });
      expect(guidance.reason).toBe("unallowlisted_local_or_private_host");
      expect(guidance.warningMessage).toContain(
        "AFTERWORD_EMBEDDING_ALLOWED_HOSTS",
      );
    }
  });
});
