import {
  canonicalizeEndpointKey,
  isLocalOrPrivateHostname,
} from "./provider-endpoint.js";

const SAFE_LIBRARR_PATH_RE = /^\/[A-Za-z0-9._~/%+:@-]*$/;

const LIBRARR_LOCAL_DOMAIN_SUFFIXES = [
  ".localhost",
  ".local",
  ".internal",
  ".lan",
  ".home.arpa",
] as const;

export function normalizedLibrarrEndpointKey(raw: string): string | null {
  return canonicalizeEndpointKey(raw, {
    allowQuery: false,
    rejectRawQueryOrHash: true,
    rejectPortZero: true,
    rejectEmptyHost: true,
    safePathPattern: SAFE_LIBRARR_PATH_RE,
  });
}

export interface LibrarrHostGuidance {
  reason:
    | "missing_or_invalid_url"
    | "default_allowlisted_host"
    | "unallowlisted_local_or_private_host"
    | "public_internet_target";
  warningMessage: string | null;
}

export function checkLibrarrHostGuidance(url: string): LibrarrHostGuidance {
  const effectiveUrl = url.trim();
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
    if (host === "librarr") {
      return { reason: "default_allowlisted_host", warningMessage: null };
    }
    if (
      isLocalOrPrivateHostname(host, {
        localDomainSuffixes: LIBRARR_LOCAL_DOMAIN_SUFFIXES,
      })
    ) {
      return {
        reason: "unallowlisted_local_or_private_host",
        warningMessage: `Bookward allowlists only "librarr" by default. To connect to "${host}", add it to AFTERWORD_LIBRARR_ALLOWED_HOSTS (or LIBRARR_ALLOWED_HOSTS in .env, e.g. librarr,${host}).`,
      };
    }
    return { reason: "public_internet_target", warningMessage: null };
  } catch {
    return { reason: "missing_or_invalid_url", warningMessage: null };
  }
}

export interface LibrarrHandoffRecord {
  id?: number;
  candidate_id?: number;
  media_type: string;
  handoff_kind: string;
  result_identity: string;
  result_title: string;
  remote_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  delivery_status?: string | null;
  delivery_error?: string | null;
}

export interface LibrarrProblem {
  status: "failed" | "missing";
  reason: string;
  media_type: string;
}

function librarrMediaLabel(mediaType: string): string {
  return mediaType === "ebook"
    ? "Ebook"
    : mediaType === "audiobook"
      ? "Audiobook"
      : "Book";
}

export function normalizeLibrarrProblem(value: unknown): LibrarrProblem | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  if (raw.status !== "failed" && raw.status !== "missing") return null;
  return {
    status: raw.status,
    reason: typeof raw.reason === "string" ? raw.reason.trim() : "",
    media_type: typeof raw.media_type === "string" ? raw.media_type : "",
  };
}

export function librarrProblemLabel(problem: LibrarrProblem): string {
  const media = librarrMediaLabel(problem.media_type);
  return problem.status === "failed"
    ? `${media} download failed`
    : `${media} hasn't arrived`;
}

/** Move books Librarr could not deliver to the top, keeping the order otherwise. */
export function librarrProblemsFirst<
  T extends { librarr_problem?: LibrarrProblem | null },
>(books: readonly T[]): T[] {
  return [
    ...books.filter((book) => book.librarr_problem),
    ...books.filter((book) => !book.librarr_problem),
  ];
}

export function formatLibrarrHandoffTimestamp(raw: string | null | undefined): string {
  const value = String(raw ?? "").trim();
  if (!value) return "";
  const isoCandidate = value.includes("T") ? value : value.replace(" ", "T") + "Z";
  const parsed = new Date(isoCandidate);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatLibrarrHandoffSummary(record: LibrarrHandoffRecord): string {
  const mediaLabel = librarrMediaLabel(record.media_type);
  const kindLabel =
    record.delivery_status === "failed"
      ? "download failed"
      : record.delivery_status === "missing"
        ? "hasn't arrived"
        : record.delivery_status === "waiting"
          ? "sent to Librarr"
          : record.handoff_kind === "download"
            ? "downloaded"
            : record.handoff_kind === "wishlist"
              ? "waitlisted"
              : "requested";
  const stamp = formatLibrarrHandoffTimestamp(record.updated_at || record.created_at);
  return stamp
    ? `${mediaLabel} ${kindLabel} · ${stamp}`
    : `${mediaLabel} ${kindLabel}`;
}
