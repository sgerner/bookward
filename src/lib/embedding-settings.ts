export const EMBEDDING_BACKENDS = [
  "local",
  "fastembed",
  "ollama",
  "openai-compatible",
] as const;

export type EmbeddingBackend = (typeof EMBEDDING_BACKENDS)[number];

export const EMBEDDING_DEFAULT_MODELS: Record<string, string> = {
  local: "hashing-768",
  fastembed: "BAAI/bge-small-en-v1.5",
  "sentence-transformers": "sentence-transformers/all-MiniLM-L6-v2",
  ollama: "qwen3-embedding:0.6b",
};

const KNOWN_DEFAULT_MODELS = new Set(Object.values(EMBEDDING_DEFAULT_MODELS));

export function resolveEmbeddingModel(
  backend: string | null | undefined,
  model: string | null | undefined,
): string {
  const resolvedBackend = String(backend ?? "").trim() || "local";
  const rawModel = String(model ?? "").trim();
  if (resolvedBackend === "local") return "hashing-768";
  if (!rawModel || rawModel === "hashing-768") {
    return EMBEDDING_DEFAULT_MODELS[resolvedBackend] ?? "";
  }
  return rawModel;
}

export function embeddingModelPlaceholder(
  backend: string | null | undefined,
): string {
  const resolvedBackend = String(backend ?? "").trim() || "local";
  if (resolvedBackend === "openai-compatible") return "text-embedding-3-small";
  return EMBEDDING_DEFAULT_MODELS[resolvedBackend] ?? "qwen3-embedding:0.6b";
}

export function transitionEmbeddingProviderModel(params: {
  previousBackend: string;
  nextBackend: string;
  currentModel: string;
  modelTouched?: boolean;
}): string {
  const next = params.nextBackend.trim() || "local";
  const prev = params.previousBackend.trim() || "local";
  const current = params.currentModel.trim();
  if (next === "local") {
    return "hashing-768";
  }
  const previousDefault = EMBEDDING_DEFAULT_MODELS[prev] ?? "";
  const isUntouchedDefault =
    !current ||
    current === "hashing-768" ||
    (!params.modelTouched &&
      (current === previousDefault || KNOWN_DEFAULT_MODELS.has(current)));
  if (next === "openai-compatible") {
    if (
      !current ||
      current === "hashing-768" ||
      (!params.modelTouched &&
        prev !== "openai-compatible" &&
        (current === previousDefault || KNOWN_DEFAULT_MODELS.has(current)))
    ) {
      return "";
    }
    return current;
  }
  if (isUntouchedDefault) {
    return EMBEDDING_DEFAULT_MODELS[next] ?? "";
  }
  return current;
}
