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

export function extractAuthorMatchKeys(author: string | null | undefined): string[] {
	const raw = String(author ?? '').trim();
	if (!raw) return [];
	const keys = new Set<string>();
	for (const segment of raw.split(CONTRIBUTOR_SPLIT_RE)) {
		const trimmed = segment.replace(ROLE_TAG_RE, ' ').trim();
		if (!trimmed) continue;
		if (!trimmed.includes(',')) {
			const key = normalizeMutedAuthorKey(trimmed);
			if (key && !NON_AUTHOR_KEYS.has(key)) keys.add(key);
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
			const key = normalizeMutedAuthorKey(parsedParts[0]);
			if (key && !NON_AUTHOR_KEYS.has(key)) keys.add(key);
			continue;
		}
		if (parsedParts.length === 2) {
			const key0 = normalizeMutedAuthorKey(parsedParts[0]);
			const key1 = normalizeMutedAuthorKey(parsedParts[1]);
			if (looksLikeInvertedAuthorPair(key0, key1)) {
				const flipped = normalizeMutedAuthorKey(`${parsedParts[1]} ${parsedParts[0]}`);
				if (flipped && !NON_AUTHOR_KEYS.has(flipped)) keys.add(flipped);
				continue;
			}
		}
		for (const part of parsedParts) {
			const key = normalizeMutedAuthorKey(part);
			if (key && !NON_AUTHOR_KEYS.has(key)) keys.add(key);
		}
	}
	return [...keys];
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
