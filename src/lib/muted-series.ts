import { extractAuthorMatchKeys } from './muted-authors.js';

export type MutedSeries = {
	key: string;
	name: string;
	author_keys?: string[];
};

const SERIES_KEY_VOLUME_SUFFIX_RE =
	/\s*(?:#\s*[0-9]+(?:\.[0-9]+)?|(?:book|vol\.?|volume|part)\s+[0-9ivxlcdm]+(?:\.[0-9]+)?)\s*$/i;
const GENERIC_VOLUME_ONLY_RE =
	/^(?:book|vol\.?|volume|part)\s+[0-9ivxlcdm]+(?:\.[0-9]+)?$/i;

function canonicalPart(value: string): string {
	return value
		.normalize('NFKC')
		.toLowerCase()
		.replace(/[^\p{L}\p{N}\s]/gu, ' ')
		.replace(/\s+/g, ' ')
		.trim();
}

export function canonicalSeriesKey(
	seriesName?: string | null,
	seriesLabel?: string | null
): string {
	const raw = String(seriesName ?? '').trim() || String(seriesLabel ?? '').trim();
	if (!raw) return '';
	const normalized = raw.normalize('NFKC').trim();
	if (!normalized || GENERIC_VOLUME_ONLY_RE.test(normalized)) {
		return '';
	}
	const stripped = normalized.replace(SERIES_KEY_VOLUME_SUFFIX_RE, '').trim();
	return canonicalPart(stripped);
}

export function normalizeMutedSeriesAuthorKeys(
	author?: string | null,
	authorKeys?: ReadonlyArray<string> | null
): string[] {
	const set = new Set<string>();
	for (const key of extractAuthorMatchKeys(author)) {
		if (key) set.add(key);
	}
	if (Array.isArray(authorKeys)) {
		for (const item of authorKeys) {
			const trimmed = String(item ?? '').trim();
			if (!trimmed) continue;
			const keys = extractAuthorMatchKeys(trimmed);
			if (keys.length > 0) {
				for (const key of keys) {
					if (key) set.add(key);
				}
			} else {
				const lowered = trimmed.toLowerCase();
				if (lowered) set.add(lowered);
			}
		}
	}
	return [...set].sort();
}

export function extractMutedSeriesEntry(
	seriesName?: string | null,
	author?: string | null,
	seriesLabel?: string | null
): MutedSeries | null {
	const key = canonicalSeriesKey(seriesName, seriesLabel);
	if (!key) return null;
	const name = String(seriesName ?? '').trim() || String(seriesLabel ?? '').trim() || key;
	const authorKeys = normalizeMutedSeriesAuthorKeys(author);
	return authorKeys.length > 0 ? { key, name, author_keys: authorKeys } : { key, name };
}

export function buildMutedSeriesMap(
	mutedSeries: ReadonlyArray<MutedSeries> | null | undefined
): Map<string, MutedSeries> {
	const map = new Map<string, MutedSeries>();
	if (!Array.isArray(mutedSeries)) return map;
	for (const entry of mutedSeries) {
		const key = canonicalSeriesKey(entry?.key, entry?.name);
		if (!key) continue;
		const name = String(entry?.name ?? '').trim() || key;
		const authorKeys = normalizeMutedSeriesAuthorKeys(undefined, entry?.author_keys);
		const existing = map.get(key);
		if (existing) {
			const merged = [...new Set([...(existing.author_keys ?? []), ...authorKeys])].sort();
			map.set(key, merged.length > 0 ? { ...existing, author_keys: merged } : existing);
		} else {
			map.set(key, authorKeys.length > 0 ? { key, name, author_keys: authorKeys } : { key, name });
		}
	}
	return map;
}

export function isSeriesKeyMuted(
	seriesKey: string | null | undefined,
	author: string | null | undefined,
	mutedSeriesMap: ReadonlyMap<string, MutedSeries>
): boolean {
	if (!mutedSeriesMap.size) return false;
	const cleanKey = canonicalSeriesKey(seriesKey);
	if (!cleanKey) return false;
	const entry = mutedSeriesMap.get(cleanKey);
	if (!entry) return false;
	const isSingleWord = cleanKey.split(' ').length === 1;
	if (!isSingleWord) return true;
	const entryAuthors = entry.author_keys;
	if (!entryAuthors || entryAuthors.length === 0) return false;
	const entryAuthorSet = new Set(entryAuthors);
	return extractAuthorMatchKeys(author).some((key) => entryAuthorSet.has(key));
}

export function isBookSeriesMuted(
	book: {
		series_name?: string | null;
		series_label?: string | null;
		author?: string | null;
	},
	mutedSeriesMap: ReadonlyMap<string, MutedSeries>
): boolean {
	if (!mutedSeriesMap.size) return false;
	const seriesKey = canonicalSeriesKey(book.series_name, book.series_label);
	if (!seriesKey) return false;
	return isSeriesKeyMuted(seriesKey, book.author, mutedSeriesMap);
}

export function isStartedSeriesItemMuted(
	item: {
		series_key: string;
		author?: string | null;
	},
	mutedSeriesMap: ReadonlyMap<string, MutedSeries>
): boolean {
	return isSeriesKeyMuted(item.series_key, item.author, mutedSeriesMap);
}
