import {
  canonicalIsbn,
  isbn10FromCanonicalIsbn13,
  normalizeIsbnIdentifier,
} from "./reading-history-metadata.js";

export type ExternalLinkTemplate = {
  id: string;
  label: string;
  url_template: string;
  enabled: boolean;
};

export type ExternalLinkBook = {
  title?: string | null;
  author?: string | null;
  isbn13?: string | null;
  isbn10?: string | null;
  isbn?: string | null;
};

export type ResolvedExternalLink = {
  id: string;
  label: string;
  href: string;
};

export type ExternalLinkStarter = {
  id: string;
  label: string;
  url_template: string;
};

export type ExternalLinkValidationResult =
  | {
      ok: true;
      label: string;
      url_template: string;
    }
  | {
      ok: false;
      error: string;
    };

export const MAX_EXTERNAL_LINK_TEMPLATES = 8;
export const MAX_EXTERNAL_LINK_LABEL_LENGTH = 60;
export const MAX_EXTERNAL_LINK_URL_LENGTH = 500;
export const MAX_EXTERNAL_LINK_ID_LENGTH = 64;

export const SUPPORTED_EXTERNAL_LINK_PLACEHOLDERS = [
  "isbn",
  "isbn13",
  "isbn10",
  "title",
  "author",
  "query",
] as const;

export type ExternalLinkPlaceholder =
  (typeof SUPPORTED_EXTERNAL_LINK_PLACEHOLDERS)[number];

export const EXTERNAL_LINK_STARTERS: readonly ExternalLinkStarter[] = [
  {
    id: "worldcat",
    label: "WorldCat",
    url_template: "https://search.worldcat.org/search?q={query}",
  },
  {
    id: "open-library",
    label: "Open Library",
    url_template: "https://openlibrary.org/search?q={query}",
  },
  {
    id: "libby",
    label: "Libby",
    url_template: "https://libbyapp.com/search/query-{query}/page-1",
  },
  {
    id: "bookshop",
    label: "Bookshop.org",
    url_template: "https://bookshop.org/beta-search?keywords={query}",
  },
];

const SAMPLE_VALUES: Record<ExternalLinkPlaceholder, string> = {
  isbn: "9780143127741",
  isbn13: "9780143127741",
  isbn10: "0143127748",
  title: "Piranesi",
  author: "Susanna Clarke",
  query: "Piranesi Susanna Clarke",
};

const WHITESPACE_OR_CONTROL_RE = /[\s\u0000-\u001f\u007f]/;
const SAFE_ID_RE = /[^a-z0-9_-]+/g;

function cleanString(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function createExternalLinkId(
  label: string,
  existingIds: ReadonlySet<string> = new Set(),
): string {
  const baseSlug =
    label
      .trim()
      .toLowerCase()
      .replace(SAFE_ID_RE, "-")
      .replace(/^[-_]+|[-_]+$/g, "")
      .slice(0, MAX_EXTERNAL_LINK_ID_LENGTH) || "link";
  let candidate = baseSlug;
  let suffix = 2;
  while (existingIds.has(candidate)) {
    const suffixText = `-${suffix}`;
    candidate = `${baseSlug.slice(0, MAX_EXTERNAL_LINK_ID_LENGTH - suffixText.length)}${suffixText}`;
    suffix += 1;
  }
  return candidate;
}

export function validateExternalLinkTemplate(
  rawLabel: unknown,
  rawUrlTemplate: unknown,
): ExternalLinkValidationResult {
  const label = cleanString(rawLabel);
  if (!label) {
    return {
      ok: false,
      error: "Enter a label for the external link (for example, Local Public Library).",
    };
  }
  if (label.length > MAX_EXTERNAL_LINK_LABEL_LENGTH) {
    return {
      ok: false,
      error: `Link label must be ${MAX_EXTERNAL_LINK_LABEL_LENGTH} characters or fewer.`,
    };
  }

  const urlTemplate = cleanString(rawUrlTemplate);
  if (!urlTemplate) {
    return {
      ok: false,
      error:
        "Enter an https:// URL template containing at least one placeholder such as {isbn}, {title}, {author}, or {query}.",
    };
  }
  if (urlTemplate.length > MAX_EXTERNAL_LINK_URL_LENGTH) {
    return {
      ok: false,
      error: `URL template must be ${MAX_EXTERNAL_LINK_URL_LENGTH} characters or fewer.`,
    };
  }
  if (WHITESPACE_OR_CONTROL_RE.test(urlTemplate)) {
    return {
      ok: false,
      error:
        "URL template must not contain spaces or control characters. Use placeholders like {title} or {query} instead.",
    };
  }
  if (!urlTemplate.toLowerCase().startsWith("https://")) {
    return {
      ok: false,
      error:
        "URL template must start with https:// (http, javascript, and data URLs are not allowed).",
    };
  }

  const hasPlaceholder = SUPPORTED_EXTERNAL_LINK_PLACEHOLDERS.some((token) =>
    urlTemplate.includes(`{${token}}`),
  );
  if (!hasPlaceholder) {
    return {
      ok: false,
      error:
        "URL template must include at least one supported placeholder: {isbn}, {isbn13}, {isbn10}, {title}, {author}, or {query}.",
    };
  }

  let sampleUrl = urlTemplate;
  for (const token of SUPPORTED_EXTERNAL_LINK_PLACEHOLDERS) {
    sampleUrl = sampleUrl.replaceAll(
      `{${token}}`,
      encodeURIComponent(SAMPLE_VALUES[token]),
    );
  }

  let parsed: URL;
  try {
    parsed = new URL(sampleUrl);
  } catch {
    return {
      ok: false,
      error:
        "Enter a valid https:// URL template (for example, https://search.worldcat.org/search?q={query}).",
    };
  }

  if (parsed.protocol !== "https:") {
    return {
      ok: false,
      error: "URL template must use the https:// scheme.",
    };
  }
  if (parsed.username || parsed.password) {
    return {
      ok: false,
      error:
        "URL template must not include embedded credentials (username or password).",
    };
  }
  if (!parsed.hostname || !parsed.hostname.includes(".")) {
    return {
      ok: false,
      error: "Enter a valid https:// URL template with a full domain name.",
    };
  }

  return {
    ok: true,
    label,
    url_template: urlTemplate,
  };
}

export function normalizeExternalLinkTemplates(
  raw: unknown,
): ExternalLinkTemplate[] {
  if (!Array.isArray(raw)) return [];
  const result: ExternalLinkTemplate[] = [];
  const seenIds = new Set<string>();
  for (const entry of raw) {
    if (result.length >= MAX_EXTERNAL_LINK_TEMPLATES) break;
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    const validation = validateExternalLinkTemplate(
      record.label,
      record.url_template,
    );
    if (!validation.ok) continue;
    const rawId = cleanString(record.id)
      .toLowerCase()
      .replace(SAFE_ID_RE, "-")
      .replace(/^[-_]+|[-_]+$/g, "")
      .slice(0, MAX_EXTERNAL_LINK_ID_LENGTH);
    const id =
      rawId && !seenIds.has(rawId)
        ? rawId
        : createExternalLinkId(rawId || validation.label, seenIds);
    seenIds.add(id);
    result.push({
      id,
      label: validation.label,
      url_template: validation.url_template,
      enabled: record.enabled !== false,
    });
  }
  return result;
}

export function buildExternalLinkUrl(
  template: string,
  book: ExternalLinkBook,
): string | null {
  const urlTemplate = cleanString(template);
  if (
    !urlTemplate ||
    WHITESPACE_OR_CONTROL_RE.test(urlTemplate) ||
    !urlTemplate.toLowerCase().startsWith("https://")
  ) {
    return null;
  }

  const explicitIsbn13 = cleanString(book.isbn13);
  const explicitIsbn10 = cleanString(book.isbn10);
  const fallbackIsbn = cleanString(book.isbn);
  const isbn = explicitIsbn13 || explicitIsbn10 || fallbackIsbn;

  let isbn13 = explicitIsbn13;
  let isbn10 = explicitIsbn10;
  if (fallbackIsbn && (!isbn13 || !isbn10)) {
    const normalizedFallback = normalizeIsbnIdentifier(fallbackIsbn);
    const canonicalFallback = canonicalIsbn(normalizedFallback);
    if (canonicalFallback) {
      if (!isbn13) {
        isbn13 = canonicalFallback;
      }
      if (!isbn10) {
        isbn10 =
          normalizedFallback.length === 10
            ? normalizedFallback
            : isbn10FromCanonicalIsbn13(canonicalFallback);
      }
    }
  }
  const title = cleanString(book.title);
  const author = cleanString(book.author);
  const query = [title, author].filter(Boolean).join(" ").trim();

  const values: Record<ExternalLinkPlaceholder, string> = {
    isbn,
    isbn13,
    isbn10,
    title,
    author,
    query,
  };

  let usedAnyPlaceholder = false;
  let expanded = urlTemplate;
  for (const token of SUPPORTED_EXTERNAL_LINK_PLACEHOLDERS) {
    const marker = `{${token}}`;
    if (!expanded.includes(marker)) continue;
    usedAnyPlaceholder = true;
    const value = values[token];
    if (!value) return null;
    expanded = expanded.replaceAll(marker, encodeURIComponent(value));
  }

  if (!usedAnyPlaceholder) return null;

  try {
    const parsed = new URL(expanded);
    if (
      parsed.protocol !== "https:" ||
      !parsed.hostname ||
      !parsed.hostname.includes(".") ||
      parsed.username ||
      parsed.password
    ) {
      return null;
    }
    return parsed.href;
  } catch {
    return null;
  }
}

export function resolveExternalLinksForBook(
  templates: readonly ExternalLinkTemplate[] | null | undefined,
  book: ExternalLinkBook,
): ResolvedExternalLink[] {
  if (!Array.isArray(templates) || templates.length === 0) return [];
  const resolved: ResolvedExternalLink[] = [];
  for (const template of templates) {
    if (!template || !template.enabled) continue;
    const href = buildExternalLinkUrl(template.url_template, book);
    if (!href) continue;
    resolved.push({
      id: template.id,
      label: template.label,
      href,
    });
  }
  return resolved;
}
