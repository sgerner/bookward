export const LLM_RERANK_MODES = ["cloud", "ollama", "openai-compatible"] as const;

export type LlmRerankMode = (typeof LLM_RERANK_MODES)[number];

export const INVALID_LLM_RERANK_MODE_MESSAGE = "Choose a valid LLM reranker mode.";

const LLM_RERANK_MODE_SET: ReadonlySet<string> = new Set(LLM_RERANK_MODES);

export function parseLlmRerankMode(
  value: unknown,
  fallback?: LlmRerankMode,
): LlmRerankMode | null {
  if (value === undefined || value === null) {
    return fallback ?? null;
  }
  if (typeof value !== "string") {
    return null;
  }
  const normalized = value.trim().toLowerCase();
  if (!normalized) {
    return fallback ?? null;
  }
  return LLM_RERANK_MODE_SET.has(normalized)
    ? (normalized as LlmRerankMode)
    : null;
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

function hasUnsafeQueryValue(search: string): boolean {
  const lowered = search.toLowerCase();
  if (
    lowered.includes("://") ||
    lowered.includes("%2f") ||
    lowered.includes("%5c") ||
    lowered.includes("\\")
  ) {
    return true;
  }
  for (let i = 0; i < search.length; i += 1) {
    const code = search.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) {
      return true;
    }
  }
  return false;
}

export function normalizedLlmEndpointKey(
  raw: string,
  mode: LlmRerankMode,
): string | null {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.includes("\\")) return null;
  const schemeEnd = trimmed.indexOf("://");
  if (schemeEnd <= 0) return null;
  const afterScheme = trimmed.slice(schemeEnd + 3);
  const pathStart = afterScheme.indexOf("/");
  const queryOrHashStart = afterScheme.search(/[?#]/);
  if (
    pathStart !== -1 &&
    (queryOrHashStart === -1 || pathStart < queryOrHashStart)
  ) {
    const rawUnnormalizedPath =
      queryOrHashStart === -1
        ? afterScheme.slice(pathStart)
        : afterScheme.slice(pathStart, queryOrHashStart);
    if (
      rawUnnormalizedPath.includes("%") ||
      rawUnnormalizedPath
        .split("/")
        .some((segment) => segment === "." || segment === "..")
    ) {
      return null;
    }
  }
  try {
    const parsed = new URL(trimmed);
    const scheme = parsed.protocol.toLowerCase();
    if (scheme !== "http:" && scheme !== "https:") return null;
    if (
      !parsed.hostname ||
      parsed.username ||
      parsed.password ||
      parsed.hash
    ) {
      return null;
    }
    if (mode === "ollama" && parsed.search) {
      return null;
    }
    if (parsed.search && hasUnsafeQueryValue(parsed.search)) {
      return null;
    }
    const rawPath = parsed.pathname || "";
    if (rawPath.includes("%") || rawPath.split("/").includes("..")) return null;
    const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
    const port = parsed.port || (scheme === "https:" ? "443" : "80");
    let path = rawPath.replace(/\/+$/, "");
    if (mode === "ollama") {
      for (const suffix of OLLAMA_KNOWN_SUFFIXES) {
        if (path.endsWith(suffix)) {
          path = path.slice(0, -suffix.length).replace(/\/+$/, "");
          break;
        }
      }
    } else if (!path) {
      path = "/v1/chat/completions";
    } else if (path.endsWith("/v1") || path.endsWith("/openai")) {
      path = `${path}/chat/completions`;
    }
    const query = mode === "ollama" ? "" : parsed.search;
    return `${scheme}//${host}:${port}${path}${query}`;
  } catch {
    return null;
  }
}

export function isLocalOrPrivateLlmHostname(rawHost: string): boolean {
  const host = rawHost
    .trim()
    .toLowerCase()
    .replace(/^\[|\]$/g, "")
    .replace(/\.$/, "");
  if (!host) return false;
  if (
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host.endsWith(".local") ||
    !host.includes(".")
  ) {
    return true;
  }
  if (host.includes(":")) {
    return (
      host === "::1" ||
      host === "::" ||
      host.startsWith("fc") ||
      host.startsWith("fd") ||
      host.startsWith("fe80:")
    );
  }
  const ipv4Match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (!ipv4Match) return false;
  const octets = ipv4Match.slice(1).map((part) => Number(part));
  if (octets.some((n) => Number.isNaN(n) || n < 0 || n > 255)) return false;
  const [a, b] = octets;
  return (
    a === 0 ||
    a === 10 ||
    a === 127 ||
    (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    (a === 100 && b >= 64 && b <= 127)
  );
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
