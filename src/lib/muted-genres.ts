export type MutedGenre = {
	key: string;
	name: string;
};

const TRIM_DELIMITERS_RE = /^[ \t\r\n,;|\u200b]+|[ \t\r\n,;|\u200b]+$/g;

export function canonicalGenreKey(value: string | null | undefined): string {
	return String(value ?? '')
		.normalize('NFKC')
		.replace(/\s+/g, ' ')
		.replace(TRIM_DELIMITERS_RE, '')
		.toLowerCase()
		.replace(/ß/g, 'ss')
		.replace(/ς/g, 'σ');
}

export function extractMutedGenreEntry(
	genre: string | null | undefined,
	key?: string | null
): MutedGenre | null {
	const cleanName = String(genre ?? '')
		.normalize('NFKC')
		.replace(/\s+/g, ' ')
		.replace(TRIM_DELIMITERS_RE, '');
	const cleanKey = String(key ?? '')
		.normalize('NFKC')
		.replace(/\s+/g, ' ')
		.replace(TRIM_DELIMITERS_RE, '');
	const normalizedKey = canonicalGenreKey(cleanKey || cleanName);
	if (!normalizedKey) return null;
	return {
		key: normalizedKey,
		name: cleanName || cleanKey || normalizedKey
	};
}

export function buildMutedGenreKeySet(
	mutedGenres: ReadonlyArray<MutedGenre> | null | undefined
): Set<string> {
	const set = new Set<string>();
	if (!Array.isArray(mutedGenres)) return set;
	for (const entry of mutedGenres) {
		const key = canonicalGenreKey(entry?.key || entry?.name);
		if (key) set.add(key);
	}
	return set;
}

export function isGenreMuted(
	genre: string | null | undefined,
	mutedGenreKeys: ReadonlySet<string>
): boolean {
	if (!mutedGenreKeys.size) return false;
	const key = canonicalGenreKey(genre);
	return Boolean(key && mutedGenreKeys.has(key));
}

export function isBookGenreMuted(
	book: {
		genres?: ReadonlyArray<string> | null;
	},
	mutedGenreKeys: ReadonlySet<string>
): boolean {
	if (!mutedGenreKeys.size || !Array.isArray(book.genres) || book.genres.length === 0) {
		return false;
	}
	return book.genres.some((genre) => isGenreMuted(genre, mutedGenreKeys));
}
