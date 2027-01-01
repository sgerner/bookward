import {
	extractAuthorMatchKeys,
	getMatchedAuthorRuleLabels,
	getMuteRuleLabelDisplay,
	getMuteRuleMode,
	normalizeMutedAuthorKey,
	type MutedAuthor,
	type PersonalRuleLabel,
	type PersonalRuleLabelKind
} from './muted-authors.js';
import {
	canonicalGenreKey,
	getMatchedGenreRuleLabels,
	type MutedGenre
} from './muted-genres.js';
import {
	canonicalSeriesKey,
	getMatchedSeriesRuleLabels,
	type MutedSeries
} from './muted-series.js';

export type PersonalRuleLabelBook = {
	author?: string | null;
	series_name?: string | null;
	series_label?: string | null;
	genres?: ReadonlyArray<string> | null;
	matched_personal_labels?: ReadonlyArray<PersonalRuleLabel> | null;
};

export type PersonalRuleLabelProfile = {
	muted_authors?: ReadonlyArray<MutedAuthor> | null;
	muted_series?: ReadonlyArray<MutedSeries> | null;
	muted_genres?: ReadonlyArray<MutedGenre> | null;
};

type ActiveRuleEntry = {
	canonicalKey: string;
	key: string;
	name: string;
	label: string;
};

function canonicalAuthorRuleKey(key?: string | null, name?: string | null): string {
	const rawKey = String(key ?? '').trim();
	if (rawKey) {
		return normalizeMutedAuthorKey(rawKey) || rawKey.toLowerCase();
	}
	const rawName = String(name ?? '').trim();
	if (rawName) {
		return normalizeMutedAuthorKey(rawName) || rawName.toLowerCase();
	}
	return '';
}

function canonicalSeriesRuleKey(key?: string | null, name?: string | null): string {
	return canonicalSeriesKey(key, name) || String(key ?? name ?? '').trim().toLowerCase();
}

function canonicalGenreRuleKey(key?: string | null, name?: string | null): string {
	return canonicalGenreKey(key || name);
}

function canonicalPersonalRuleKey(
	kind: PersonalRuleLabelKind,
	key?: string | null,
	name?: string | null
): string {
	if (kind === 'author') return canonicalAuthorRuleKey(key, name);
	if (kind === 'series') return canonicalSeriesRuleKey(key, name);
	return canonicalGenreRuleKey(key, name);
}

function buildActiveAuthorLabelMap(
	mutedAuthors: ReadonlyArray<MutedAuthor>
): Map<string, ActiveRuleEntry> {
	const map = new Map<string, ActiveRuleEntry>();
	for (const entry of mutedAuthors) {
		if (getMuteRuleMode(entry) !== 'label') continue;
		const canonicalKey = canonicalAuthorRuleKey(entry?.key, entry?.name);
		if (!canonicalKey) continue;
		const key = String(entry?.key ?? '').trim().toLowerCase() || canonicalKey;
		const name = String(entry?.name ?? '').trim() || key;
		const label = getMuteRuleLabelDisplay(entry) || name;
		const active: ActiveRuleEntry = { canonicalKey, key, name, label };
		if (!map.has(canonicalKey)) {
			map.set(canonicalKey, active);
		}
		for (const matchKey of extractAuthorMatchKeys(entry?.name)) {
			const normalizedMatchKey = canonicalAuthorRuleKey(matchKey);
			if (normalizedMatchKey && !map.has(normalizedMatchKey)) {
				map.set(normalizedMatchKey, active);
			}
		}
	}
	return map;
}

function buildActiveSeriesLabelMap(
	mutedSeries: ReadonlyArray<MutedSeries>
): Map<string, ActiveRuleEntry> {
	const map = new Map<string, ActiveRuleEntry>();
	for (const entry of mutedSeries) {
		if (getMuteRuleMode(entry) !== 'label') continue;
		const canonicalKey = canonicalSeriesRuleKey(entry?.key, entry?.name);
		if (!canonicalKey || map.has(canonicalKey)) continue;
		const name = String(entry?.name ?? '').trim() || canonicalKey;
		const label = getMuteRuleLabelDisplay(entry) || name;
		map.set(canonicalKey, { canonicalKey, key: canonicalKey, name, label });
	}
	return map;
}

function buildActiveGenreLabelMap(
	mutedGenres: ReadonlyArray<MutedGenre>
): Map<string, ActiveRuleEntry> {
	const map = new Map<string, ActiveRuleEntry>();
	for (const entry of mutedGenres) {
		if (getMuteRuleMode(entry) !== 'label') continue;
		const canonicalKey = canonicalGenreRuleKey(entry?.key, entry?.name);
		if (!canonicalKey || map.has(canonicalKey)) continue;
		const name = String(entry?.name ?? '').trim() || canonicalKey;
		const label = getMuteRuleLabelDisplay(entry) || name;
		map.set(canonicalKey, { canonicalKey, key: canonicalKey, name, label });
	}
	return map;
}

/**
 * Reconcile backend-matched personal labels against active client mute rules and
 * union with client-computed matches without duplicating (kind, canonicalKey).
 */
export function reconcileBookPersonalRuleLabels(
	book: PersonalRuleLabelBook,
	profile: PersonalRuleLabelProfile
): PersonalRuleLabel[] {
	const hasAuthorRules = Array.isArray(profile.muted_authors);
	const hasSeriesRules = Array.isArray(profile.muted_series);
	const hasGenreRules = Array.isArray(profile.muted_genres);

	if (!hasAuthorRules && !hasSeriesRules && !hasGenreRules) {
		return Array.isArray(book.matched_personal_labels) ? [...book.matched_personal_labels] : [];
	}

	const activeAuthors = hasAuthorRules
		? buildActiveAuthorLabelMap(profile.muted_authors!)
		: null;
	const activeSeries = hasSeriesRules
		? buildActiveSeriesLabelMap(profile.muted_series!)
		: null;
	const activeGenres = hasGenreRules
		? buildActiveGenreLabelMap(profile.muted_genres!)
		: null;

	const merged: PersonalRuleLabel[] = [];
	const seen = new Set<string>();

	const appendUnique = (entry: PersonalRuleLabel, canonicalKey: string) => {
		const dedupId = `${entry.kind}:${canonicalKey}`;
		if (!canonicalKey || seen.has(dedupId)) return;
		seen.add(dedupId);
		merged.push(entry);
	};

	if (Array.isArray(book.matched_personal_labels)) {
		for (const backendLabel of book.matched_personal_labels) {
			if (!backendLabel) continue;
			const kind = backendLabel.kind;
			if (kind !== 'author' && kind !== 'series' && kind !== 'genre') continue;
			const canonicalKey = canonicalPersonalRuleKey(kind, backendLabel.key, backendLabel.name);
			if (!canonicalKey) continue;

			const activeMap =
				kind === 'author' ? activeAuthors : kind === 'series' ? activeSeries : activeGenres;
			if (activeMap === null) {
				appendUnique(backendLabel, canonicalKey);
				continue;
			}

			const activeRule = activeMap.get(canonicalKey);
			if (!activeRule) continue;

			appendUnique(
				{
					kind,
					key: activeRule.key,
					name: activeRule.name || backendLabel.name || activeRule.key,
					label: activeRule.label
				},
				activeRule.canonicalKey
			);
		}
	}

	const clientLabels: PersonalRuleLabel[] = [
		...(hasAuthorRules ? getMatchedAuthorRuleLabels(book.author, profile.muted_authors) : []),
		...(hasSeriesRules ? getMatchedSeriesRuleLabels(book, profile.muted_series) : []),
		...(hasGenreRules ? getMatchedGenreRuleLabels(book, profile.muted_genres) : [])
	];

	for (const clientLabel of clientLabels) {
		const canonicalKey = canonicalPersonalRuleKey(
			clientLabel.kind,
			clientLabel.key,
			clientLabel.name
		);
		appendUnique(clientLabel, canonicalKey);
	}

	return merged;
}
