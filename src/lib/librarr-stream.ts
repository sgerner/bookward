export type LibrarrResult = Record<string, unknown>;
export type LibrarrMediaType = 'ebook' | 'audiobook';
export type LibrarrSearchState = 'idle' | 'searching' | 'ready' | 'error';

function isRecord(value: unknown): value is LibrarrResult {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value));
}

function extractResults(payload: unknown): LibrarrResult[] {
  let values: unknown = payload;
  if (isRecord(payload)) {
    for (const key of ['results', 'items', 'books', 'data']) {
      if (key in payload) {
        values = payload[key];
        break;
      }
    }
  }
  if (!Array.isArray(values)) return [];
  return values
    .slice(0, 50)
    .filter(isRecord)
    .filter((result) => {
      try {
        return JSON.stringify(result).length <= 25_000;
      } catch {
        return false;
      }
    });
}

export function parseFrame(frame: string): { event: string; data: string } | null {
  let event = 'message';
  const data: string[] = [];
  for (const line of frame.split(/\r\n|\r|\n/)) {
    if (!line || line.startsWith(':')) continue;
    const separator = line.indexOf(':');
    const field = separator < 0 ? line : line.slice(0, separator);
    const value = separator < 0 ? '' : line.slice(separator + 1).replace(/^ /, '');
    if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
  }
  return data.length || event === 'complete' || event === 'error'
    ? { event, data: data.join('\n') }
    : null;
}

export function parseStreamErrorMessage(data: string): string {
  const trimmed = data.trim();
  if (!trimmed) return 'Librarr search failed.';
  try {
    const payload: unknown = JSON.parse(trimmed);
    if (typeof payload === 'string' && payload.trim()) return payload.trim();
    if (isRecord(payload)) {
      for (const key of ['message', 'error', 'detail']) {
        const value = payload[key];
        if (typeof value === 'string' && value.trim()) return value.trim();
      }
    }
    return 'Librarr search failed.';
  } catch {
    return trimmed.startsWith('{') || trimmed.startsWith('[')
      ? 'Librarr search failed.'
      : trimmed;
  }
}

export function resolveLibrarrResultFormat(
  result: LibrarrResult,
  searchedMediaType: LibrarrMediaType,
): string {
  for (const key of ['media_type', 'format', 'type']) {
    const value = result[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
    if (typeof value === 'number') return String(value);
    if (Array.isArray(value)) {
      const values = value
        .filter((item) => typeof item === 'string' || typeof item === 'number')
        .map(String)
        .filter(Boolean);
      if (values.length) return values.join(', ');
    }
    if (value && typeof value === 'object') {
      for (const nestedKey of ['url', 'href', 'name', 'title']) {
        const nested = (value as Record<string, unknown>)[nestedKey];
        if (typeof nested === 'string' && nested.trim()) return nested.trim();
      }
    }
  }
  return searchedMediaType;
}

function readLibrarrResultField(
  result: LibrarrResult,
  keys: readonly string[],
  fallback: string,
): string {
  for (const key of keys) {
    const value = result[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
    if (typeof value === 'number') return String(value);
    if (Array.isArray(value)) {
      const values = value
        .filter((item) => typeof item === 'string' || typeof item === 'number')
        .map(String)
        .filter(Boolean);
      if (values.length) return values.join(', ');
    }
    if (value && typeof value === 'object') {
      for (const nestedKey of ['url', 'href', 'name', 'title']) {
        const nested = (value as Record<string, unknown>)[nestedKey];
        if (typeof nested === 'string' && nested.trim()) return nested.trim();
      }
    }
  }
  return fallback;
}

export function librarrResultIdentity(
  result: LibrarrResult,
  searchedMediaType: LibrarrMediaType,
): string {
  const title = readLibrarrResultField(result, ['title', 'name'], 'Untitled result');
  const author = readLibrarrResultField(result, ['author', 'authors', 'artist'], 'Author unavailable');
  const format = resolveLibrarrResultFormat(result, searchedMediaType);
  const raw = readLibrarrResultField(
    result,
    ['id', 'guid', 'isbn', 'asin'],
    `${title}-${author}-${format}`,
  )
    .trim()
    .toLocaleLowerCase();
  return `${searchedMediaType}:${raw}`;
}

export interface LibrarrAttributedBook {
  title: string;
  author?: string | null;
}

const DERIVATIVE_EDITION_MARKER =
  /\b(?:study\s+guide|workbook|sparknotes|cliffnotes|cliffsnotes|book\s+summary|summary\s+and\s+analysis|summary\s+of|companion\s+to|reader'?s\s+guide)\b/i;

const AUTHOR_SUFFIX_TOKENS = new Set([
  'jr',
  'sr',
  'ii',
  'iii',
  'iv',
  'v',
  'vi',
  'vii',
  'viii',
  'author',
  'goodreads',
]);

const NON_AUTHOR_NORMALIZED = new Set([
  '',
  'unknown',
  'unknown author',
  'various',
  'various authors',
  'anonymous',
  'na',
  'n a',
  'none',
  'null',
  'author unavailable',
]);

function normalizeIdentityText(value: string): string {
  return value
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/&/g, ' and ')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
    .replace(/\s+/g, ' ');
}

function stripWrappingParentheticals(value: string): string {
  let current = value.trim();
  let previous = '';
  while (current !== previous) {
    previous = current;
    const stripped = current.replace(/\s*(?:\([^()]*\)|\[[^[\]]*\])\s*$/g, '').trim();
    if (stripped) {
      current = stripped;
    }
  }
  return current;
}

function extractBaseBookTitle(title: string): string {
  const withoutParens = stripWrappingParentheticals(title);
  const splitMatch = withoutParens.split(/\s*(?::|\s[-–—]\s)\s*/);
  const head = stripWrappingParentheticals(splitMatch[0] ?? '');
  const normalizedHead = normalizeIdentityText(head);
  if (normalizedHead.length >= 2) {
    return normalizedHead;
  }
  return normalizeIdentityText(withoutParens || title);
}

function extractResultString(result: LibrarrResult, keys: readonly string[]): string {
  for (const key of keys) {
    const value = result[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
    if (typeof value === 'number') return String(value);
    if (Array.isArray(value)) {
      const parts = value
        .filter((item) => typeof item === 'string' || typeof item === 'number')
        .map(String)
        .filter(Boolean);
      if (parts.length) return parts.join(', ');
    }
    if (value && typeof value === 'object') {
      for (const nestedKey of ['name', 'title']) {
        const nested = (value as Record<string, unknown>)[nestedKey];
        if (typeof nested === 'string' && nested.trim()) return nested.trim();
      }
    }
  }
  return '';
}

function extractAuthorTokens(rawAuthor: string | null | undefined): {
  tokens: string[];
  primaryKey: string;
} {
  const cleaned = String(rawAuthor ?? '')
    .replace(/\([^()]*\)/g, ' ')
    .trim();
  const normalizedAll = normalizeIdentityText(cleaned);
  if (NON_AUTHOR_NORMALIZED.has(normalizedAll)) {
    return { tokens: [], primaryKey: '' };
  }
  const firstSegment = cleaned.split(/\s*(?:;|&|\/|\band\b|\bwith\b)\s*/i)[0] ?? cleaned;
  let primarySegment = firstSegment.trim();
  if (primarySegment.includes(',')) {
    const commaParts = primarySegment
      .split(',')
      .map((part) => part.trim())
      .filter(Boolean);
    if (commaParts.length === 2) {
      // Handle "Last, First" catalog formatting by placing surname last.
      primarySegment = `${commaParts[1]} ${commaParts[0]}`;
    } else if (commaParts.length > 0) {
      primarySegment = commaParts[0];
    }
  }
  const primaryTokens = normalizeIdentityText(primarySegment)
    .split(' ')
    .filter((token) => token && !AUTHOR_SUFFIX_TOKENS.has(token));
  const allTokens = normalizedAll
    .split(' ')
    .filter((token) => token && !AUTHOR_SUFFIX_TOKENS.has(token));
  const primaryKey = primaryTokens[primaryTokens.length - 1] ?? '';
  return { tokens: allTokens, primaryKey };
}

export function defaultLibrarrQueryForBook(
  book: LibrarrAttributedBook | null | undefined,
): string {
  if (!book) return '';
  return `${book.title} ${book.author ?? ''}`.trim().slice(0, 200);
}

export function isLibrarrQueryDetachedFromBook(
  query: string,
  book: LibrarrAttributedBook | null | undefined,
): boolean {
  if (!book) return false;
  const defaultQuery = defaultLibrarrQueryForBook(book);
  if (!defaultQuery) return false;
  const normalizedQuery = normalizeIdentityText(query);
  if (!normalizedQuery) return true;

  const fullTitle = normalizeIdentityText(book.title);
  const baseTitle = extractBaseBookTitle(book.title);
  const normalizedAuthor = normalizeIdentityText(book.author ?? '');
  const { primaryKey } = extractAuthorTokens(book.author);

  const allowedQueries = new Set<string>();
  const addCandidate = (candidate: string) => {
    const normalized = normalizeIdentityText(candidate.slice(0, 200));
    if (normalized.length >= 2) {
      allowedQueries.add(normalized);
    }
  };

  addCandidate(defaultQuery);
  addCandidate(book.title);
  if (baseTitle.length >= 2) {
    allowedQueries.add(baseTitle);
  }
  if (normalizedAuthor && !NON_AUTHOR_NORMALIZED.has(normalizedAuthor)) {
    addCandidate(`${book.title} ${book.author ?? ''}`);
    addCandidate(`${book.author ?? ''} ${book.title}`);
    if (baseTitle.length >= 2) {
      addCandidate(`${baseTitle} ${normalizedAuthor}`);
      addCandidate(`${normalizedAuthor} ${baseTitle}`);
    }
    if (primaryKey.length >= 2) {
      addCandidate(`${book.title} ${primaryKey}`);
      if (baseTitle.length >= 2) {
        addCandidate(`${baseTitle} ${primaryKey}`);
      }
    }
  }

  return !allowedQueries.has(normalizedQuery);
}

/** Words that can follow the title in a release name, as in "Author.-.Title.2018MP3-64". */
const RELEASE_DETAIL =
  /^(?:(?:19|20)\d{2}(?:mp3|m4b|epub)?|\d{2,3}k(?:bps|bs)?|mp3|m4b|m4a|aac|flac|epub|mobi|azw3|pdf|retail|unabridged|audiobook|ebook|read|narrated)$/;

/**
 * Matches release names that lead with the author or run title and details together.
 * The title must end at a known boundary, so "Frank Herbert - Dune Messiah" is not "Dune".
 */
function doesReleaseNameMatchBook(
  rawTitle: string,
  book: LibrarrAttributedBook,
): { matches: boolean; namesAuthor: boolean } {
  const [beforeColon, ...afterColon] = stripWrappingParentheticals(rawTitle).split(':');
  const release = normalizeIdentityText(beforeColon);
  const author = normalizeIdentityText(book.author ?? '');
  const authorWords = author.split(' ');
  const surname = authorWords.at(-1) ?? '';
  const authorNames = NON_AUTHOR_NORMALIZED.has(author)
    ? []
    : [author, `${surname} ${authorWords.slice(0, -1).join(' ')}`.trim()];
  const titles = [normalizeIdentityText(book.title), extractBaseBookTitle(book.title)];

  const leadingAuthor = authorNames.find((name) => release.startsWith(`${name} `));
  const remainder = leadingAuthor ? release.slice(leadingAuthor.length + 1) : release;
  const withoutYear = remainder.replace(/^(?:19|20)\d{2} /, '');

  for (const candidate of [remainder, withoutYear]) {
    for (const title of titles) {
      if (!title) continue;
      if (candidate === title) return { matches: true, namesAuthor: Boolean(leadingAuthor) };
      if (!candidate.startsWith(`${title} `) || afterColon.length > 0) continue;
      const rest = candidate.slice(title.length + 1);
      const trailingAuthor = authorNames.some((name) => `${rest} `.startsWith(`${name} `));
      if (trailingAuthor || RELEASE_DETAIL.test(rest.split(' ')[0])) {
        return { matches: true, namesAuthor: Boolean(leadingAuthor) || trailingAuthor };
      }
    }
  }
  return { matches: false, namesAuthor: false };
}

export function doesLibrarrResultShareBookWork(
  result: LibrarrResult,
  book: LibrarrAttributedBook | null | undefined,
): boolean {
  if (!book) return false;
  const rawResultTitle = extractResultString(result, ['title', 'name', 'book_title']);
  if (!rawResultTitle) return false;

  const bookFullTitle = normalizeIdentityText(book.title);
  const bookBaseTitle = extractBaseBookTitle(book.title);
  const resultFullTitle = normalizeIdentityText(rawResultTitle);
  const resultBaseTitle = extractBaseBookTitle(rawResultTitle);

  if (!bookFullTitle || !resultFullTitle) return false;

  const titleMatches =
    resultFullTitle === bookFullTitle ||
    (bookBaseTitle.length >= 2 && resultBaseTitle === bookBaseTitle);
  const release = doesReleaseNameMatchBook(rawResultTitle, book);
  if (!titleMatches && !release.matches) return false;
  if (release.namesAuthor) return true;

  const rawResultAuthor = extractResultString(result, ['author', 'authors', 'artist']);
  const bookAuthors = extractAuthorTokens(book.author);
  const resultAuthors = extractAuthorTokens(rawResultAuthor);

  if (bookAuthors.primaryKey && resultAuthors.tokens.length > 0) {
    if (!resultAuthors.tokens.includes(bookAuthors.primaryKey)) {
      return false;
    }
  }

  return true;
}

export function isLibrarrResultDetachedFromBook(
  result: LibrarrResult,
  book: LibrarrAttributedBook | null | undefined,
): boolean {
  if (!book) return true;
  if (!doesLibrarrResultShareBookWork(result, book)) {
    return true;
  }
  const rawResultTitle = extractResultString(result, ['title', 'name', 'book_title']);
  if (
    DERIVATIVE_EDITION_MARKER.test(rawResultTitle) &&
    !DERIVATIVE_EDITION_MARKER.test(book.title)
  ) {
    return true;
  }
  return false;
}

export function buildLibrarrDownloadPayload(
  searchedMediaType: LibrarrMediaType,
  result: LibrarrResult,
  candidateId?: number,
  runId?: string,
): {
  media_type: LibrarrMediaType;
  candidate_id?: number;
  run_id?: string;
  result: LibrarrResult;
} {
  if (candidateId === undefined) {
    return {
      media_type: searchedMediaType,
      result,
    };
  }
  const normalizedRunId = runId?.trim() ?? '';
  return {
    media_type: searchedMediaType,
    candidate_id: candidateId,
    ...(normalizedRunId.length >= 8 ? { run_id: normalizedRunId } : {}),
    result,
  };
}

export function librarrFormatChangeAction(
  query: string,
  nextMediaType: LibrarrMediaType,
): {
  shouldSearch: boolean;
  searchedMediaType: LibrarrMediaType;
  state: 'idle' | 'searching';
} {
  if (query.trim().length >= 2) {
    return {
      shouldSearch: true,
      searchedMediaType: nextMediaType,
      state: 'searching',
    };
  }
  return {
    shouldSearch: false,
    searchedMediaType: nextMediaType,
    state: 'idle',
  };
}

export function incompleteLibrarrStreamMessage(resultCount: number): string {
  if (resultCount > 0) {
    return `Librarr ended the stream before search finished. Showing ${resultCount} ${resultCount === 1 ? 'result' : 'results'} received so far.`;
  }
  return 'Librarr ended the stream before search finished. No results were received.';
}

export function finalizeLibrarrStreamState(
  completed: boolean,
  resultCount: number,
): { state: 'ready' | 'error'; error: string } {
  if (completed) return { state: 'ready', error: '' };
  return {
    state: 'error',
    error: incompleteLibrarrStreamMessage(resultCount),
  };
}

export function canRetryLibrarrSearch(state: LibrarrSearchState, query: string): boolean {
  return state === 'error' && query.trim().length >= 2;
}

export function shouldShowLibrarrEmptyBanner(
  state: LibrarrSearchState,
  resultCount: number,
  error: string,
): boolean {
  return state === 'ready' && resultCount === 0 && !error;
}

/** Consume Librarr's SSE protocol, replacing results with each cumulative snapshot. */
export async function readLibrarrSearchStream(
  response: Response,
  onResults: (results: LibrarrResult[]) => void,
): Promise<{ completed: boolean }> {
  if (!response.body) throw new Error('Librarr returned an empty event stream.');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let completed = false;

  const consumeFrame = (frame: string) => {
    const parsed = parseFrame(frame);
    if (!parsed || !['results', 'complete', 'error'].includes(parsed.event)) return;
    if (parsed.event === 'error') {
      throw new Error(parseStreamErrorMessage(parsed.data));
    }
    let payload: unknown = null;
    if (parsed.data) {
      try {
        payload = JSON.parse(parsed.data);
      } catch {
        throw new Error('Librarr sent an invalid search update.');
      }
    }
    if (parsed.event === 'results') onResults(extractResults(payload));
    if (parsed.event === 'complete') {
      if (isRecord(payload) && ['results', 'items', 'books', 'data'].some((key) => key in payload)) {
        onResults(extractResults(payload));
      }
      completed = true;
    }
  };

  const consumeAvailableFrames = () => {
    const separator = /\r?\n\r?\n/;
    let match: RegExpExecArray | null;
    while ((match = separator.exec(buffer)) !== null) {
      consumeFrame(buffer.slice(0, match.index));
      buffer = buffer.slice(match.index + match[0].length);
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      consumeAvailableFrames();
    }
    if (buffer.trim()) consumeFrame(buffer);
    return { completed };
  } catch (error) {
    await reader.cancel(error).catch(() => {});
    throw error;
  } finally {
    reader.releaseLock();
  }
}
