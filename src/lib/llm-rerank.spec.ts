import { describe, expect, it } from "vitest";
import { pairwiseSettingsIssue } from "./llm-rerank-ui.js";
import {
  checkLlmRerankOfflineCompatibility,
  isLocalOrPrivateLlmHostname,
  normalizedLlmEndpointKey,
  parseLlmRerankMode,
} from "./llm-rerank.js";

describe("llm-rerank helpers", () => {
  it("identifies visible pairwise configuration problems without assuming server allowlists", () => {
    const local = { mode: "ollama", model: "qwen:7b", hasApiKey: false, apiUrl: "http://ollama:11434" };
    expect(pairwiseSettingsIssue(local)).toBeNull();
    expect(pairwiseSettingsIssue({ ...local, mode: "cloud" })).toContain("Ollama");
    expect(pairwiseSettingsIssue({ ...local, hasApiKey: true })).toContain("API key");
    expect(pairwiseSettingsIssue({ ...local, model: "  QWEN:CLOUD  " })).toContain("cloud model");
    expect(pairwiseSettingsIssue({ ...local, model: "model-cloud" })).toContain("cloud model");
    expect(pairwiseSettingsIssue({ ...local, model: " " })).toContain("local model");
    expect(pairwiseSettingsIssue({ ...local, apiUrl: "https://example.com" })).toContain("local Ollama endpoint");
    expect(pairwiseSettingsIssue({ ...local, apiUrl: "not a URL" })).toContain("valid local");
    expect(pairwiseSettingsIssue({ ...local, apiUrl: "http://llm.internal" })).toBeNull();
  });
  it("parses valid modes and rejects unknown mode values", () => {
    expect(parseLlmRerankMode("ollama")).toBe("ollama");
    expect(parseLlmRerankMode("  OpenAI-Compatible ")).toBe("openai-compatible");
    expect(parseLlmRerankMode("CLOUD")).toBe("cloud");
    expect(parseLlmRerankMode("", "cloud")).toBe("cloud");
    expect(parseLlmRerankMode(undefined, "ollama")).toBe("ollama");
    expect(parseLlmRerankMode("anthropic-native", "cloud")).toBeNull();
    expect(parseLlmRerankMode(42, "cloud")).toBeNull();
  });

  it("canonicalizes endpoints per provider mode and preserves safe query strings", () => {
    expect(normalizedLlmEndpointKey("http://OLLAMA.:11434/api/chat", "ollama")).toBe(
      "http://ollama:11434",
    );
    expect(normalizedLlmEndpointKey("http://ollama:11434/proxy/v1", "ollama")).toBe(
      "http://ollama:11434/proxy",
    );
    expect(normalizedLlmEndpointKey("http://ollama:11434?foo=1", "ollama")).toBeNull();

    expect(normalizedLlmEndpointKey("http://vllm:8000", "openai-compatible")).toBe(
      "http://vllm:8000/v1/chat/completions",
    );
    expect(
      normalizedLlmEndpointKey("https://api.openai.com:443/v1", "openai-compatible"),
    ).toBe("https://api.openai.com:443/v1/chat/completions");
    expect(
      normalizedLlmEndpointKey(
        "https://my-resource.openai.azure.com/openai/deployments/gpt-4o/chat/completions?api-version=2024-10-21",
        "openai-compatible",
      ),
    ).toBe(
      "https://my-resource.openai.azure.com:443/openai/deployments/gpt-4o/chat/completions?api-version=2024-10-21",
    );
    expect(
      normalizedLlmEndpointKey(
        "http://vllm:8000/v1?redirect=http://127.0.0.1",
        "openai-compatible",
      ),
    ).toBeNull();
    expect(
      normalizedLlmEndpointKey("http://vllm:8000/../admin", "openai-compatible"),
    ).toBeNull();
  });

  it("classifies local/private hostnames and evaluates offline compatibility", () => {
    expect(isLocalOrPrivateLlmHostname("ollama")).toBe(true);
    expect(isLocalOrPrivateLlmHostname("localhost")).toBe(true);
    expect(isLocalOrPrivateLlmHostname("127.0.0.1")).toBe(true);
    expect(isLocalOrPrivateLlmHostname("192.168.1.20")).toBe(true);
    expect(isLocalOrPrivateLlmHostname("[::1]")).toBe(true);
    expect(isLocalOrPrivateLlmHostname("api.openai.com")).toBe(false);

    expect(
      checkLlmRerankOfflineCompatibility({ mode: "ollama", apiUrl: "" }),
    ).toEqual({
      offlineCompatible: true,
      reason: "local_or_private_target",
      warningMessage: null,
    });

    expect(
      checkLlmRerankOfflineCompatibility({
        mode: "openai-compatible",
        apiUrl: "http://vllm:8000/v1",
      }),
    ).toEqual({
      offlineCompatible: true,
      reason: "local_or_private_target",
      warningMessage: null,
    });

    expect(
      checkLlmRerankOfflineCompatibility({
        mode: "openai-compatible",
        apiUrl: "https://api.openai.com/v1",
      }),
    ).toEqual({
      offlineCompatible: false,
      reason: "public_internet_target",
      warningMessage: null,
    });

    const cloudLocal = checkLlmRerankOfflineCompatibility({
      mode: "cloud",
      apiUrl: "http://ollama:11434/v1",
    });
    expect(cloudLocal.offlineCompatible).toBe(false);
    expect(cloudLocal.reason).toBe("cloud_mode_local_target");
    expect(cloudLocal.warningMessage).toContain("Ollama or OpenAI-compatible");
  });
});
