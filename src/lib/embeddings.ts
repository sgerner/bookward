import {
  canonicalizeEndpointKey,
  isLocalOrPrivateHostname,
  parseNormalizedChoice,
} from "./provider-endpoint.js";

export const EMBEDDING_BACKENDS = [
  "local",
  "fastembed",
  "ollama",
  "openai-compatible",
] as const;

export type EmbeddingBackend = (typeof EMBEDDING_BACKENDS)[number];

export const INVALID_EMBEDDING_BACKEND_MESSAGE =
  "Choose a valid embedding provider.";

const EMBEDDING_BACKEND_SET: ReadonlySet<string> = new Set(EMBEDDING_BACKENDS);

export interface EmbeddingModelPreset {
  id: string;
  name: string;
  dimensions?: number;
}

export const FASTEMBED_MODEL_PRESETS: ReadonlyArray<EmbeddingModelPreset> = [
  {
    id: "BAAI/bge-small-en-v1.5",
    name: "BGE Small EN v1.5 · 384d (fast default)",
    dimensions: 384,
  },
  {
    id: "BAAI/bge-base-en-v1.5",
    name: "BGE Base EN v1.5 · 768d (balanced)",
    dimensions: 768,
  },
  {
    id: "BAAI/bge-large-en-v1.5",
    name: "BGE Large EN v1.5 · 1024d (highest quality)",
    dimensions: 1024,
  },
  {
    id: "sentence-transformers/all-MiniLM-L6-v2",
    name: "All-MiniLM-L6-v2 · 384d (lightweight)",
    dimensions: 384,
  },
  {
    id: "snowflake/snowflake-arctic-embed-s",
    name: "Snowflake Arctic Embed S · 384d",
    dimensions: 384,
  },
  {
    id: "snowflake/snowflake-arctic-embed-m",
    name: "Snowflake Arctic Embed M · 768d",
    dimensions: 768,
  },
  {
    id: "jinaai/jina-embeddings-v2-small-en",
    name: "Jina Embeddings v2 Small EN · 512d (8k context)",
    dimensions: 512,
  },
  {
    id: "jinaai/jina-embeddings-v2-base-en",
    name: "Jina Embeddings v2 Base EN · 768d (8k context)",
    dimensions: 768,
  },
  {
    id: "mixedbread-ai/mxbai-embed-large-v1",
    name: "Mixedbread Embed Large v1 · 1024d",
    dimensions: 1024,
  },
];

export const DEFAULT_EMBEDDING_MODELS: Record<EmbeddingBackend, string> = {
  local: "hashing-768",
  fastembed: "BAAI/bge-small-en-v1.5",
  ollama: "qwen3-embedding:0.6b",
  "openai-compatible": "",
};

export function parseEmbeddingBackend(
  value: unknown,
  fallback?: EmbeddingBackend,
): EmbeddingBackend | null {
  return parseNormalizedChoice<EmbeddingBackend>(
    value,
    EMBEDDING_BACKEND_SET,
    fallback,
  );
}

export function isInProcessEmbeddingBackend(backend: string): boolean {
  const normalized = backend.trim().toLowerCase();
  return (
    normalized === "local" ||
    normalized === "fastembed" ||
    normalized === "sentence-transformers"
  );
}

const OLLAMA_EMBEDDING_KNOWN_SUFFIXES = [
  "/api/embed",
  "/api/embeddings",
  "/api/tags",
  "/v1/embeddings",
  "/v1/models",
  "/api",
  "/v1",
] as const;

const OPENAI_EMBEDDING_KNOWN_SUFFIXES = [
  "/v1/embeddings",
  "/embeddings",
  "/v1/models",
  "/models",
  "/v1",
] as const;

const SAFE_EMBEDDING_PATH_RE = /^\/[A-Za-z0-9._~/%+:@-]*$/;

const EMBEDDING_LOCAL_DOMAIN_SUFFIXES = [
  ".localhost",
  ".local",
  ".internal",
  ".lan",
  ".home.arpa",
] as const;

export function normalizedEmbeddingEndpointKey(
  raw: string,
  backend: string,
): string | null {
  const normBackend = backend.trim().toLowerCase();
  const stripSuffixes =
    normBackend === "ollama"
      ? OLLAMA_EMBEDDING_KNOWN_SUFFIXES
      : normBackend === "openai-compatible"
        ? OPENAI_EMBEDDING_KNOWN_SUFFIXES
        : [];
  return canonicalizeEndpointKey(raw, {
    allowQuery: false,
    rejectRawQueryOrHash: true,
    rejectPortZero: true,
    rejectEmptyHost: true,
    safePathPattern: SAFE_EMBEDDING_PATH_RE,
    stripSuffixes,
  });
}

export function isLocalOrPrivateEmbeddingHostname(rawHost: string): boolean {
  return isLocalOrPrivateHostname(rawHost, {
    localDomainSuffixes: EMBEDDING_LOCAL_DOMAIN_SUFFIXES,
  });
}

export interface EmbeddingHostGuidance {
  reason:
    | "in_process"
    | "missing_or_invalid_url"
    | "default_allowlisted_host"
    | "unallowlisted_local_or_private_host"
    | "public_internet_target";
  warningMessage: string | null;
}

export function checkEmbeddingHostGuidance(options: {
  backend: string;
  url: string;
}): EmbeddingHostGuidance {
  if (isInProcessEmbeddingBackend(options.backend)) {
    return { reason: "in_process", warningMessage: null };
  }
  const normBackend = options.backend.trim().toLowerCase();
  const effectiveUrl =
    options.url.trim() || (normBackend === "ollama" ? "http://ollama:11434" : "");
  if (!effectiveUrl) {
    return { reason: "missing_or_invalid_url", warningMessage: null };
  }
  try {
    const parsed = new URL(effectiveUrl);
    const scheme = parsed.protocol.toLowerCase();
    if (scheme !== "http:" && scheme !== "https:") {
      return { reason: "missing_or_invalid_url", warningMessage: null };
    }
    const host = parsed.hostname
      .trim()
      .toLowerCase()
      .replace(/^\[|\]$/g, "")
      .replace(/\.$/, "");
    if (!host) {
      return { reason: "missing_or_invalid_url", warningMessage: null };
    }
    if (host === "ollama") {
      return { reason: "default_allowlisted_host", warningMessage: null };
    }
    if (isLocalOrPrivateEmbeddingHostname(host)) {
      return {
        reason: "unallowlisted_local_or_private_host",
        warningMessage: `Bookward allowlists only "ollama" by default. To connect to "${host}", add it to AFTERWORD_EMBEDDING_ALLOWED_HOSTS (or EMBEDDING_ALLOWED_HOSTS in .env, e.g. ollama,${host}).`,
      };
    }
    return { reason: "public_internet_target", warningMessage: null };
  } catch {
    return { reason: "missing_or_invalid_url", warningMessage: null };
  }
}
