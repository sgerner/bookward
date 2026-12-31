import {
  formatReadingSourceLabel,
  formatReadingSourceProvider,
} from "./reading-sources.js";

const AUTHOR_SUFFIXES = new Set([
  "jr",
  "sr",
  "ii",
  "iii",
  "iv",
  "v",
  "vi",
  "vii",
  "viii",
]);

function normalizeTextKey(value: string): string {
  return value.normalize("NFKC").replace(/\s+/g, " ").trim().toLowerCase();
}

function splitContributorList(rawValue: string): string[] {
  const raw = rawValue.replace(/\s+/g, " ").trim();
  if (!raw) return [];
  if (raw.includes("&") || raw.includes(";") || raw.includes("|")) {
    return raw
      .split(/\s*[&;|]\s*/)
      .map((part) => part.trim())
      .filter(Boolean);
  }
  const commaParts = raw
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
  const contributors: string[] = [];
  for (const part of commaParts) {
    const suffixCandidate = part.replace(/\.+$/, "").toLowerCase();
    if (contributors.length > 0 && AUTHOR_SUFFIXES.has(suffixCandidate)) {
      contributors[contributors.length - 1] =
        `${contributors[contributors.length - 1]}, ${part}`;
    } else {
      contributors.push(part);
    }
  }
  return contributors;
}

export function normalizeContributorKey(value: string): string {
  return normalizeTextKey(value);
}

export function extractReadContributors(
  author: string,
  additionalAuthors?: string | null,
): string[] {
  const contributors: string[] = [];
  const seen = new Set<string>();

  for (const rawField of [author ?? "", additionalAuthors ?? ""]) {
    const trimmed = rawField.trim();
    if (!trimmed) continue;
    for (const candidate of splitContributorList(trimmed)) {
      const key = normalizeTextKey(candidate);
      if (!key || seen.has(key)) continue;
      seen.add(key);
      contributors.push(candidate);
    }
  }

  return contributors;
}

export function formatReadContributors(
  author: string,
  additionalAuthors?: string | null,
): string {
  const primary = (author ?? "").trim();
  const extraRaw = (additionalAuthors ?? "").trim();
  if (!extraRaw) return primary;

  const seen = new Set<string>();
  if (primary) {
    seen.add(normalizeTextKey(primary));
    for (const part of splitContributorList(primary)) {
      seen.add(normalizeTextKey(part));
    }
  }

  const extras: string[] = [];
  for (const candidate of splitContributorList(extraRaw)) {
    const key = normalizeTextKey(candidate);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    extras.push(candidate);
  }

  if (extras.length === 0) return primary;
  return primary ? `${primary}, ${extras.join(", ")}` : extras.join(", ");
}

export function normalizeIsbnIdentifier(value: unknown): string {
  return String(value ?? "")
    .replace(/[^0-9Xx]/g, "")
    .toUpperCase();
}

export function canonicalIsbn(value: unknown): string {
  const raw = normalizeIsbnIdentifier(value);
  if (raw.length === 13 && /^[0-9]{13}$/.test(raw)) {
    let total = 0;
    for (let index = 0; index < 13; index += 1) {
      total += (index % 2 === 0 ? 1 : 3) * Number(raw[index]);
    }
    return total % 10 === 0 ? raw : "";
  }
  if (raw.length === 10 && /^[0-9]{9}[0-9X]$/.test(raw)) {
    let total = 0;
    for (let index = 0; index < 10; index += 1) {
      const digit = raw[index] === "X" ? 10 : Number(raw[index]);
      total += (10 - index) * digit;
    }
    if (total % 11 !== 0) return "";
    const prefix = `978${raw.slice(0, 9)}`;
    let prefixSum = 0;
    for (let index = 0; index < 12; index += 1) {
      prefixSum += (index % 2 === 0 ? 1 : 3) * Number(prefix[index]);
    }
    const check = (10 - (prefixSum % 10)) % 10;
    return `${prefix}${check}`;
  }
  return "";
}

export function isbn10FromCanonicalIsbn13(isbn13: string): string {
  if (!/^978[0-9]{10}$/.test(isbn13)) return "";
  const body = isbn13.slice(3, 12);
  let weighted = 0;
  for (let index = 0; index < 9; index += 1) {
    weighted += (10 - index) * Number(body[index]);
  }
  const remainder = (11 - (weighted % 11)) % 11;
  const check = remainder === 10 ? "X" : String(remainder);
  return `${body}${check}`;
}

function stripLeadingIsbnLabel(value: string): string {
  const trimmed = value.trim();
  if (!/^isbn\b/i.test(trimmed)) return trimmed;
  return trimmed.slice(4).replace(/^[\s:-]+/, "");
}

function isIsbnSearchToken(value: string): boolean {
  const body = stripLeadingIsbnLabel(value);
  if (!body || !/^[0-9]/.test(body)) return false;
  for (let index = 0; index < body.length; index += 1) {
    const ch = body[index];
    const isDigit = ch >= "0" && ch <= "9";
    const isSep = ch === "-" || ch === " ";
    const isTrailingCheckX =
      index === body.length - 1 && (ch === "X" || ch === "x");
    if (!isDigit && !isSep && !isTrailingCheckX) {
      return false;
    }
  }
  return true;
}

export function looksLikeIsbnQuery(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed) return false;
  if (/^isbn[\s:-]/i.test(trimmed)) {
    const body = stripLeadingIsbnLabel(trimmed);
    return isIsbnSearchToken(body);
  }
  if (!isIsbnSearchToken(trimmed)) return false;
  return normalizeIsbnIdentifier(trimmed).length >= 10;
}

export function matchesIsbnSearch(
  storedIsbn: string | null | undefined,
  rawQuery: string,
): boolean {
  const rawStored = (storedIsbn ?? "").trim();
  if (!rawStored) return false;

  const queryBody = stripLeadingIsbnLabel(rawQuery);
  if (!queryBody) return false;

  const storedCanonical = canonicalIsbn(rawStored);
  const queryCanonical = canonicalIsbn(queryBody);
  if (storedCanonical && queryCanonical && storedCanonical === queryCanonical) {
    return true;
  }

  if (!isIsbnSearchToken(rawQuery)) return false;
  const normalizedQuery = normalizeIsbnIdentifier(queryBody);
  if (!normalizedQuery) return false;

  const normalizedStored = normalizeIsbnIdentifier(rawStored);
  if (normalizedStored.includes(normalizedQuery)) return true;
  if (storedCanonical && storedCanonical.includes(normalizedQuery)) return true;

  const derivedIsbn10 = storedCanonical
    ? isbn10FromCanonicalIsbn13(storedCanonical)
    : "";
  return Boolean(derivedIsbn10 && derivedIsbn10.includes(normalizedQuery));
}

export const MAX_CONTRIBUTOR_CREDIT_LENGTH = 300;

export function normalizeContributorCredit(
  value: unknown,
  maxLength: number = MAX_CONTRIBUTOR_CREDIT_LENGTH,
): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.normalize("NFKC").replace(/\s+/g, " ").trim();
  if (!cleaned) return null;
  return cleaned.length > maxLength ? cleaned.slice(0, maxLength).trim() || null : cleaned;
}

export function parseContributorCreditPayload(
  value: unknown,
  fieldLabel: string = "Contributor",
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: `${fieldLabel} must be a string or null.` };
  }
  const cleaned = value.normalize("NFKC").replace(/\s+/g, " ").trim();
  if (cleaned.length > MAX_CONTRIBUTOR_CREDIT_LENGTH) {
    return {
      ok: false,
      message: `${fieldLabel} must be ${MAX_CONTRIBUTOR_CREDIT_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned || null };
}

export function matchesReadingHistorySearch(
  item: {
    title: string;
    author: string;
    additional_authors?: string | null;
    narrator?: string | null;
    translator?: string | null;
    original_language?: string | null;
    country?: string | null;
    publisher?: string | null;
    imprint?: string | null;
    isbn?: string | null;
    review?: string | null;
    source: string;
    tags?: readonly string[] | null;
    shelf_location?: string | null;
    acquisition_source?: string | null;
    recommended_by?: string | null;
  },
  rawQuery: string,
): boolean {
  const trimmed = rawQuery.trim();
  if (!trimmed) return true;

  const normalizedQuery = normalizeTextKey(trimmed);
  const contributors = formatReadContributors(
    item.author,
    item.additional_authors,
  );
  const sourceLabel = formatReadingSourceLabel(item.source);
  const sourceProvider = item.source
    ? formatReadingSourceProvider(item.source)
    : "";
  const tagsText = (item.tags ?? []).join(" ");
  const haystack = normalizeTextKey(
    `${item.title} ${contributors} ${item.additional_authors ?? ""} ${item.narrator ?? ""} ${item.translator ?? ""} ${item.original_language ?? ""} ${item.country ?? ""} ${item.publisher ?? ""} ${item.imprint ?? ""} ${item.source} ${sourceLabel} ${sourceProvider} ${item.isbn ?? ""} ${item.review ?? ""} ${tagsText} ${item.shelf_location ?? ""} ${item.acquisition_source ?? ""} ${item.recommended_by ?? ""}`,
  );
  if (haystack.includes(normalizedQuery)) {
    return true;
  }

  return matchesIsbnSearch(item.isbn, trimmed);
}
