import {
  canonicalizeEndpointKey,
  isLocalOrPrivateHostname,
  parseNormalizedChoice,
} from "./provider-endpoint.js";

export const LLM_RERANK_MODES = ["cloud", "ollama", "openai-compatible"] as const;

export type LlmRerankMode = (typeof LLM_RERANK_MODES)[number];

export const INVALID_LLM_RERANK_MODE_MESSAGE = "Choose a valid LLM reranker mode.";

const LLM_RERANK_MODE_SET: ReadonlySet<string> = new Set(LLM_RERANK_MODES);

export function parseLlmRerankMode(
  value: unknown,
  fallback?: LlmRerankMode,
): LlmRerankMode | null {
  return parseNormalizedChoice<LlmRerankMode>(
    value,
    LLM_RERANK_MODE_SET,
    fallback,
  );
}

const OLLAMA_KNOWN_SUFFIXES = [
  "/api/chat",
  "/api/tags",
  "/api/generate",
  "/v1/chat/completions",
  "/v1/models",
  "/api",
  "/v1",
] as const;

const LLM_LOCAL_DOMAIN_SUFFIXES = [".localhost", ".local"] as const;

const LLM_COMPLETION_APPEND_RULE = {
  suffixes: ["/v1", "/openai"],
  append: "/chat/completions",
} as const;

export function normalizedLlmEndpointKey(
  raw: string,
  mode: LlmRerankMode,
): string | null {
  if (mode === "ollama") {
    return canonicalizeEndpointKey(raw, {
      allowQuery: false,
      stripSuffixes: OLLAMA_KNOWN_SUFFIXES,
    });
  }
  return canonicalizeEndpointKey(raw, {
    allowQuery: true,
    rejectUnsafeQuery: true,
    defaultPath: "/v1/chat/completions",
    appendPathWhenEndsWith: LLM_COMPLETION_APPEND_RULE,
  });
}

export function isLocalOrPrivateLlmHostname(rawHost: string): boolean {
  return isLocalOrPrivateHostname(rawHost, {
    localDomainSuffixes: LLM_LOCAL_DOMAIN_SUFFIXES,
  });
}

export interface LlmRerankOfflineCompatibility {
  offlineCompatible: boolean;
  reason:
    | "local_or_private_target"
    | "cloud_mode_local_target"
    | "cloud_mode_requires_internet"
    | "public_internet_target"
    | "missing_api_url"
    | "invalid_api_url";
  warningMessage: string | null;
}

export function checkLlmRerankOfflineCompatibility(options: {
  mode: LlmRerankMode;
  apiUrl: string;
}): LlmRerankOfflineCompatibility {
  const { mode } = options;
  const effectiveUrl =
    options.apiUrl.trim() || (mode === "ollama" ? "http://ollama:11434" : "");
  if (!effectiveUrl) {
    return {
      offlineCompatible: false,
      reason:
        mode === "cloud" ? "cloud_mode_requires_internet" : "missing_api_url",
      warningMessage: null,
    };
  }
  if (!normalizedLlmEndpointKey(effectiveUrl, mode)) {
    try {
      const parsed = new URL(effectiveUrl);
      const scheme = parsed.protocol.toLowerCase();
      const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
      if (
        mode === "cloud" &&
        host &&
        (scheme === "http:" || isLocalOrPrivateLlmHostname(host))
      ) {
        return {
          offlineCompatible: false,
          reason: "cloud_mode_local_target",
          warningMessage:
            "Cloud catalog mode uses models.dev metadata and requires public HTTPS endpoints. Switch Provider mode to Ollama or OpenAI-compatible for local or offline servers.",
        };
      }
    } catch {
      // Fall through to invalid_api_url.
    }
    return {
      offlineCompatible: false,
      reason: "invalid_api_url",
      warningMessage: null,
    };
  }
  const parsed = new URL(effectiveUrl);
  const scheme = parsed.protocol.toLowerCase();
  const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
  const localOrPrivate = isLocalOrPrivateLlmHostname(host);
  if (mode === "cloud") {
    if (scheme === "http:" || localOrPrivate) {
      return {
        offlineCompatible: false,
        reason: "cloud_mode_local_target",
        warningMessage:
          "Cloud catalog mode uses models.dev metadata and requires public HTTPS endpoints. Switch Provider mode to Ollama or OpenAI-compatible for local or offline servers.",
      };
    }
    return {
      offlineCompatible: false,
      reason: "cloud_mode_requires_internet",
      warningMessage: null,
    };
  }
  if (localOrPrivate) {
    return {
      offlineCompatible: true,
      reason: "local_or_private_target",
      warningMessage: null,
    };
  }
  return {
    offlineCompatible: false,
    reason: "public_internet_target",
    warningMessage: null,
  };
}
