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

export function sourceScanTone(
  value: string | null | undefined,
  status: string | null | undefined,
  options?: SourceScanOptions,
): SourceScanTone {
  if (isSourceScanActive(options)) return "idle";
  if (status?.startsWith("error:")) return "error";
  if (status === "empty:0" || status === "filtered:0" || status === "unverified:0") {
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
  if (status === "unverified:0") {
    const warning = "Warning: 0 books passed catalog verification";
    return goodDate ? `Scanned ${goodDate} · ${warning}` : warning;
  }
  if (!value) return "Not scanned yet";
  return goodDate ? `Scanned ${goodDate}` : "Scanned";
}
