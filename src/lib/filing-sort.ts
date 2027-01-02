const FILING_COLLATOR = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "base",
});

const RAW_FALLBACK_COLLATOR = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "variant",
});

const LEADING_PUNCTUATION_RE = /^[\p{P}\u0060\s]+/u;
const LEADING_ENGLISH_ARTICLE_RE = /^(?:the|an|a)\s+(.+)$/i;
const MULTI_AUTHOR_SEPARATOR_RE = /\s*[&;|]\s*|\s+and\s+/i;
const ROLE_NOTE_RE = /\([^)]*\)|\[[^\]]*\]/g;
const ET_AL_RE = /,?\s*\bet\s+al\b\.?/i;

// Matches _STORYGRAPH_AUTHOR_SUFFIXES in engine/afterword_engine/ingestion.py
const AUTHOR_SUFFIXES = new Set<string>([
  "jr",
  "sr",
  "ii",
  "iii",
  "iv",
  "v",
  "vi",
  "vii",
  "viii",
  "phd",
  "md",
]);

// Matches _SURNAME_PARTICLES in engine/afterword_engine/ingestion.py
const SURNAME_PARTICLES = new Set<string>([
  "da",
  "de",
  "del",
  "della",
  "di",
  "du",
  "la",
  "le",
  "st",
  "st.",
  "van",
  "von",
]);

export type FilingTitleSource = {
  title?: string | null;
};

export type FilingAuthorSource = {
  title?: string | null;
  author?: string | null;
};

function cleanSingleLine(value: string | null | undefined): string {
  if (typeof value !== "string") return "";
  return value.replace(/\s+/g, " ").trim();
}

function isAuthorSuffix(token: string): boolean {
  const normalized = token.replace(/\.+$/, "").toLowerCase();
  return normalized.length > 0 && AUTHOR_SUFFIXES.has(normalized);
}

function isSurnameParticle(token: string): boolean {
  return SURNAME_PARTICLES.has(token.toLowerCase());
}

function formatUninvertedAuthorName(name: string, explicitSuffix = ""): string {
  const tokens = name.split(" ").filter(Boolean);
  if (tokens.length === 0) return "";

  const detachedSuffixes: string[] = [];
  while (tokens.length > 1 && isAuthorSuffix(tokens[tokens.length - 1])) {
    detachedSuffixes.unshift(tokens.pop()!);
  }
  if (explicitSuffix) {
    detachedSuffixes.push(explicitSuffix);
  }
  const suffix = detachedSuffixes.join(" ");

  if (tokens.length === 1) {
    return suffix ? `${tokens[0]}, ${suffix}` : tokens[0];
  }

  let surnameStart = tokens.length - 1;
  while (surnameStart > 0 && isSurnameParticle(tokens[surnameStart - 1])) {
    surnameStart -= 1;
  }

  const surname = tokens.slice(surnameStart).join(" ");
  const given = tokens.slice(0, surnameStart).join(" ");

  if (!given) {
    return suffix ? `${surname}, ${suffix}` : surname;
  }
  return suffix ? `${surname}, ${given}, ${suffix}` : `${surname}, ${given}`;
}

export function computeTitleFilingKey(title: string | null | undefined): string {
  const trimmed = cleanSingleLine(title);
  if (!trimmed) return "";

  const withoutLeadingPunct = trimmed.replace(LEADING_PUNCTUATION_RE, "");
  if (!withoutLeadingPunct) return trimmed;

  const articleMatch = LEADING_ENGLISH_ARTICLE_RE.exec(withoutLeadingPunct);
  if (!articleMatch) return withoutLeadingPunct;

  const afterArticle = articleMatch[1].trim();
  if (!afterArticle) return trimmed;

  const normalizedRemainder = afterArticle.replace(LEADING_PUNCTUATION_RE, "");
  return normalizedRemainder || trimmed;
}

export function computeAuthorFilingKey(author: string | null | undefined): string {
  const trimmed = cleanSingleLine(
    cleanSingleLine(author).replace(ROLE_NOTE_RE, " ").replace(ET_AL_RE, ""),
  );
  if (!trimmed) return "";

  const primary =
    trimmed
      .split(MULTI_AUTHOR_SEPARATOR_RE)
      .map((part) => part.trim())
      .find((part) => part.length > 0) ?? trimmed;

  if (primary.includes(",")) {
    const parts = primary
      .split(",")
      .map((part) => part.trim())
      .filter((part) => part.length > 0);
    if (parts.length === 0) return "";
    if (parts.length === 1) {
      return formatUninvertedAuthorName(parts[0]);
    }
    if (parts.length === 2) {
      if (isAuthorSuffix(parts[1])) {
        return formatUninvertedAuthorName(parts[0], parts[1]);
      }
      // "Neil Gaiman, Terry Pratchett" is two authors, not an inverted name.
      const surname = parts[0].split(" ");
      if (
        surname.length > 1 &&
        parts[1].includes(" ") &&
        !isSurnameParticle(surname[0])
      ) {
        return formatUninvertedAuthorName(parts[0]);
      }
      return `${parts[0]}, ${parts[1]}`;
    }
    if (parts.length === 3) {
      if (isAuthorSuffix(parts[2])) {
        return `${parts[0]}, ${parts[1]}, ${parts[2]}`;
      }
      if (isAuthorSuffix(parts[1])) {
        return `${parts[0]}, ${parts[2]}, ${parts[1]}`;
      }
    }
    return formatUninvertedAuthorName(parts[0]);
  }

  return formatUninvertedAuthorName(primary);
}

// Sorting asks for each key many times, and deriving one takes several regexes.
function memoize(
  computeKey: (value: string) => string,
): (value: string | null | undefined) => string {
  const keys = new Map<string, string>();
  return (value) => {
    const raw = value ?? "";
    let key = keys.get(raw);
    if (key === undefined) keys.set(raw, (key = computeKey(raw)));
    return key;
  };
}

const titleKey = memoize(computeTitleFilingKey);
const authorKey = memoize(computeAuthorFilingKey);

/** Order by filing key only, with empty values last. */
function compareFilingKeys(leftKey: string, rightKey: string): number {
  if (!leftKey || !rightKey) return Number(!leftKey) - Number(!rightKey);
  return FILING_COLLATOR.compare(leftKey, rightKey);
}

export function compareTitlesForFiling(
  left: string | null | undefined,
  right: string | null | undefined,
): number {
  return (
    compareFilingKeys(titleKey(left), titleKey(right)) ||
    RAW_FALLBACK_COLLATOR.compare(left ?? "", right ?? "")
  );
}

export function compareAuthorsForFiling(
  left: string | null | undefined,
  right: string | null | undefined,
): number {
  return (
    compareFilingKeys(authorKey(left), authorKey(right)) ||
    RAW_FALLBACK_COLLATOR.compare(left ?? "", right ?? "")
  );
}

export function compareByFilingTitle(
  left: FilingTitleSource,
  right: FilingTitleSource,
): number {
  return compareTitlesForFiling(left.title, right.title);
}

export function compareByFilingAuthor(
  left: FilingAuthorSource,
  right: FilingAuthorSource,
): number {
  // Title before spelling, so "Ann Lee" and "Lee, Ann" file as one author.
  return (
    compareFilingKeys(authorKey(left.author), authorKey(right.author)) ||
    compareTitlesForFiling(left.title, right.title) ||
    RAW_FALLBACK_COLLATOR.compare(left.author ?? "", right.author ?? "")
  );
}
