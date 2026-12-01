export type CatalogAuditStatus = {
  status: "idle" | "queued" | "running" | "failed" | "paused" | "complete";
  active: boolean;
  mode: "incremental" | "full";
  last_mode: "incremental" | "full" | null;
  batch_size: number;
  subbatch_size: number;
  remaining: number;
  progress: number;
  started_at: string | null;
  completed_at: string | null;
  job_id: string | null;
  last_error: string | null;
  can_retry: boolean;
};

export type CatalogQuality = {
  statuses: Array<{ quality_status: string; count: number }>;
  identifiers: {
    total: number;
    with_isbn13: number;
    with_catalog_match: number;
  };
  flags: Record<string, number>;
  version: string;
  audit: CatalogAuditStatus;
};

export const EMPTY_CATALOG_QUALITY: CatalogQuality = normalizeCatalogQuality(null);

export function normalizeCatalogQuality(raw: unknown): CatalogQuality {
  const record =
    raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  const auditRaw =
    record.audit && typeof record.audit === "object"
      ? (record.audit as Record<string, unknown>)
      : {};
  const validStatuses = new Set([
    "idle",
    "queued",
    "running",
    "failed",
    "paused",
    "complete",
  ]);
  const status = validStatuses.has(String(auditRaw.status ?? ""))
    ? (String(auditRaw.status) as CatalogAuditStatus["status"])
    : "idle";
  const mode = auditRaw.mode === "full" ? "full" : "incremental";
  const lastMode =
    auditRaw.last_mode === "full" || auditRaw.last_mode === "incremental"
      ? auditRaw.last_mode
      : null;
  const remaining =
    typeof auditRaw.remaining === "number" &&
    Number.isFinite(auditRaw.remaining) &&
    auditRaw.remaining >= 0
      ? Math.floor(auditRaw.remaining)
      : 0;
  const progress =
    typeof auditRaw.progress === "number" && Number.isFinite(auditRaw.progress)
      ? Math.max(0, Math.min(1, auditRaw.progress))
      : 0;
  const batchSize =
    typeof auditRaw.batch_size === "number" &&
    Number.isInteger(auditRaw.batch_size) &&
    auditRaw.batch_size > 0
      ? auditRaw.batch_size
      : 50;
  const subbatchSize =
    typeof auditRaw.subbatch_size === "number" &&
    Number.isInteger(auditRaw.subbatch_size) &&
    auditRaw.subbatch_size > 0
      ? auditRaw.subbatch_size
      : 10;
  const statuses = Array.isArray(record.statuses)
    ? record.statuses
        .filter(
          (item): item is { quality_status: string; count: number } =>
            Boolean(item && typeof item === "object") &&
            typeof (item as Record<string, unknown>).quality_status ===
              "string" &&
            typeof (item as Record<string, unknown>).count === "number",
        )
        .map((item) => ({
          quality_status: item.quality_status,
          count: item.count,
        }))
    : [];
  const identifiersRaw =
    record.identifiers && typeof record.identifiers === "object"
      ? (record.identifiers as Record<string, unknown>)
      : {};
  const flagsRaw =
    record.flags && typeof record.flags === "object" && !Array.isArray(record.flags)
      ? (record.flags as Record<string, unknown>)
      : {};
  const flags: Record<string, number> = {};
  for (const [key, value] of Object.entries(flagsRaw)) {
    if (typeof value === "number" && Number.isFinite(value)) {
      flags[key] = value;
    }
  }
  return {
    statuses,
    identifiers: {
      total: typeof identifiersRaw.total === "number" ? identifiersRaw.total : 0,
      with_isbn13:
        typeof identifiersRaw.with_isbn13 === "number"
          ? identifiersRaw.with_isbn13
          : 0,
      with_catalog_match:
        typeof identifiersRaw.with_catalog_match === "number"
          ? identifiersRaw.with_catalog_match
          : 0,
    },
    flags,
    version: typeof record.version === "string" ? record.version : "",
    audit: {
      status,
      active: Boolean(auditRaw.active),
      mode,
      last_mode: lastMode,
      batch_size: batchSize,
      subbatch_size: subbatchSize,
      remaining,
      progress,
      started_at:
        typeof auditRaw.started_at === "string" && auditRaw.started_at
          ? auditRaw.started_at
          : null,
      completed_at:
        typeof auditRaw.completed_at === "string" && auditRaw.completed_at
          ? auditRaw.completed_at
          : null,
      job_id:
        typeof auditRaw.job_id === "string" && auditRaw.job_id
          ? auditRaw.job_id
          : null,
      last_error:
        typeof auditRaw.last_error === "string" && auditRaw.last_error
          ? auditRaw.last_error
          : null,
      can_retry: Boolean(auditRaw.can_retry || status === "failed"),
    },
  };
}

export function shouldPollCatalogAudit(
  activeView: string,
  audit: Pick<CatalogAuditStatus, "active"> | null | undefined,
): boolean {
  return activeView === "settings" && Boolean(audit?.active);
}

export function didCatalogAuditComplete(
  wasActive: boolean,
  nextAudit: Pick<CatalogAuditStatus, "active" | "status"> | null | undefined,
): boolean {
  return Boolean(
    wasActive &&
      nextAudit &&
      !nextAudit.active &&
      (nextAudit.status === "complete" || nextAudit.status === "idle"),
  );
}
