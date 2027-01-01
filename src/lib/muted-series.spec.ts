import { describe, expect, it } from 'vitest';
import {
	buildMutedSeriesMap,
	canonicalSeriesKey,
	extractMutedSeriesEntry,
	getMatchedSeriesRuleLabels,
	isBookSeriesMuted,
	isStartedSeriesItemMuted
} from './muted-series.js';
import {
	reconcileDiscoverMutedSeries,
	type ReconcilableBook
} from './discover-reconciliation.js';
import { createNotificationChannels } from './notification-channels.js';

describe('muted-series helpers', () => {
	it('canonicalizes series names and strips trailing volume suffixes', () => {
		expect(canonicalSeriesKey('The Expanse')).toBe('the expanse');
		expect(canonicalSeriesKey('The Expanse #2')).toBe('the expanse');
		expect(canonicalSeriesKey('Dune, Book 1')).toBe('dune');
		expect(canonicalSeriesKey('Book 2')).toBe('');
		expect(canonicalSeriesKey('   ')).toBe('');
	});

	it('extracts muted series entry with folded author keys', () => {
		expect(extractMutedSeriesEntry('Red Rising', 'Pierce Brown')).toEqual({
			key: 'red rising',
			name: 'Red Rising',
			author_keys: ['pierce brown']
		});
		expect(extractMutedSeriesEntry('Foundation', 'Isaac Asimov')).toEqual({
			key: 'foundation',
			name: 'Foundation',
			author_keys: ['isaac asimov']
		});
	});

	it('enforces matching author keys for single-word series keys', () => {
		const map = buildMutedSeriesMap([
			{ key: 'foundation', name: 'Foundation', author_keys: ['isaac asimov'] },
			{ key: 'the expanse', name: 'The Expanse', author_keys: ['james s a corey'] }
		]);

		expect(
			isBookSeriesMuted(
				{ series_name: 'Foundation', author: 'Isaac Asimov' },
				map
			)
		).toBe(true);

		expect(
			isBookSeriesMuted(
				{ series_name: 'Foundation', author: 'Jane Builder' },
				map
			)
		).toBe(false);

		expect(
			isBookSeriesMuted(
				{ series_name: 'The Expanse', author: 'Other Author' },
				map
			)
		).toBe(true);

		expect(
			isStartedSeriesItemMuted(
				{ series_key: 'foundation', author: 'Isaac Asimov' },
				map
			)
		).toBe(true);

		expect(
			isStartedSeriesItemMuted(
				{ series_key: 'foundation', author: 'Jane Builder' },
				map
			)
		).toBe(false);
	});

	it('prunes muted series cards from Discover slices while keeping standalones and other series', () => {
		const mutedSeriesMap = buildMutedSeriesMap([
			{ key: 'red rising', name: 'Red Rising', author_keys: ['pierce brown'] }
		]);
		const result = reconcileDiscoverMutedSeries<ReconcilableBook>({
			workspaceDiscoverBooks: [
				{ id: 1, status: 'recommended', author: 'Pierce Brown', series_name: 'Red Rising' },
				{ id: 2, status: 'recommended', author: 'Pierce Brown', series_name: null },
				{ id: 3, status: 'recommended', author: 'Pierce Brown', series_name: 'Other Saga' },
				{ id: 4, status: 'saved', author: 'Pierce Brown', series_name: 'Red Rising' }
			],
			additionalDiscoverBooks: [
				{ id: 5, status: 'recommended', author: 'Pierce Brown', series_label: 'Red Rising #3' }
			],
			filteredDiscoverBooks: [
				{ id: 1, status: 'recommended', author: 'Pierce Brown', series_name: 'Red Rising' }
			],
			workspaceDigestBooks: [
				{ id: 1, status: 'recommended', author: 'Pierce Brown', series_name: 'Red Rising' },
				{ id: 2, status: 'recommended', author: 'Pierce Brown', series_name: null }
			],
			unfilteredDiscoverOffset: 5,
			filteredDiscoverOffset: 1,
			filteredDiscoverLoadedKey: 'series:started_series',
			mutedSeriesMap
		});

		expect(result.didPrune).toBe(true);
		expect(result.workspaceDiscoverBooks.map((b) => b.id)).toEqual([2, 3, 4]);
		expect(result.additionalDiscoverBooks).toEqual([]);
		expect(result.filteredDiscoverBooks).toEqual([]);
		expect(result.workspaceDigestBooks?.map((b) => b.id)).toEqual([2]);
		expect(result.unfilteredDiscoverOffset).toBe(3);
		expect(result.filteredDiscoverOffset).toBe(0);
	});

	it('creates an undo banner for undo_muted_series notifications', () => {
		const channels = createNotificationChannels();
		channels.applyForm({
			message: 'Muted Red Rising. Hidden from Started series, Discover, and digests.',
			undo_muted_series: {
				key: 'red rising',
				name: 'Red Rising',
				author_keys: ['pierce brown']
			},
			undo_label: 'muting Red Rising'
		});
		const snap = channels.getState();
		expect(snap.undoBanners).toHaveLength(1);
		expect(snap.undoBanners[0].key).toBe('undo-mute-series-red rising');
		expect(snap.undoBanners[0].mutedSeries).toEqual({
			key: 'red rising',
			name: 'Red Rising',
			author_keys: ['pierce brown']
		});
	});

	it('excludes label-mode series from hide maps by default and matches personal series labels', () => {
		const rules = [
			{
				key: 'red rising',
				name: 'Red Rising',
				author_keys: ['pierce brown'],
				mode: 'label' as const,
				label_text: 'Audio only'
			},
			{
				key: 'foundation',
				name: 'Foundation',
				author_keys: ['isaac asimov'],
				mode: 'label' as const
			},
			{
				key: 'wheel of time',
				name: 'Wheel of Time',
				author_keys: ['robert jordan'],
				mode: 'hide' as const
			}
		];

		const hideMap = buildMutedSeriesMap(rules);
		expect(hideMap.has('wheel of time')).toBe(true);
		expect(hideMap.has('red rising')).toBe(false);
		expect(hideMap.has('foundation')).toBe(false);

		const allMap = buildMutedSeriesMap(rules, { includeLabelMode: true });
		expect(allMap.has('red rising')).toBe(true);

		expect(
			getMatchedSeriesRuleLabels(
				{ series_name: 'Red Rising', author: 'Pierce Brown' },
				rules
			)
		).toEqual([
			{
				kind: 'series',
				key: 'red rising',
				name: 'Red Rising',
				label: 'Audio only'
			}
		]);
		expect(
			getMatchedSeriesRuleLabels(
				{ series_name: 'Foundation', author: 'Isaac Asimov' },
				rules
			)
		).toEqual([
			{
				kind: 'series',
				key: 'foundation',
				name: 'Foundation',
				label: 'Foundation'
			}
		]);
		expect(
			getMatchedSeriesRuleLabels(
				{ series_name: 'Foundation', author: 'Different Author' },
				rules
			)
		).toEqual([]);
		expect(
			getMatchedSeriesRuleLabels(
				{ series_name: 'Wheel of Time', author: 'Robert Jordan' },
				rules
			)
		).toEqual([]);
	});
});
