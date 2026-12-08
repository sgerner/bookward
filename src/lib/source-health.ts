export type SourceScanTone = "healthy" | "warning" | "error" | "idle";
export type SourceScanOptions = boolean | { scanning?: boolean };

function isSourceScanActive(options?: SourceScanOptions): boolean {
  if (typeof options === "boolean") return options;
  return Boolean(options?.scanning);
}

export function sanitizeSourceErrorDetail(detail: string): string {
  const cleaned = detail
    .trim()
    .replace(/\bbkw_[A-Za-z0-9_-]+/g, "[redacted]")
    .replace(/\bBearer\s+\S+/gi, "Bearer [redacted]")
    .replace(/(https?:\/\/)[^\s/@]+@/gi, "$1[redacted]@");
  if (!cleaned) return "";

  const hasStackTrace =
    cleaned.includes("Traceback (most recent call last)") ||
    /\n\s*File "[^"]+", line \d+/.test(cleaned) ||
    /\n\s+at\s+\S+/.test(cleaned);
  const hasInternalException =
    /\b(?:sqlite3\.|OperationalError|IntegrityError|DatabaseError|PermissionError|FileNotFoundError|IsADirectoryError|KeyError|AttributeError)\b/i.test(
      cleaned,
    ) || /\[Errno\s+-?\d+\]/i.test(cleaned);
  const hasLocalPath =
    /(?<![:\w])\/(?:app|data|etc|home|opt|proc|root|run|srv|tmp|usr|var|Users|Volumes)\/\S+/.test(
      cleaned,
    ) ||
    /(?<![:\w])\/\S*\.(?:db|sqlite|sqlite3|py|pyc|ts|js|key|pem|env|crt|log|sock|toml|lock)(?:-(?:wal|shm|journal))?\b/i.test(
      cleaned,
    ) ||
    /\b[A-Za-z]:\\[^\s"']+/i.test(cleaned);
  if (hasStackTrace || hasInternalException || hasLocalPath) {
    return "The request could not be completed.";
  }
  return cleaned.replace(/\s+/g, " ");
}

export function formatScanDateLabel(value: string | null | undefined): string | null {
  if (!value) return null;
  const normalized = value.includes("T") ? value : `${value.replace(" ", "T")}Z`;
  const date = new Date(normalized);
  if (Number.isNaN(date.valueOf())) return null;
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function parseDeferredCount(status: string | null | undefined): number | null {
  if (!status?.startsWith("deferred:")) return null;
  const raw = status.slice("deferred:".length).trim();
  if (!/^\d+$/.test(raw)) return 0;
  const parsed = Number(raw);
  return Number.isSafeInteger(parsed) && parsed >= 0 ? parsed : 0;
}

export function isOneTimeSourceCompleted(source: {
  last_scanned_at?: string | null;
  last_attempted_at?: string | null;
  last_status?: string | null;
}): boolean {
  const lastStatus = String(source.last_status ?? "");
  if (lastStatus.startsWith("deferred:")) return false;
  return Boolean(
    source.last_scanned_at ||
      (source.last_attempted_at &&
        (lastStatus === "empty:0" ||
          lastStatus === "filtered:0" ||
          lastStatus === "unverified:0")),
  );
}

export function sourceScanTone(
  value: string | null | undefined,
  status: string | null | undefined,
  options?: SourceScanOptions,
): SourceScanTone {
  if (isSourceScanActive(options)) return "idle";
  if (status?.startsWith("error:")) return "error";
  if (
    status === "empty:0" ||
    status === "filtered:0" ||
    status === "unverified:0" ||
    status?.startsWith("deferred:")
  ) {
    return "warning";
  }
  if (value) return "healthy";
  return "idle";
}

export function formatSourceScanStatus(
  value: string | null | undefined,
  status: string | null | undefined,
  options?: SourceScanOptions,
): string {
  if (isSourceScanActive(options)) return "Scanning…";
  const goodDate = formatScanDateLabel(value);
  if (status?.startsWith("error:")) {
    const detail = sanitizeSourceErrorDetail(status.slice("error:".length));
    const clipped = detail.length > 140 ? `${detail.slice(0, 139)}…` : detail;
    const errorLabel = clipped ? `Needs attention: ${clipped}` : "Needs attention";
    return goodDate ? `Last good scan ${goodDate} · ${errorLabel}` : errorLabel;
  }
  if (status === "empty:0") {
    const warning = "Warning: upstream feed returned 0 books (existing candidates kept)";
    return goodDate ? `Last good scan ${goodDate} · ${warning}` : warning;
  }
  if (status === "filtered:0") {
    const warning = "Warning: 0 books matched genre filters (existing candidates kept)";
    return goodDate ? `Last good scan ${goodDate} · ${warning}` : warning;
  }
  const deferredCount = parseDeferredCount(status);
  if (deferredCount !== null) {
    const deferredLabel =
      deferredCount > 0
        ? `Catalog verification deferred (${deferredCount} ${deferredCount === 1 ? "book" : "books"} queued for retry)`
        : "Catalog verification deferred";
    return goodDate ? `Scanned ${goodDate} · ${deferredLabel}` : deferredLabel;
  }
  if (status === "unverified:0") {
    const warning = "Warning: 0 books passed catalog verification";
    return goodDate ? `Scanned ${goodDate} · ${warning}` : warning;
  }
  if (!value) return "Not scanned yet";
  return goodDate ? `Scanned ${goodDate}` : "Scanned";
}

export type SourceStatusFilter = "all" | "active" | "needs_attention" | "paused";

export function normalizeSourceSearchQuery(value: string): string {
  return value.normalize("NFKC").toLowerCase().replace(/\s+/g, " ").trim();
}

export function matchesSourceSearch(
  source: { label: string; url?: string | null; kind?: string | null },
  query: string,
): boolean {
  const normalizedQuery = normalizeSourceSearchQuery(query);
  if (!normalizedQuery) return true;
  if (normalizeSourceSearchQuery(source.label).includes(normalizedQuery)) {
    return true;
  }
  if (source.kind !== "pasted" && source.url) {
    if (normalizeSourceSearchQuery(source.url).includes(normalizedQuery)) {
      return true;
    }
  }
  return false;
}

export function sourceNeedsAttention(
  lastScannedAt: string | null | undefined,
  lastStatus: string | null | undefined,
): boolean {
  const tone = sourceScanTone(lastScannedAt, lastStatus);
  return tone === "error" || tone === "warning";
}

export function matchesSourceStatusFilter(
  params: {
    enabled: boolean;
    lastScannedAt?: string | null;
    lastStatus?: string | null;
  },
  filter: SourceStatusFilter,
): boolean {
  if (filter === "all") return true;
  if (filter === "active") return params.enabled;
  if (filter === "paused") return !params.enabled;
  return (
    params.enabled &&
    sourceNeedsAttention(params.lastScannedAt, params.lastStatus)
  );
}

export function sourceTriageRank(params: {
  enabled: boolean;
  lastScannedAt?: string | null;
  lastStatus?: string | null;
}): number {
  if (!params.enabled) return 3;
  const tone = sourceScanTone(params.lastScannedAt, params.lastStatus);
  if (tone === "error") return 0;
  if (tone === "warning") return 1;
  return 2;
}

export function sortSourcesForTriage<
  T extends {
    id: number;
    label: string;
    last_scanned_at?: string | null;
    last_status?: string | null;
  },
>(sources: readonly T[], isEnabled: (source: T) => boolean): T[] {
  return [...sources].sort((left, right) => {
    const leftRank = sourceTriageRank({
      enabled: isEnabled(left),
      lastScannedAt: left.last_scanned_at,
      lastStatus: left.last_status,
    });
    const rightRank = sourceTriageRank({
      enabled: isEnabled(right),
      lastScannedAt: right.last_scanned_at,
      lastStatus: right.last_status,
    });
    if (leftRank !== rightRank) return leftRank - rightRank;
    const labelDiff = left.label.localeCompare(right.label, undefined, {
      sensitivity: "base",
    });
    if (labelDiff !== 0) return labelDiff;
    return left.id - right.id;
  });
}

export function formatSourceFilterStatus(params: {
  matchedCount: number;
  totalCount: number;
  panelNoun: string;
  hasActiveFilter: boolean;
}): string {
  const { matchedCount, totalCount, panelNoun, hasActiveFilter } = params;
  if (!hasActiveFilter) {
    if (totalCount === 0) return `No ${panelNoun}s yet.`;
    return `Showing all ${totalCount} ${panelNoun}${totalCount === 1 ? "" : "s"}.`;
  }
  if (matchedCount === 0) {
    return `No ${panelNoun}s match these filters.`;
  }
  return `${matchedCount} of ${totalCount} ${panelNoun}${totalCount === 1 ? "" : "s"} ${matchedCount === 1 ? "matches" : "match"} these filters.`;
}
