export type SearchMode = "literal" | "semantic";

export type SemanticSearchFallbackReason =
  | "unsupported_backend"
  | "provider_error"
  | "timeout"
  | "invalid_vector"
  | "target_changed"
  | "missing_embeddings";

export type SemanticSearchMeta = {
  requested_mode: "semantic";
  effective_mode: SearchMode;
  status: "active" | "fallback";
  reason: SemanticSearchFallbackReason | null;
  backend: string;
  model: string;
  cached: boolean;
  literal_candidates?: number;
};

const VALID_FALLBACK_REASONS = new Set<SemanticSearchFallbackReason>([
  "unsupported_backend",
  "provider_error",
  "timeout",
  "invalid_vector",
  "target_changed",
  "missing_embeddings",
]);

export function parseSemanticSearchMeta(raw: unknown): SemanticSearchMeta | null {
  let candidate: unknown = raw;
  if (typeof candidate === "string") {
    const trimmed = candidate.trim();
    if (!trimmed) return null;
    try {
      candidate = JSON.parse(trimmed);
    } catch {
      return null;
    }
  }
  if (!candidate || typeof candidate !== "object") return null;
  const obj = candidate as Record<string, unknown>;
  if (obj.requested_mode !== "semantic") return null;
  const effectiveMode =
    obj.effective_mode === "semantic" || obj.effective_mode === "literal"
      ? obj.effective_mode
      : null;
  const status =
    obj.status === "active" || obj.status === "fallback" ? obj.status : null;
  if (!effectiveMode || !status) return null;
  const rawReason = obj.reason;
  const reason =
    typeof rawReason === "string" &&
    VALID_FALLBACK_REASONS.has(rawReason as SemanticSearchFallbackReason)
      ? (rawReason as SemanticSearchFallbackReason)
      : null;
  const literalCandidates = obj.literal_candidates;
  const meta: SemanticSearchMeta = {
    requested_mode: "semantic",
    effective_mode: effectiveMode,
    status,
    reason,
    backend: typeof obj.backend === "string" ? obj.backend : "",
    model: typeof obj.model === "string" ? obj.model : "",
    cached: obj.cached === true,
  };
  if (
    status === "active" &&
    effectiveMode === "semantic" &&
    rawReason === null &&
    typeof literalCandidates === "number" &&
    Number.isSafeInteger(literalCandidates) &&
    literalCandidates > 0
  ) {
    meta.literal_candidates = literalCandidates;
  }
  return meta;
}
