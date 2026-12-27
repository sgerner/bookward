import { canonicalIsbn } from "./reading-history-metadata.js";

export type OpenLibraryAvailabilityStatus =
  | "free_to_read"
  | "borrowable"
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
  status: "free_to_read" | "borrowable";
  label: string;
  href: string;
};

export const MAX_OPENLIBRARY_AVAILABILITY_BATCH = 24;

const ALLOWED_ITEM_HOSTS = new Set(["openlibrary.org", "archive.org"]);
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

export function isSafeOpenLibraryItemUrl(value: unknown): value is string {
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
  return ALLOWED_ITEM_HOSTS.has(host);
}

export function getOpenLibraryAvailabilityBadge(
  item: OpenLibraryAvailabilityItem | null | undefined,
): OpenLibraryAvailabilityBadge | null {
  if (!item) return null;
  if (item.status !== "free_to_read" && item.status !== "borrowable") {
    return null;
  }
  if (!isSafeOpenLibraryItemUrl(item.item_url)) {
    return null;
  }
  const label =
    item.status === "free_to_read"
      ? "Free to read"
      : "Borrow on Open Library";
  return {
    status: item.status,
    label,
    href: item.item_url.trim(),
  };
}
