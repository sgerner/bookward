import type { RequestHandler } from "./$types";
import {
  engine,
  engineStatus,
  isServiceAuthMismatch,
  sanitizeEngineMessage,
} from "#lib/server/engine.js";

const JOB_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const INTERNAL_JOB_FIELDS = new Set(["lease_token", "heartbeat_at", "attempts"]);
const ERROR_FIELDS = new Set(["error", "last_error"]);

const NO_STORE_HEADERS = {
  "cache-control": "private, no-store",
} as const;

type PublicJobStatus = "queued" | "running" | "complete" | "failed";

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Job status could not be loaded.";

function sanitizeJobValue(value: unknown, depth = 0): unknown {
  if (depth > 6 || value === null || value === undefined) return value ?? null;
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => sanitizeJobValue(item, depth + 1));
  }
  if (typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, entry] of Object.entries(
      value as Record<string, unknown>,
    )) {
      if (INTERNAL_JOB_FIELDS.has(key)) continue;
      if (ERROR_FIELDS.has(key) && typeof entry === "string") {
        out[key] = entry.trim() ? sanitizeEngineMessage(entry, 400) : null;
      } else {
        out[key] = sanitizeJobValue(entry, depth + 1);
      }
    }
    return out;
  }
  return null;
}

function parseJobResult(rawResult: unknown): Record<string, unknown> | null {
  let parsed: unknown = rawResult;
  if (typeof rawResult === "string") {
    const trimmed = rawResult.trim();
    if (!trimmed) return null;
    try {
      parsed = JSON.parse(trimmed);
    } catch {
      return null;
    }
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return null;
  }
  return sanitizeJobValue(parsed) as Record<string, unknown>;
}

function normalizeJobStatus(
  status: unknown,
  raw?: Record<string, unknown>,
): PublicJobStatus {
  const normalized =
    typeof status === "string" ? status.trim().toLowerCase() : "";
  if (normalized === "queued" || normalized === "running") {
    return normalized;
  }
  if (
    normalized === "complete" ||
    normalized === "completed" ||
    normalized === "done"
  ) {
    return "complete";
  }
  if (
    normalized === "failed" ||
    normalized === "error" ||
    normalized === "cancelled" ||
    normalized === "canceled" ||
    normalized === "aborted"
  ) {
    return "failed";
  }
  if (typeof raw?.error === "string" && raw.error.trim()) {
    return "failed";
  }
  if (typeof raw?.finished_at === "string" && raw.finished_at.trim()) {
    return "complete";
  }
  return "queued";
}

function nullableTimestamp(raw: unknown): string | null {
  return typeof raw === "string" && raw.trim() ? raw : null;
}

export const GET: RequestHandler = async ({ params }) => {
  const jobId = typeof params.id === "string" ? params.id.trim() : "";
  if (!JOB_ID_RE.test(jobId)) {
    return Response.json(
      { message: "Invalid job ID." },
      { status: 400, headers: NO_STORE_HEADERS },
    );
  }
  try {
    const raw = await engine<unknown>(
      `/api/jobs/${encodeURIComponent(jobId)}`,
    );
    const record =
      raw && typeof raw === "object" && !Array.isArray(raw)
        ? (raw as Record<string, unknown>)
        : {};
    const sanitized = {
      id:
        typeof record.id === "string" && record.id.trim()
          ? record.id.trim()
          : jobId,
      kind: typeof record.kind === "string" ? record.kind : "",
      status: normalizeJobStatus(record.status, record),
      progress:
        typeof record.progress === "string" && record.progress.trim()
          ? sanitizeEngineMessage(record.progress, 200)
          : null,
      result: parseJobResult(record.result),
      error:
        typeof record.error === "string" && record.error.trim()
          ? sanitizeEngineMessage(record.error, 400)
          : null,
      created_at: nullableTimestamp(record.created_at),
      started_at: nullableTimestamp(record.started_at),
      finished_at: nullableTimestamp(record.finished_at),
    };
    return Response.json(sanitized, { headers: NO_STORE_HEADERS });
  } catch (error) {
    return Response.json(
      {
        message: errorMessage(error),
        ...(isServiceAuthMismatch(error) ? { code: error.code } : {}),
      },
      { status: engineStatus(error), headers: NO_STORE_HEADERS },
    );
  }
};
