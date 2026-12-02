import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import StarRating from './StarRating.svelte';

describe('shared StarRating component', () => {
	it('renders a RadioGroup of five star radios with a single tabindex="0" stop and no clear button when unrated', () => {
		const { body } = render(StarRating, {
			props: { value: 0, labelledBy: 'mark-read-rating-label' },
		});

		expect(body).toContain('role="radiogroup"');
		expect(body).toContain('aria-labelledby="mark-read-rating-label"');
		expect(body).toContain('aria-label="1 star"');
		expect(body).toContain('aria-label="5 stars"');
		expect(body.match(/role="radio"/g)).toHaveLength(5);
		expect(body.match(/aria-checked="true"/g)).toBeNull();
		expect(body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(body.match(/tabindex="-1"/g)).toHaveLength(4);
		expect(body).not.toContain('Clear rating');
		expect((body.match(/data-active="false"/g) ?? []).length).toBe(5);
	});

	it('marks active star glyphs up to the selected rating, sets aria-checked on the selected radio, and shows Clear rating', () => {
		const { body } = render(StarRating, {
			props: { value: 4, labelledBy: 'mark-read-rating-label' },
		});

		expect((body.match(/data-active="true"/g) ?? []).length).toBe(4);
		expect((body.match(/data-active="false"/g) ?? []).length).toBe(1);
		expect(body).toContain('aria-label="4 stars" aria-checked="true" tabindex="0"');
		expect(body).toContain('aria-label="3 stars" aria-checked="false" tabindex="-1"');
		expect(body).toContain('Clear rating');
	});

	it('renders an ARIA radiogroup with a single tabindex="0" stop on 1 star when unrated in inline history mode', () => {
		const { body } = render(StarRating, {
			props: {
				value: null,
				label: 'Rating for Station Eleven',
				groupKey: 'history-11',
			},
		});

		expect(body).toContain('role="radiogroup"');
		expect(body).toContain('aria-labelledby="');
		expect(body).toContain('>Rating for Station Eleven</span>');
		expect(body).not.toContain('aria-pressed');
		expect(body.match(/role="radio"/g)).toHaveLength(5);
		expect(body.match(/aria-checked="true"/g)).toBeNull();
		expect(body.match(/aria-checked="false"/g)).toHaveLength(5);
		expect(body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(body.match(/tabindex="-1"/g)).toHaveLength(4);
		expect(body).toContain('data-rating-star="history-11-1"');
		expect(body).toContain('aria-label="1 star" aria-checked="false" tabindex="0"');
		expect(body).not.toContain('Clear rating');
		expect(body.match(/data-active="false"/g)).toHaveLength(5);
	});

	it('checks the selected radio, fills stars up to the rating, sets roving tabindex on the checked star, and renders Clear rating outside radiogroup', () => {
		const { body } = render(StarRating, {
			props: {
				value: 4,
				label: 'Rating for Piranesi',
				groupKey: 'recent-10',
				busy: true,
			},
		});

		expect(body).not.toMatch(/<div[^>]*data-rating-group="recent-10"[^>]*aria-busy/);
		expect(body).toMatch(/<div[^>]*role="radiogroup"[^>]*aria-busy="true"/);
		expect(body).toMatch(/<button[^>]*aria-busy="true"[^>]*data-rating-clear="recent-10"/);
		expect(body).not.toContain('aria-describedby=');
		expect(body.match(/data-active="true"/g)).toHaveLength(4);
		expect(body.match(/data-active="false"/g)).toHaveLength(1);
		expect(body.match(/aria-checked="true"/g)).toHaveLength(1);
		expect(body).toContain('aria-label="4 stars" aria-checked="true" tabindex="0"');
		expect(body).toContain('aria-label="1 star" aria-checked="false" tabindex="-1"');
		expect(body).toContain('data-rating-clear="recent-10"');
		expect(body).toContain('Clear rating');
	});

	it('rounds fractional ratings in (0, max] to a checked star, attaches an sr-only fractional description, and shows Clear rating', () => {
		const { body } = render(StarRating, {
			props: {
				value: 4.5,
				label: 'Rating for Piranesi',
				groupKey: 'history-10',
			},
		});

		const describedByMatch = body.match(/role="radiogroup"[^>]*aria-describedby="([^"]+)"/);
		expect(describedByMatch).not.toBeNull();
		const describedById = describedByMatch![1];
		expect(body).toContain(`id="${describedById}" class="sr-only"`);
		expect(body).toContain('4.5 out of 5 stars');
		expect(body.match(/data-active="true"/g)).toHaveLength(5);
		expect(body.match(/data-partial="true"/g)).toHaveLength(1);
		expect(body).toContain('data-rating-star="history-10-5" data-active="true" data-partial="true" data-fill="50"');
		expect(body.match(/aria-checked="true"/g)).toHaveLength(1);
		expect(body).toContain('aria-label="5 stars" aria-checked="true" tabindex="0"');
		expect(body).toContain('data-rating-clear="history-10"');
		expect(body).toContain('Clear rating');

		const quarterStar = render(StarRating, {
			props: {
				value: 0.25,
				label: 'Rating for Short Story',
				groupKey: 'history-12',
			},
		}).body;
		expect(quarterStar).toContain('0.25 out of 5 stars');
		expect(quarterStar.match(/data-active="true"/g)).toHaveLength(1);
		expect(quarterStar.match(/data-partial="true"/g)).toHaveLength(1);
		expect(quarterStar).toContain('data-rating-star="history-12-1" data-active="true" data-partial="true" data-fill="25"');
		expect(quarterStar).toContain('aria-label="1 star" aria-checked="true" tabindex="0"');
		expect(quarterStar).toContain('Clear rating');

		const fourSeventyFive = render(StarRating, {
			props: {
				value: 4.75,
				label: 'Rating for Gideon the Ninth',
				groupKey: 'history-13',
			},
		}).body;
		expect(fourSeventyFive).toContain('4.75 out of 5 stars');
		expect(fourSeventyFive.match(/data-active="true"/g)).toHaveLength(5);
		expect(fourSeventyFive.match(/data-partial="true"/g)).toHaveLength(1);
		expect(fourSeventyFive).toContain('data-rating-star="history-13-5" data-active="true" data-partial="true" data-fill="75"');
		expect(fourSeventyFive).toContain('aria-label="5 stars" aria-checked="true" tabindex="0"');
		expect(fourSeventyFive.match(/tabindex="0"/g)).toHaveLength(1);
		expect(fourSeventyFive).not.toContain('aria-pressed');
		expect(fourSeventyFive).toContain('Clear rating');

		const fourTwentyFive = render(StarRating, {
			props: {
				value: 4.25,
				label: 'Rating for Harrow the Ninth',
				groupKey: 'history-14',
			},
		}).body;
		expect(fourTwentyFive.match(/data-active="true"/g)).toHaveLength(5);
		expect(fourTwentyFive.match(/data-partial="true"/g)).toHaveLength(1);
		expect(fourTwentyFive).toContain('data-rating-star="history-14-5" data-active="true" data-partial="true" data-fill="25"');
		expect(fourTwentyFive).toContain('aria-label="4 stars" aria-checked="true" tabindex="0"');
		expect(fourTwentyFive).toContain('Clear rating');

		const threeHalf = render(StarRating, {
			props: {
				value: 3.5,
				label: 'Rating for Ancillary Justice',
				groupKey: 'history-15',
			},
		}).body;
		expect(threeHalf.match(/data-active="true"/g)).toHaveLength(4);
		expect(threeHalf.match(/data-active="false"/g)).toHaveLength(1);
		expect(threeHalf.match(/data-partial="true"/g)).toHaveLength(1);
		expect(threeHalf).toContain('data-rating-star="history-15-4" data-active="true" data-partial="true" data-fill="50"');
		expect(threeHalf).toContain('aria-label="4 stars" aria-checked="true" tabindex="0"');
		expect(threeHalf).toContain('Clear rating');

		const halfStar = render(StarRating, {
			props: {
				value: 0.5,
				label: 'Rating for Novella',
				groupKey: 'recent-16',
			},
		}).body;
		expect(halfStar.match(/data-active="true"/g)).toHaveLength(1);
		expect(halfStar.match(/data-active="false"/g)).toHaveLength(4);
		expect(halfStar.match(/data-partial="true"/g)).toHaveLength(1);
		expect(halfStar).toContain('data-rating-star="recent-16-1" data-active="true" data-partial="true" data-fill="50"');
		expect(halfStar).toContain('aria-label="1 star" aria-checked="true" tabindex="0"');
		expect(halfStar).toContain('data-rating-select="recent-16"');
		expect(halfStar).toContain('>Rating for Novella in 0.25-star steps</label>');
		expect(halfStar).toContain('Clear rating');

		const nonQuarterLossless = render(StarRating, {
			props: {
				value: 4.3,
				label: 'Rating for Imported Decimal Book',
				groupKey: 'history-17',
			},
		}).body;
		expect(nonQuarterLossless).toContain('4.3 out of 5 stars');
		expect(nonQuarterLossless).toContain('data-rating-star="history-17-5" data-active="true" data-partial="true" data-fill="30"');
		expect(nonQuarterLossless).toContain('<option value="4.3" disabled="" selected="">4.3 stars</option>');
		expect(nonQuarterLossless).toContain('Clear rating');
	});
});
