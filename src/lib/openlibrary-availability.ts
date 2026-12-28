import { canonicalIsbn } from "./reading-history-metadata.js";

export type OpenLibraryAvailabilityStatus =
  | "free_to_read"
  | "borrowable"
  | "preview"
  | "unavailable";

export type OpenLibraryAvailabilityItem = {
  isbn: string;
  status: OpenLibraryAvailabilityStatus;
  label: string;
  item_url: string;
  cached?: boolean;
};

export type OpenLibraryAvailabilityResponse = {
  items: Record<string, OpenLibraryAvailabilityItem>;
  truncated: boolean;
};

export type OpenLibraryAvailabilityBadge = {
  status: "free_to_read" | "borrowable" | "preview";
  label: string;
  href: string;
};

export const MAX_OPENLIBRARY_AVAILABILITY_BATCH = 24;

const ALLOWED_ITEM_HOSTS = new Set(["openlibrary.org", "archive.org"]);
const ALLOWED_PREVIEW_HOSTS = new Set([
  "openlibrary.org",
  "archive.org",
  "books.google.com",
]);
const CONTROL_OR_SPACE_RE = /[\s\u0000-\u001f\u007f]/;

export function resolveBookCanonicalIsbn(book: {
  isbn13?: string | null;
  isbn10?: string | null;
  isbn?: string | null;
}): string {
  for (const candidate of [book.isbn13, book.isbn10, book.isbn]) {
    const canon = canonicalIsbn(candidate);
    if (canon) return canon;
  }
  return "";
}

function isSafeHttpsUrlOnHosts(
  value: unknown,
  allowedHosts: ReadonlySet<string>,
): value is string {
  if (typeof value !== "string") return false;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > 2048 || CONTROL_OR_SPACE_RE.test(trimmed)) {
    return false;
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:") return false;
  if (parsed.username !== "" || parsed.password !== "") return false;
  if (parsed.port !== "" && parsed.port !== "443") return false;
  const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
  return allowedHosts.has(host);
}

export function isSafeOpenLibraryItemUrl(value: unknown): value is string {
  return isSafeHttpsUrlOnHosts(value, ALLOWED_ITEM_HOSTS);
}

export function isSafePreviewUrl(value: unknown): value is string {
  return isSafeHttpsUrlOnHosts(value, ALLOWED_PREVIEW_HOSTS);
}

function normalizeTextForOpeningLineDedup(value: string): string {
  return value
    .trim()
    .replace(/^["'“”‘’]+|["'“”‘’]+$/g, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

export function shouldShowOpeningLine(
  openingSentence: string | null | undefined,
  synopsis: string | null | undefined,
): boolean {
  const opening = (openingSentence ?? "").trim();
  if (!opening) return false;
  const syn = (synopsis ?? "").trim();
  if (!syn) return true;
  return (
    normalizeTextForOpeningLineDedup(opening) !==
    normalizeTextForOpeningLineDedup(syn)
  );
}

export function getOpenLibraryAvailabilityBadge(
  item: OpenLibraryAvailabilityItem | null | undefined,
): OpenLibraryAvailabilityBadge | null {
  if (!item) return null;
  if (
    item.status !== "free_to_read" &&
    item.status !== "borrowable" &&
    item.status !== "preview"
  ) {
    return null;
  }
  if (!isSafeOpenLibraryItemUrl(item.item_url)) {
    return null;
  }
  const label =
    item.status === "free_to_read"
      ? "Free to read"
      : item.status === "borrowable"
        ? "Borrow on Open Library"
        : "Read preview";
  return {
    status: item.status,
    label,
    href: item.item_url.trim(),
  };
}
