export type ContentWarningTerm = {
	key: string;
	name: string;
};

export type ContentWarningMode = 'flag' | 'hide';

export const DEFAULT_CONTENT_WARNING_MODE: ContentWarningMode = 'flag';
export const MAX_CONTENT_WARNINGS_NOTE_LENGTH = 1000;
export const CONTENT_WARNINGS_NOTE_TYPE_VALIDATION_MESSAGE =
	'Content warnings note must be a string or null.';
export const CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE =
	'Content warnings note must be 1,000 characters or fewer.';

const TRIM_DELIMITERS_RE = /^[ \t\r\n,;|\u200b]+|[ \t\r\n,;|\u200b]+$/g;
const REGEX_ESCAPE_RE = /[.*+?^${}()|[\]\\]/g;
const WORD_CHAR_RE = /[\p{L}\p{N}_]/u;

export function canonicalContentWarningKey(value: string | null | undefined): string {
	return String(value ?? '')
		.normalize('NFKC')
		.replace(/\s+/g, ' ')
		.replace(TRIM_DELIMITERS_RE, '')
		.toLowerCase()
		.replace(/ß/g, 'ss')
		.replace(/ς/g, 'σ');
}

export function extractContentWarningEntry(
	term: string | null | undefined,
	key?: string | null
): ContentWarningTerm | null {
	const cleanName = String(term ?? '')
		.normalize('NFKC')
		.replace(/\s+/g, ' ')
		.replace(TRIM_DELIMITERS_RE, '');
	const cleanKey = String(key ?? '')
		.normalize('NFKC')
		.replace(/\s+/g, ' ')
		.replace(TRIM_DELIMITERS_RE, '');
	const normalizedKey = canonicalContentWarningKey(cleanKey || cleanName);
	if (!normalizedKey) return null;
	return {
		key: normalizedKey,
		name: cleanName || cleanKey || normalizedKey
	};
}

export function normalizeContentWarningMode(value: unknown): ContentWarningMode {
	const cleaned = String(value ?? '').trim().toLowerCase();
	return cleaned === 'hide' ? 'hide' : 'flag';
}

export function normalizeContentWarningsNote(value: unknown): string | null {
	if (value === null || value === undefined) return null;
	const cleaned = String(value).replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim();
	return cleaned || null;
}

export function parseContentWarningsPayload(
	value: unknown
): { ok: true; value: string | null } | { ok: false; message: string } {
	if (value === null) {
		return { ok: true, value: null };
	}
	if (typeof value !== 'string') {
		return { ok: false, message: CONTENT_WARNINGS_NOTE_TYPE_VALIDATION_MESSAGE };
	}
	const cleaned = value.replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim();
	if (cleaned.length > MAX_CONTENT_WARNINGS_NOTE_LENGTH) {
		return { ok: false, message: CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE };
	}
	return { ok: true, value: cleaned || null };
}

function normalizeHaystack(value: string | null | undefined): string {
	return String(value ?? '')
		.normalize('NFKC')
		.replace(/\s+/g, ' ')
		.trim()
		.toLowerCase()
		.replace(/ß/g, 'ss')
		.replace(/ς/g, 'σ');
}

function compileContentWarningPattern(canonicalKey: string): RegExp | null {
	const tokens = canonicalKey.split(' ').filter(Boolean);
	if (tokens.length === 0) return null;
	const body = tokens
		.map((token) => token.replace(REGEX_ESCAPE_RE, '\\$&'))
		.join('\\s+');
	const firstChar = tokens[0][0] ?? '';
	const lastToken = tokens[tokens.length - 1] ?? '';
	const lastChar = lastToken[lastToken.length - 1] ?? '';
	const prefix = WORD_CHAR_RE.test(firstChar) ? '(?<![\\p{L}\\p{N}_])' : '';
	const suffix = WORD_CHAR_RE.test(lastChar) ? '(?![\\p{L}\\p{N}_])' : '';
	return new RegExp(`${prefix}${body}${suffix}`, 'iu');
}

export function matchedContentWarnings(
	book: {
		description?: string | null;
		synopsis?: string | null;
		genres?: ReadonlyArray<string> | null;
		content_warnings?: string | null;
	},
	terms: ReadonlyArray<ContentWarningTerm | string> | null | undefined
): string[] {
	if (!Array.isArray(terms) || terms.length === 0) return [];

	const normalizedTerms: ContentWarningTerm[] = [];
	const seenKeys = new Set<string>();
	for (const raw of terms) {
		const entry =
			typeof raw === 'string'
				? extractContentWarningEntry(raw)
				: extractContentWarningEntry(raw?.name, raw?.key);
		if (!entry || seenKeys.has(entry.key)) continue;
		seenKeys.add(entry.key);
		normalizedTerms.push(entry);
	}
	if (normalizedTerms.length === 0) return [];

	const haystackParts: string[] = [];
	const desc = normalizeHaystack(book.description ?? book.synopsis);
	if (desc) haystackParts.push(desc);

	if (Array.isArray(book.genres)) {
		for (const genre of book.genres) {
			const cleanGenre = normalizeHaystack(genre);
			if (cleanGenre) haystackParts.push(cleanGenre);
		}
	}

	const note = normalizeHaystack(book.content_warnings);
	if (note) haystackParts.push(note);

	if (haystackParts.length === 0) return [];

	const matches: string[] = [];
	for (const term of normalizedTerms) {
		const pattern = compileContentWarningPattern(term.key);
		if (!pattern) continue;
		if (haystackParts.some((part) => pattern.test(part))) {
			matches.push(term.name);
		}
	}
	return matches;
}
