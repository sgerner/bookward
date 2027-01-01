import { describe, expect, it } from 'vitest';
import { reconcileBookPersonalRuleLabels } from './personal-rule-labels.js';

describe('reconcileBookPersonalRuleLabels', () => {
	it('returns book.matched_personal_labels unchanged when all three client rule arrays are absent', () => {
		const backendLabels = [
			{
				kind: 'author' as const,
				key: 'max gladstone',
				name: 'Max Gladstone',
				label: 'Co-author note'
			},
			{
				kind: 'genre' as const,
				key: 'epistolary',
				name: 'Epistolary',
				label: 'Letters'
			}
		];
		expect(
			reconcileBookPersonalRuleLabels(
				{
					author: 'Amal El-Mohtar',
					genres: ['Science Fiction'],
					matched_personal_labels: backendLabels
				},
				{}
			)
		).toEqual(backendLabels);
	});

	it('retains backend labels for hidden co-author, derived series, and >8th genre when client rule arrays are populated', () => {
		const result = reconcileBookPersonalRuleLabels(
			{
				author: 'Amal El-Mohtar',
				series_name: null,
				series_label: null,
				genres: ['Science Fiction', 'Romance'],
				matched_personal_labels: [
					{
						kind: 'author',
						key: 'max gladstone',
						name: 'Max Gladstone',
						label: 'Old co-author text'
					},
					{
						kind: 'series',
						key: 'the locked tomb',
						name: 'The Locked Tomb',
						label: 'Old series text'
					},
					{
						kind: 'genre',
						key: 'epistolary',
						name: 'Epistolary',
						label: 'Old genre text'
					}
				]
			},
			{
				muted_authors: [
					{
						key: 'max gladstone',
						name: 'Max Gladstone',
						mode: 'label',
						label_text: 'Updated co-author text'
					}
				],
				muted_series: [
					{
						key: 'the locked tomb',
						name: 'The Locked Tomb',
						mode: 'label',
						label_text: 'Updated series text'
					}
				],
				muted_genres: [
					{
						key: 'epistolary',
						name: 'Epistolary',
						mode: 'label',
						label_text: 'Updated genre text'
					}
				]
			}
		);

		expect(result).toEqual([
			{
				kind: 'author',
				key: 'max gladstone',
				name: 'Max Gladstone',
				label: 'Updated co-author text'
			},
			{
				kind: 'series',
				key: 'the locked tomb',
				name: 'The Locked Tomb',
				label: 'Updated series text'
			},
			{
				kind: 'genre',
				key: 'epistolary',
				name: 'Epistolary',
				label: 'Updated genre text'
			}
		]);
	});

	it('drops backend labels when the rule is switched to hide mode or removed', () => {
		const result = reconcileBookPersonalRuleLabels(
			{
				author: 'Amal El-Mohtar',
				genres: ['Science Fiction'],
				matched_personal_labels: [
					{
						kind: 'author',
						key: 'max gladstone',
						name: 'Max Gladstone',
						label: 'Switched to hide'
					},
					{
						kind: 'series',
						key: 'the locked tomb',
						name: 'The Locked Tomb',
						label: 'Removed rule'
					},
					{
						kind: 'genre',
						key: 'epistolary',
						name: 'Epistolary',
						label: 'Still active'
					}
				]
			},
			{
				muted_authors: [
					{
						key: 'max gladstone',
						name: 'Max Gladstone',
						mode: 'hide',
						label_text: 'Switched to hide'
					}
				],
				muted_series: [],
				muted_genres: [
					{
						key: 'epistolary',
						name: 'Epistolary',
						mode: 'label',
						label_text: 'Still active'
					}
				]
			}
		);

		expect(result).toEqual([
			{
				kind: 'genre',
				key: 'epistolary',
				name: 'Epistolary',
				label: 'Still active'
			}
		]);
	});

	it('unions reconciled backend labels with optimistic client matches and deduplicates across key normalization', () => {
		const result = reconcileBookPersonalRuleLabels(
			{
				author: 'N. K. Jemisin',
				series_name: 'The Broken Earth',
				genres: ['Fantasy', 'Post-Apocalyptic'],
				matched_personal_labels: [
					{
						kind: 'author',
						key: 'nk jemisin',
						name: 'N. K. Jemisin',
						label: 'Old author badge'
					},
					{
						kind: 'series',
						key: 'The Broken Earth #1',
						name: 'The Broken Earth #1',
						label: 'Old series badge'
					},
					{
						kind: 'genre',
						key: '  Epistolary  ',
						name: 'Epistolary',
						label: 'Old epistolary badge'
					}
				]
			},
			{
				muted_authors: [
					{
						key: 'N. K. Jemisin',
						name: 'N. K. Jemisin',
						mode: 'label',
						label_text: 'Favorite author'
					}
				],
				muted_series: [
					{
						key: 'the broken earth',
						name: 'The Broken Earth',
						mode: 'label',
						label_text: 'Trilogy'
					}
				],
				muted_genres: [
					{
						key: 'epistolary',
						name: 'Epistolary',
						mode: 'label',
						label_text: 'Letters'
					},
					{
						key: 'fantasy',
						name: 'Fantasy',
						mode: 'label',
						label_text: 'Optimistic fantasy'
					}
				]
			}
		);

		expect(result).toEqual([
			{
				kind: 'author',
				key: 'n. k. jemisin',
				name: 'N. K. Jemisin',
				label: 'Favorite author'
			},
			{
				kind: 'series',
				key: 'the broken earth',
				name: 'The Broken Earth',
				label: 'Trilogy'
			},
			{
				kind: 'genre',
				key: 'epistolary',
				name: 'Epistolary',
				label: 'Letters'
			},
			{
				kind: 'genre',
				key: 'fantasy',
				name: 'Fantasy',
				label: 'Optimistic fantasy'
			}
		]);
	});
});
