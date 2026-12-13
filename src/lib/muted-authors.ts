export type MutedAuthor = {
	key: string;
	name: string;
};

const AUTHOR_SUFFIXES = new Set(['jr', 'sr', 'ii', 'iii', 'iv', 'v', 'phd', 'md']);
const ROLE_TAG_RE = /\s*(?:\([^)]*\)|\[[^\]]*\])\s*/g;
const ET_AL_SUFFIX_RE = /\s*,?\s*\bet\s+al\.?$/i;
const CONTRIBUTOR_SPLIT_RE = /\s*(?:;|\/|\band\b|&|\+)\s*/i;

function foldLatinText(value: string): string {
	return value
		.normalize('NFKD')
		.replace(/[\u0300-\u036f]/g, '')
		.toLowerCase()
		.replace(/[^a-z0-9\s]/g, ' ')
		.replace(/\s+/g, ' ')
		.trim();
}

function cleanAuthorDisplayName(value: string): string {
	return value
		.replace(ROLE_TAG_RE, ' ')
		.replace(ET_AL_SUFFIX_RE, '')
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

export function extractPrimaryMutedAuthor(
	author: string | null | undefined
): MutedAuthor | null {
	const raw = String(author ?? '').trim();
	if (!raw) return null;
	for (const segment of raw.split(CONTRIBUTOR_SPLIT_RE)) {
		const trimmed = segment.trim();
		if (!trimmed) continue;
		const displayName = cleanAuthorDisplayName(trimmed) || trimmed;
		const key = normalizeMutedAuthorKey(displayName);
		if (key) {
			return { key, name: displayName };
		}
	}
	const fallbackDisplayName = cleanAuthorDisplayName(raw) || raw;
	const fallbackKey = normalizeMutedAuthorKey(fallbackDisplayName);
	if (!fallbackKey) return null;
	return { key: fallbackKey, name: fallbackDisplayName };
}

export function extractAuthorMatchKeys(author: string | null | undefined): string[] {
	const raw = String(author ?? '').trim();
	if (!raw) return [];
	const keys = new Set<string>();
	const whole = normalizeMutedAuthorKey(raw);
	if (whole) keys.add(whole);
	for (const segment of raw.split(CONTRIBUTOR_SPLIT_RE)) {
		const trimmed = segment.trim();
		if (!trimmed) continue;
		const key = normalizeMutedAuthorKey(trimmed);
		if (key) keys.add(key);
		if (trimmed.includes(',')) {
			const parts = trimmed.split(',').map((part) => part.trim()).filter(Boolean);
			if (parts.length === 2) {
				const flipped = normalizeMutedAuthorKey(`${parts[1]} ${parts[0]}`);
				if (flipped) keys.add(flipped);
			}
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
		const normalizedName = normalizeMutedAuthorKey(String(entry?.name ?? ''));
		if (normalizedName) set.add(normalizedName);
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
