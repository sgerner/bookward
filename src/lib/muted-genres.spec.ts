import { describe, expect, it } from 'vitest';
import {
	buildMutedGenreKeySet,
	canonicalGenreKey,
	extractMutedGenreEntry,
	getMatchedGenreRuleLabels,
	isBookGenreMuted,
	isGenreMuted
} from './muted-genres.js';
import {
	reconcileDiscoverMutedGenres,
	type ReconcilableBook
} from './discover-reconciliation.js';
import { createNotificationChannels } from './notification-channels.js';

describe('muted-genres helpers', () => {
	it('canonicalizes genre names with NFKC normalization, whitespace collapsing, and casefolding', () => {
		expect(canonicalGenreKey('Science Fiction')).toBe('science fiction');
		expect(canonicalGenreKey('  TRUE   CRIME  ')).toBe('true crime');
		expect(canonicalGenreKey('\uff33\uff43\uff49\uff45\uff4e\uff43\uff45 Fiction')).toBe(
			'science fiction'
		);
		expect(canonicalGenreKey('   ,,,  ')).toBe('');
		expect(canonicalGenreKey(null)).toBe('');
	});

	it('matches engine-folded keys when pruning loaded cards', () => {
		const keys = buildMutedGenreKeySet([
			{ key: 'strasse', name: 'Straße' },
			{ key: 'οσ', name: 'ΟΣ' }
		]);
		expect(isBookGenreMuted({ genres: ['Straße'] }, keys)).toBe(true);
		expect(isBookGenreMuted({ genres: ['STRAẞE'] }, keys)).toBe(true);
		expect(isBookGenreMuted({ genres: ['ος'] }, keys)).toBe(true);
	});

	it('extracts normalized muted genre entries', () => {
		expect(extractMutedGenreEntry('  True   Crime  ')).toEqual({
			key: 'true crime',
			name: 'True Crime'
		});
		expect(extractMutedGenreEntry('   ')).toBeNull();
	});

	it('matches muted genres case-insensitively and preserves non-matching books', () => {
		const mutedKeys = buildMutedGenreKeySet([
			{ key: 'horror', name: 'Horror' },
			{ key: 'true crime', name: 'True Crime' }
		]);

		expect(isGenreMuted('HORROR', mutedKeys)).toBe(true);
		expect(isGenreMuted('  True   Crime ', mutedKeys)).toBe(true);
		expect(isGenreMuted('Science Fiction', mutedKeys)).toBe(false);

		expect(
			isBookGenreMuted({ genres: ['Mystery', 'Horror'] }, mutedKeys)
		).toBe(true);
		expect(
			isBookGenreMuted({ genres: ['Science Fiction', 'Space Opera'] }, mutedKeys)
		).toBe(false);
		expect(isBookGenreMuted({ genres: [] }, mutedKeys)).toBe(false);
		expect(isBookGenreMuted({}, mutedKeys)).toBe(false);
	});

	it('prunes muted genre cards from Discover slices while keeping shortlisted books untouched', () => {
		const mutedGenreKeys = buildMutedGenreKeySet([{ key: 'horror', name: 'Horror' }]);
		const result = reconcileDiscoverMutedGenres<ReconcilableBook>({
			workspaceDiscoverBooks: [
				{ id: 1, status: 'recommended', genres: ['Horror', 'Mystery'] },
				{ id: 2, status: 'recommended', genres: ['Science Fiction'] },
				{ id: 3, status: 'saved', genres: ['Horror'] }
			],
			additionalDiscoverBooks: [
				{ id: 4, status: 'recommended', genres: ['Thriller', 'HORROR'] }
			],
			filteredDiscoverBooks: [
				{ id: 1, status: 'recommended', genres: ['Horror', 'Mystery'] }
			],
			workspaceDigestBooks: [
				{ id: 1, status: 'recommended', genres: ['Horror', 'Mystery'] },
				{ id: 2, status: 'recommended', genres: ['Science Fiction'] }
			],
			unfilteredDiscoverOffset: 4,
			filteredDiscoverOffset: 1,
			filteredDiscoverLoadedKey: 'genre:horror',
			mutedGenreKeys
		});

		expect(result.didPrune).toBe(true);
		expect(result.workspaceDiscoverBooks.map((b) => b.id)).toEqual([2, 3]);
		expect(result.additionalDiscoverBooks).toEqual([]);
		expect(result.filteredDiscoverBooks).toEqual([]);
		expect(result.workspaceDigestBooks?.map((b) => b.id)).toEqual([2]);
		expect(result.unfilteredDiscoverOffset).toBe(2);
		expect(result.filteredDiscoverOffset).toBe(0);
	});

	it('creates and clears an undo banner for undo_muted_genre notifications', () => {
		const channels = createNotificationChannels();
		channels.applyForm({
			message: 'Muted Horror. Hidden from Discover and weekly digests.',
			undo_muted_genre: {
				key: 'horror',
				name: 'Horror'
			},
			undo_label: 'muting Horror'
		});

		const snapshot = channels.getState();
		expect(snapshot.undoBanners).toHaveLength(1);
		expect(snapshot.undoBanners[0]?.key).toBe('undo-mute-genre-horror');
		expect(snapshot.undoBanners[0]?.mutedGenre).toEqual({
			key: 'horror',
			name: 'Horror'
		});
		expect(snapshot.undoBanners[0]?.undo_label).toBe('muting Horror');

		channels.clearUndoKey('undo-mute-genre-horror');
		expect(channels.getState().undoBanners).toHaveLength(0);
	});

	it('excludes label-mode genres from hide sets and returns matched genre labels with fallback', () => {
		const rules = [
			{ key: 'horror', name: 'Horror', mode: 'label' as const, label_text: 'Daytime read' },
			{ key: 'mystery', name: 'Mystery', mode: 'label' as const },
			{ key: 'true crime', name: 'True Crime', mode: 'hide' as const }
		];

		const hideKeys = buildMutedGenreKeySet(rules);
		expect(hideKeys.has('true crime')).toBe(true);
		expect(hideKeys.has('horror')).toBe(false);
		expect(hideKeys.has('mystery')).toBe(false);

		expect(getMatchedGenreRuleLabels({ genres: ['Horror', 'Mystery', 'True Crime'] }, rules)).toEqual([
			{
				kind: 'genre',
				key: 'horror',
				name: 'Horror',
				label: 'Daytime read'
			},
			{
				kind: 'genre',
				key: 'mystery',
				name: 'Mystery',
				label: 'Mystery'
			}
		]);
	});
});
