export type MutedAuthor = {
	key: string;
	name: string;
};

const AUTHOR_SUFFIXES = new Set([
	'jr',
	'sr',
	'ii',
	'iii',
	'iv',
	'v',
	'vi',
	'vii',
	'viii',
	'phd',
	'md'
]);
const INVERTED_SURNAME_PARTICLES = new Set([
	'da',
	'de',
	'del',
	'della',
	'des',
	'di',
	'du',
	'el',
	'la',
	'le',
	'st',
	'van',
	'von'
]);
const INVERTED_COMPOUND_PARTICLES = new Set(['de la', 'van der', 'van den', 'von der']);
const NON_AUTHOR_KEYS = new Set([
	'',
	'unknown',
	'unknown author',
	'various',
	'various authors',
	'anonymous',
	'n a',
	'na',
	'none',
	'null',
	'et al'
]);
const ROLE_TAG_RE = /\s*(?:\([^)]*\)|\[[^\]]*\])\s*/g;
const CONTRIBUTOR_SPLIT_RE = /\s*(?:;|\/|\band\b|&|\+)\s*/i;
const ET_AL_SUFFIX_RE = /\s*,?\s*\bet\s+al\.?$/i;

function looksLikeInvertedAuthorPair(key0: string, key1: string): boolean {
	if (!key0 || !key1) return false;
	if (NON_AUTHOR_KEYS.has(key0) || NON_AUTHOR_KEYS.has(key1)) return false;
	const words0 = key0.split(' ');
	const surnameOk =
		words0.length === 1 ||
		(words0.length === 2 && INVERTED_SURNAME_PARTICLES.has(words0[0])) ||
		(words0.length === 3 && INVERTED_COMPOUND_PARTICLES.has(`${words0[0]} ${words0[1]}`));
	if (!surnameOk) return false;
	const words1 = key1.split(' ');
	return words1.length === 1 || (words1.length === 2 && words1[1].length === 1);
}

function foldLatinText(value: string): string {
	return value
		.normalize('NFKD')
		.replace(/[\u0300-\u036f]/g, '')
		.toLowerCase()
		.replace(/[^a-z0-9\s]/g, ' ')
		.replace(/\s+/g, ' ')
		.trim();
}

export function normalizeMutedAuthorKey(value: string): string {
	const cleaned = value.replace(ROLE_TAG_RE, ' ').trim();
	const tokens = foldLatinText(cleaned).split(' ').filter(Boolean);
	if (!tokens.length) return '';
	const initials: string[] = [];
	while (tokens.length > 0 && tokens[0].length === 1) {
		initials.push(tokens.shift()!);
	}
	if (initials.length > 0) {
		tokens.unshift(initials.join(''));
	}
	while (tokens.length >= 2 && tokens[tokens.length - 2] === 'et' && tokens[tokens.length - 1] === 'al') {
		tokens.splice(-2, 2);
	}
	while (tokens.length > 0 && AUTHOR_SUFFIXES.has(tokens[tokens.length - 1])) {
		tokens.pop();
	}
	return tokens.join(' ');
}

function cleanAuthorDisplayName(value: string): string {
	return value
		.replace(ROLE_TAG_RE, ' ')
		.replace(ET_AL_SUFFIX_RE, '')
		.replace(/\s+/g, ' ')
		.replace(/[\s,]+$/, '')
		.trim();
}

function parseAuthorContributors(author: string | null | undefined): MutedAuthor[] {
	const raw = String(author ?? '').trim();
	if (!raw) return [];
	const pairs: MutedAuthor[] = [];
	const seen = new Set<string>();
	const addPair = (key: string, display: string) => {
		if (!key || NON_AUTHOR_KEYS.has(key) || seen.has(key)) return;
		seen.add(key);
		pairs.push({ key, name: cleanAuthorDisplayName(display) || display.trim() });
	};
	for (const segment of raw.split(CONTRIBUTOR_SPLIT_RE)) {
		const trimmed = segment.replace(ROLE_TAG_RE, ' ').trim();
		if (!trimmed) continue;
		if (!trimmed.includes(',')) {
			addPair(normalizeMutedAuthorKey(trimmed), trimmed);
			continue;
		}
		const commaParts = trimmed
			.split(',')
			.map((part) => part.trim())
			.filter(Boolean);
		const parsedParts: string[] = [];
		for (const part of commaParts) {
			const suffixToken = part.replace(/\.+$/g, '').toLowerCase();
			if (AUTHOR_SUFFIXES.has(suffixToken) && parsedParts.length > 0) {
				continue;
			}
			const partKey = normalizeMutedAuthorKey(part);
			if (!partKey || NON_AUTHOR_KEYS.has(partKey)) {
				continue;
			}
			parsedParts.push(part);
		}
		if (!parsedParts.length) continue;
		if (parsedParts.length === 1) {
			addPair(normalizeMutedAuthorKey(parsedParts[0]), parsedParts[0]);
			continue;
		}
		if (parsedParts.length === 2) {
			const key0 = normalizeMutedAuthorKey(parsedParts[0]);
			const key1 = normalizeMutedAuthorKey(parsedParts[1]);
			if (looksLikeInvertedAuthorPair(key0, key1)) {
				addPair(
					normalizeMutedAuthorKey(`${parsedParts[1]} ${parsedParts[0]}`),
					`${parsedParts[0]}, ${parsedParts[1]}`
				);
				continue;
			}
		}
		for (const part of parsedParts) {
			addPair(normalizeMutedAuthorKey(part), part);
		}
	}
	return pairs;
}

export function extractAuthorMatchKeys(author: string | null | undefined): string[] {
	return parseAuthorContributors(author).map((pair) => pair.key);
}

export function extractPrimaryMutedAuthor(
	author: string | null | undefined
): MutedAuthor | null {
	return parseAuthorContributors(author)[0] ?? null;
}

export function buildMutedAuthorKeySet(
	mutedAuthors: ReadonlyArray<MutedAuthor> | null | undefined
): Set<string> {
	const set = new Set<string>();
	if (!Array.isArray(mutedAuthors)) return set;
	for (const entry of mutedAuthors) {
		const key = String(entry?.key ?? '').trim().toLowerCase();
		if (key) set.add(key);
		for (const matchKey of extractAuthorMatchKeys(entry?.name)) {
			set.add(matchKey);
		}
	}
	return set;
}

export function isAuthorMuted(
	author: string | null | undefined,
	mutedKeys: ReadonlySet<string>
): boolean {
	if (!mutedKeys.size) return false;
	return extractAuthorMatchKeys(author).some((key) => mutedKeys.has(key));
}
