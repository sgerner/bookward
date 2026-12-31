import type { ClipboardWriter } from "#lib/api-token-clipboard.js";

export type CitationStyle = "apa" | "mla" | "chicago" | "bibtex";
export type BibliographyStyle = Exclude<CitationStyle, "bibtex">;
export type ReferenceExportFormat = "bibtex" | "ris";

export type CitationBookInput = {
  title?: string | null;
  author?: string | null;
  additional_authors?: string | null;
  translator?: string | null;
  publisher?: string | null;
  imprint?: string | null;
  isbn?: string | null;
  isbn13?: string | null;
  isbn10?: string | null;
  release_date?: string | null;
  published_on?: string | null;
  first_publication_year?: number | null;
  note?: string | null;
};

export type CitationActionStatus = {
  error: boolean;
  message: string;
};

export const CITATION_STYLE_LABELS: Record<CitationStyle, string> = {
  apa: "APA (7th)",
  mla: "MLA (9th)",
  chicago: "Chicago (17th)",
  bibtex: "BibTeX",
};

export const CITATION_COPY_FAILURE_MESSAGE =
  "Copy failed. Check clipboard permissions and try again.";

export const REFERENCE_DOWNLOAD_FAILURE_MESSAGE =
  "Download failed. Your browser could not start the file download.";

type ParsedAuthor = {
  given: string;
  family: string;
  literal: string;
};

const TITLE_ARTICLES = new Set(["a", "an", "the"]);

function normalizeInlineText(raw: string | null | undefined): string {
  if (typeof raw !== "string") return "";
  return raw.replace(/[\r\n\t]+/g, " ").replace(/ {2,}/g, " ").trim();
}

function splitAuthorList(raw: string | null | undefined): string[] {
  const cleaned = normalizeInlineText(raw);
  if (!cleaned) return [];
  // Semicolons and explicit " and " / " & " always separate authors.
  if (cleaned.includes(";")) {
    return cleaned
      .split(";")
      .map((part) => part.trim())
      .filter(Boolean);
  }
  const byConjunction = cleaned
    .split(/\s+(?:and|&)\s+/i)
    .map((part) => part.trim())
    .filter(Boolean);
  if (byConjunction.length > 1) {
    // Handle Oxford comma lists like "Alice Smith, Bob Jones, and Carol Lee".
    const expanded: string[] = [];
    for (let i = 0; i < byConjunction.length; i += 1) {
      const segment = byConjunction[i].replace(/,\s*$/, "").trim();
      if (!segment) continue;
      if (i === 0 && segment.includes(",")) {
        const commaParts = segment
          .split(",")
          .map((p) => p.trim())
          .filter(Boolean);
        // Only split on commas when every piece looks like a full name (contains whitespace).
        if (commaParts.length > 1 && commaParts.every((p) => p.includes(" "))) {
          expanded.push(...commaParts);
          continue;
        }
      }
      expanded.push(segment);
    }
    return expanded;
  }
  return [cleaned];
}

export function extractAuthors(book: CitationBookInput): string[] {
  const combined: string[] = [];
  const seen = new Set<string>();

  const pushUnique = (name: string) => {
    const cleaned = normalizeInlineText(name);
    if (!cleaned) return;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    combined.push(cleaned);
  };

  for (const name of splitAuthorList(book.author)) {
    pushUnique(name);
  }
  if (book.additional_authors) {
    const rawExtra = normalizeInlineText(book.additional_authors);
    if (rawExtra) {
      const pieces = rawExtra.includes(";")
        ? rawExtra.split(";")
        : rawExtra.split(/,|\s+(?:and|&)\s+/i);
      for (const piece of pieces) {
        pushUnique(piece);
      }
    }
  }
  return combined;
}

function parseAuthorName(name: string): ParsedAuthor {
  const cleaned = normalizeInlineText(name);
  if (!cleaned) {
    return { given: "", family: "", literal: "" };
  }
  const commaIdx = cleaned.indexOf(",");
  if (commaIdx !== -1) {
    const family = cleaned.slice(0, commaIdx).trim();
    const given = cleaned.slice(commaIdx + 1).trim();
    if (family && given) {
      return { given, family, literal: cleaned };
    }
  }
  const parts = cleaned.split(" ").filter(Boolean);
  if (parts.length === 1) {
    return { given: "", family: parts[0], literal: cleaned };
  }
  const family = parts[parts.length - 1];
  const given = parts.slice(0, -1).join(" ");
  return { given, family, literal: cleaned };
}

function formatInitials(given: string): string {
  return given
    .split(/[\s-]+/)
    .filter(Boolean)
    .map((part) => {
      const trimmed = part.replace(/\.+$/, "");
      if (!trimmed) return "";
      const firstChar = Array.from(trimmed)[0];
      return firstChar ? `${firstChar.toUpperCase()}.` : "";
    })
    .filter(Boolean)
    .join(" ");
}

function formatAuthorInverted(author: ParsedAuthor): string {
  if (!author.given) return author.family || author.literal;
  return `${author.family}, ${author.given}`;
}

function formatAuthorDirect(author: ParsedAuthor): string {
  if (!author.given) return author.family || author.literal;
  return `${author.given} ${author.family}`;
}

function formatAuthorApa(author: ParsedAuthor): string {
  if (!author.given) return author.family || author.literal;
  const initials = formatInitials(author.given);
  return initials ? `${author.family}, ${initials}` : author.family;
}

function ensureTerminalPeriod(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return "";
  if (/[.!?]$/.test(trimmed)) return trimmed;
  return `${trimmed}.`;
}

export function resolveCitationTitle(book: CitationBookInput): string {
  return normalizeInlineText(book.title) || "Untitled";
}

export function resolveCitationIsbn(book: CitationBookInput): string {
  const candidates = [book.isbn13, book.isbn10, book.isbn];
  for (const raw of candidates) {
    const cleaned = normalizeInlineText(raw);
    if (cleaned) return cleaned;
  }
  return "";
}

export function resolveCitationYear(book: CitationBookInput): string {
  const dateCandidates = [book.release_date, book.published_on];
  for (const raw of dateCandidates) {
    const cleaned = normalizeInlineText(raw);
    if (!cleaned) continue;
    const match = /\b(\d{4})\b/.exec(cleaned);
    if (match) return match[1];
  }
  if (
    typeof book.first_publication_year === "number" &&
    Number.isInteger(book.first_publication_year) &&
    book.first_publication_year >= 1000 &&
    book.first_publication_year <= 9999
  ) {
    return String(book.first_publication_year);
  }
  return "";
}

function formatApaAuthorList(authors: ParsedAuthor[]): string {
  if (authors.length === 0) return "";
  const formatted = authors.map(formatAuthorApa);
  if (formatted.length === 1) return formatted[0];
  if (formatted.length === 2) return `${formatted[0]}, & ${formatted[1]}`;
  if (formatted.length <= 20) {
    return `${formatted.slice(0, -1).join(", ")}, & ${formatted[formatted.length - 1]}`;
  }
  return `${formatted.slice(0, 19).join(", ")}, ... ${formatted[formatted.length - 1]}`;
}

function formatMlaAuthorList(authors: ParsedAuthor[]): string {
  if (authors.length === 0) return "";
  if (authors.length === 1) return formatAuthorInverted(authors[0]);
  if (authors.length === 2) {
    return `${formatAuthorInverted(authors[0])}, and ${formatAuthorDirect(authors[1])}`;
  }
  return `${formatAuthorInverted(authors[0])}, et al.`;
}

function formatChicagoAuthorList(authors: ParsedAuthor[]): string {
  if (authors.length === 0) return "";
  if (authors.length === 1) return formatAuthorInverted(authors[0]);
  if (authors.length === 2) {
    return `${formatAuthorInverted(authors[0])}, and ${formatAuthorDirect(authors[1])}`;
  }
  if (authors.length <= 10) {
    const rest = authors.slice(1, -1).map(formatAuthorDirect);
    const last = formatAuthorDirect(authors[authors.length - 1]);
    return `${formatAuthorInverted(authors[0])}, ${rest.join(", ")}, and ${last}`;
  }
  const firstSeven = [
    formatAuthorInverted(authors[0]),
    ...authors.slice(1, 7).map(formatAuthorDirect),
  ];
  return `${firstSeven.join(", ")}, et al.`;
}

function formatApaTranslator(translatorRaw: string): string {
  const parsed = parseAuthorName(translatorRaw);
  if (!parsed.given) return parsed.family || parsed.literal;
  const initials = formatInitials(parsed.given);
  return initials ? `${initials} ${parsed.family}` : parsed.literal;
}

export function formatApaCitation(book: CitationBookInput): string {
  const title = resolveCitationTitle(book);
  const authors = extractAuthors(book).map(parseAuthorName);
  const year = resolveCitationYear(book) || "n.d.";
  const translator = normalizeInlineText(book.translator);
  const publisher = normalizeInlineText(book.publisher);

  const titlePart = translator
    ? `${title} (${formatApaTranslator(translator)}, Trans.).`
    : ensureTerminalPeriod(title);
  const publisherSuffix = publisher ? ` ${ensureTerminalPeriod(publisher)}` : "";

  if (authors.length === 0) {
    return `${titlePart} (${year}).${publisherSuffix}`;
  }
  const authorText = ensureTerminalPeriod(formatApaAuthorList(authors));
  return `${authorText} (${year}). ${titlePart}${publisherSuffix}`;
}

export function formatMlaCitation(book: CitationBookInput): string {
  const title = resolveCitationTitle(book);
  const authors = extractAuthors(book).map(parseAuthorName);
  const year = resolveCitationYear(book);
  const translator = normalizeInlineText(book.translator);
  const publisher = normalizeInlineText(book.publisher);

  const parts: string[] = [];
  if (authors.length > 0) {
    parts.push(ensureTerminalPeriod(formatMlaAuthorList(authors)));
  }
  parts.push(ensureTerminalPeriod(title));
  if (translator) {
    parts.push(ensureTerminalPeriod(`Translated by ${translator}`));
  }
  if (publisher && year) {
    parts.push(`${publisher}, ${year}.`);
  } else if (publisher) {
    parts.push(ensureTerminalPeriod(publisher));
  } else if (year) {
    parts.push(`${year}.`);
  }
  return parts.join(" ");
}

export function formatChicagoCitation(book: CitationBookInput): string {
  const title = resolveCitationTitle(book);
  const authors = extractAuthors(book).map(parseAuthorName);
  const year = resolveCitationYear(book);
  const translator = normalizeInlineText(book.translator);
  const publisher = normalizeInlineText(book.publisher);

  const parts: string[] = [];
  if (authors.length > 0) {
    parts.push(ensureTerminalPeriod(formatChicagoAuthorList(authors)));
  }
  parts.push(ensureTerminalPeriod(title));
  if (translator) {
    parts.push(ensureTerminalPeriod(`Translated by ${translator}`));
  }
  if (publisher && year) {
    parts.push(`${publisher}, ${year}.`);
  } else if (publisher) {
    parts.push(ensureTerminalPeriod(publisher));
  } else if (year) {
    parts.push(`${year}.`);
  }
  return parts.join(" ");
}

export function escapeBibtexValue(value: string): string {
  const cleaned = normalizeInlineText(value);
  let escaped = "";
  for (const ch of cleaned) {
    switch (ch) {
      case "\\":
        escaped += "\\textbackslash{}";
        break;
      case "{":
        escaped += "\\{";
        break;
      case "}":
        escaped += "\\}";
        break;
      case "%":
        escaped += "\\%";
        break;
      case "&":
        escaped += "\\&";
        break;
      case "$":
        escaped += "\\$";
        break;
      case "#":
        escaped += "\\#";
        break;
      case "_":
        escaped += "\\_";
        break;
      case "~":
        escaped += "\\textasciitilde{}";
        break;
      case "^":
        escaped += "\\textasciicircum{}";
        break;
      default:
        escaped += ch;
        break;
    }
  }
  return escaped;
}

function toAsciiSlugPart(raw: string): string {
  return raw
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "");
}

function firstTitleKeyword(title: string): string {
  const words = title
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean);
  for (const word of words) {
    if (!TITLE_ARTICLES.has(word)) return word;
  }
  return words[0] ?? "book";
}

function disambiguationSuffix(index: number): string {
  // 0 -> "a", 1 -> "b", ..., 25 -> "z", 26 -> "aa", ...
  let n = index;
  let suffix = "";
  while (n >= 0) {
    suffix = String.fromCharCode(97 + (n % 26)) + suffix;
    n = Math.floor(n / 26) - 1;
  }
  return suffix;
}

export function generateBibtexKey(
  book: CitationBookInput,
  usedKeys?: Set<string>,
): string {
  const authors = extractAuthors(book).map(parseAuthorName);
  const authorToken =
    authors.length > 0
      ? toAsciiSlugPart(authors[0].family || authors[0].literal) || "anon"
      : "anon";
  const yearToken = resolveCitationYear(book) || "nd";
  const titleToken = firstTitleKeyword(resolveCitationTitle(book));
  const baseKey = `${authorToken}${yearToken}${titleToken}`;

  if (!usedKeys) {
    return baseKey;
  }
  if (!usedKeys.has(baseKey)) {
    usedKeys.add(baseKey);
    return baseKey;
  }
  let idx = 0;
  let candidate = `${baseKey}${disambiguationSuffix(idx)}`;
  while (usedKeys.has(candidate)) {
    idx += 1;
    candidate = `${baseKey}${disambiguationSuffix(idx)}`;
  }
  usedKeys.add(candidate);
  return candidate;
}

export function formatBibtexEntry(
  book: CitationBookInput,
  usedKeys?: Set<string>,
): string {
  const key = generateBibtexKey(book, usedKeys);
  const title = resolveCitationTitle(book);
  const authors = extractAuthors(book).map(parseAuthorName);
  const year = resolveCitationYear(book);
  const isbn = resolveCitationIsbn(book);
  const publisher = normalizeInlineText(book.publisher);
  const translator = normalizeInlineText(book.translator);
  const note = normalizeInlineText(book.note);

  const fields: string[] = [];
  if (authors.length > 0) {
    const bibAuthors = authors
      .map((author) => escapeBibtexValue(formatAuthorInverted(author)))
      .join(" and ");
    fields.push(`  author = {${bibAuthors}}`);
  }
  fields.push(`  title = {{${escapeBibtexValue(title)}}}`);
  if (year) {
    fields.push(`  year = {${year}}`);
  }
  if (publisher) {
    fields.push(`  publisher = {${escapeBibtexValue(publisher)}}`);
  }
  if (isbn) {
    fields.push(`  isbn = {${escapeBibtexValue(isbn)}}`);
  }
  if (translator) {
    fields.push(`  translator = {${escapeBibtexValue(translator)}}`);
  }
  if (note) {
    fields.push(`  note = {${escapeBibtexValue(note)}}`);
  }
  return `@book{${key},\n${fields.join(",\n")}\n}`;
}

export function formatBibtexLibrary(books: readonly CitationBookInput[]): string {
  if (books.length === 0) return "";
  const usedKeys = new Set<string>();
  return `${books.map((book) => formatBibtexEntry(book, usedKeys)).join("\n\n")}\n`;
}

export function formatRisEntry(book: CitationBookInput): string {
  const title = resolveCitationTitle(book);
  const authors = extractAuthors(book).map(parseAuthorName);
  const year = resolveCitationYear(book);
  const isbn = resolveCitationIsbn(book);
  const publisher = normalizeInlineText(book.publisher);
  const translator = normalizeInlineText(book.translator);
  const note = normalizeInlineText(book.note);

  const lines: string[] = ["TY  - BOOK", `TI  - ${title}`];
  for (const author of authors) {
    lines.push(`AU  - ${formatAuthorInverted(author)}`);
  }
  if (translator) {
    lines.push(`A2  - ${formatAuthorInverted(parseAuthorName(translator))}`);
    lines.push("DP  - Bookward");
  }
  if (year) {
    lines.push(`PY  - ${year}`);
  }
  if (publisher) {
    lines.push(`PB  - ${publisher}`);
  }
  if (isbn) {
    lines.push(`SN  - ${isbn}`);
  }
  if (note) {
    lines.push(`N1  - ${note}`);
  }
  lines.push("ER  - ");
  return lines.join("\r\n");
}

export function formatRisLibrary(books: readonly CitationBookInput[]): string {
  if (books.length === 0) return "";
  return `${books.map((book) => formatRisEntry(book)).join("\r\n\r\n")}\r\n`;
}

export function formatCitation(
  book: CitationBookInput,
  style: CitationStyle,
): string {
  switch (style) {
    case "apa":
      return formatApaCitation(book);
    case "mla":
      return formatMlaCitation(book);
    case "chicago":
      return formatChicagoCitation(book);
    case "bibtex":
      return formatBibtexEntry(book);
  }
}

export function formatBibliography(
  books: readonly CitationBookInput[],
  style: BibliographyStyle = "apa",
): string {
  if (books.length === 0) return "";
  return books.map((book) => formatCitation(book, style)).join("\n\n");
}

export function slugifyExportName(
  name: string,
  fallback = "bookward-references",
): string {
  const normalized = name
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64)
    .replace(/-+$/, "");
  return normalized || fallback;
}

export function buildReferenceExportFilename(
  name: string,
  format: ReferenceExportFormat,
  date: Date = new Date(),
): string {
  const slug = slugifyExportName(name);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  const ext = format === "bibtex" ? "bib" : "ris";
  return `${slug}-${year}-${month}-${day}.${ext}`;
}

export async function copyCitationText(
  text: string,
  successMessage: string,
  clipboard: ClipboardWriter | undefined,
): Promise<CitationActionStatus> {
  if (!text.trim() || !clipboard) {
    return { error: true, message: CITATION_COPY_FAILURE_MESSAGE };
  }
  try {
    await clipboard.writeText(text);
    return { error: false, message: successMessage };
  } catch {
    return { error: true, message: CITATION_COPY_FAILURE_MESSAGE };
  }
}

export type DownloadDocumentLike = {
  createElement: (tag: "a") => HTMLAnchorElement;
  body: Pick<HTMLElement, "appendChild"> | null;
};

export type DownloadUrlLike = {
  createObjectURL: (blob: Blob) => string;
  revokeObjectURL: (url: string) => void;
};

export function downloadReferenceFile(options: {
  content: string;
  filename: string;
  format: ReferenceExportFormat;
  itemCount: number;
  doc?: DownloadDocumentLike;
  urlApi?: DownloadUrlLike;
}): CitationActionStatus {
  const { content, filename, format, itemCount } = options;
  if (!content.trim() || itemCount <= 0) {
    return { error: true, message: REFERENCE_DOWNLOAD_FAILURE_MESSAGE };
  }
  const doc: DownloadDocumentLike | undefined =
    options.doc ?? (typeof document !== "undefined" ? document : undefined);
  const urlApi =
    options.urlApi ?? (typeof URL !== "undefined" ? URL : undefined);
  if (
    !doc ||
    !doc.body ||
    !urlApi ||
    typeof urlApi.createObjectURL !== "function" ||
    typeof urlApi.revokeObjectURL !== "function"
  ) {
    return { error: true, message: REFERENCE_DOWNLOAD_FAILURE_MESSAGE };
  }

  const mimeType =
    format === "bibtex"
      ? "application/x-bibtex;charset=utf-8"
      : "application/x-research-info-systems;charset=utf-8";
  const blob = new Blob([content], { type: mimeType });
  const objectUrl = urlApi.createObjectURL(blob);
  const link = doc.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  link.style.display = "none";
  doc.body.appendChild(link);
  try {
    link.click();
  } catch {
    return { error: true, message: REFERENCE_DOWNLOAD_FAILURE_MESSAGE };
  } finally {
    link.remove();
    urlApi.revokeObjectURL(objectUrl);
  }
  const formatLabel = format === "bibtex" ? "BibTeX (.bib)" : "RIS (.ris)";
  const noun = itemCount === 1 ? "book" : "books";
  return {
    error: false,
    message: `Downloaded ${formatLabel} for ${itemCount} ${noun}.`,
  };
}
