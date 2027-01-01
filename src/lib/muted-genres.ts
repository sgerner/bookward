import {
	getMuteRuleLabelDisplay,
	getMuteRuleMode,
	normalizeMuteRuleLabelText,
	normalizeMuteRuleMode,
	type MuteRuleMode,
	type PersonalRuleLabel
} from './muted-authors.js';

export type MutedGenre = {
	key: string;
	name: string;
	mode?: MuteRuleMode;
	label_text?: string;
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
	key?: string | null,
	options?: { mode?: MuteRuleMode | null; label_text?: string | null }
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
	const mode = normalizeMuteRuleMode(options?.mode);
	const labelText = normalizeMuteRuleLabelText(options?.label_text);
	return {
		key: normalizedKey,
		name: cleanName || cleanKey || normalizedKey,
		...(mode === 'label' ? { mode } : {}),
		...(labelText ? { label_text: labelText } : {})
	};
}

export function buildMutedGenreKeySet(
	mutedGenres: ReadonlyArray<MutedGenre> | null | undefined
): Set<string> {
	const set = new Set<string>();
	if (!Array.isArray(mutedGenres)) return set;
	for (const entry of mutedGenres) {
		if (getMuteRuleMode(entry) === 'label') continue;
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

export function getMatchedGenreRuleLabels(
	book: {
		genres?: ReadonlyArray<string> | null;
	},
	mutedGenres: ReadonlyArray<MutedGenre> | null | undefined
): PersonalRuleLabel[] {
	if (
		!Array.isArray(mutedGenres) ||
		mutedGenres.length === 0 ||
		!Array.isArray(book.genres) ||
		book.genres.length === 0
	) {
		return [];
	}
	const bookGenreKeys = new Set(
		book.genres.map((genre) => canonicalGenreKey(genre)).filter(Boolean)
	);
	if (bookGenreKeys.size === 0) return [];
	const matches: PersonalRuleLabel[] = [];
	const seen = new Set<string>();
	for (const entry of mutedGenres) {
		if (getMuteRuleMode(entry) !== 'label') continue;
		const entryKey = canonicalGenreKey(entry?.key || entry?.name);
		if (!entryKey || seen.has(entryKey) || !bookGenreKeys.has(entryKey)) continue;
		seen.add(entryKey);
		matches.push({
			kind: 'genre',
			key: entryKey,
			name: String(entry?.name ?? entryKey),
			label: getMuteRuleLabelDisplay(entry)
		});
	}
	return matches;
}
