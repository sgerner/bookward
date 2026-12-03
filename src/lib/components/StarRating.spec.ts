import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import StarRating from './StarRating.svelte';
import StarRatingBadge from './StarRatingBadge.svelte';

describe('shared StarRating component', () => {
	it('renders a RadioGroup of five star radios, an Unrated quarter-star select, and no clear button when unrated', () => {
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
		expect(body).toMatch(/<option value="" selected(?:="")?>Unrated<\/option>/);
	});

	it('marks active star glyphs up to the selected rating, sets aria-checked on the selected radio, selects the matching option, and shows Clear rating', () => {
		const { body } = render(StarRating, {
			props: { value: 4, labelledBy: 'mark-read-rating-label' },
		});

		expect((body.match(/data-active="true"/g) ?? []).length).toBe(4);
		expect((body.match(/data-active="false"/g) ?? []).length).toBe(1);
		expect(body).toContain('aria-label="4 stars" aria-checked="true" tabindex="0"');
		expect(body).toContain('aria-label="3 stars" aria-checked="false" tabindex="-1"');
		expect(body).toContain('Clear rating');
		expect(body).toMatch(/<option value="4" selected(?:="")?>4 stars<\/option>/);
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
		expect(body).toContain('data-rating-select="history-11"');
		expect(body).toMatch(/<option value="" selected(?:="")?>Unrated<\/option>/);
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
		expect(body).toMatch(/<select[^>]*aria-busy="true"[^>]*data-rating-select="recent-10"/);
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

	it('renders seeded Piranesi (4.5) with four full stars, a half-filled fifth star, fractional sr-only description, rounded checked radio, 4.5 selected in the fine-step selector, and Clear rating', () => {
		const { body } = render(StarRating, {
			props: {
				value: 4.5,
				label: 'Rating for Piranesi',
				groupKey: 'history-3',
			},
		});

		const describedByMatch = body.match(/role="radiogroup"[^>]*aria-describedby="([^"]+)"/);
		expect(describedByMatch).not.toBeNull();
		const describedById = describedByMatch![1];
		expect(body).toContain(`id="${describedById}" class="sr-only"`);
		expect(body).toContain('4.5 out of 5 stars');
		expect(body.match(/data-active="true"/g)).toHaveLength(4);
		expect(body.match(/data-fill="100"/g)).toHaveLength(4);
		expect(body.match(/data-fill="50"/g)).toHaveLength(1);
		expect(body).toContain(
			'data-rating-star="history-3-5" data-active="false" data-partial="true" data-fill="50"',
		);
		expect(body).toContain('clip-path: inset(0 50% 0 0)');
		expect(body.match(/aria-checked="true"/g)).toHaveLength(1);
		expect(body).toContain('aria-label="5 stars" aria-checked="true" tabindex="0"');
		expect(body).toContain('data-rating-select="history-3"');
		expect(body).toMatch(/<option value="4\.5" selected(?:="")?>4\.5 stars<\/option>/);
		expect(body).toContain('data-rating-clear="history-3"');
		expect(body).toContain('Clear rating');
	});

	it('renders proportional 25%, 50%, and 75% partial star fills and preserves arbitrary valid imported fractional values losslessly while ignoring out-of-range values', () => {
		const quarter = render(StarRating, {
			props: { value: 0.25, label: 'Rating for Disliked Book', groupKey: 'history-12' },
		}).body;
		expect(quarter).toContain('0.25 out of 5 stars');
		expect(quarter).toContain('aria-label="1 star" aria-checked="true" tabindex="0"');
		expect(quarter).toContain(
			'data-rating-star="history-12-1" data-active="false" data-partial="true" data-fill="25"',
		);
		expect(quarter).toContain('clip-path: inset(0 75% 0 0)');
		expect(quarter.match(/data-fill="0"/g)).toHaveLength(4);
		expect(quarter).toMatch(/<option value="0\.25" selected(?:="")?>0\.25 stars<\/option>/);
		expect(quarter).toContain('Clear rating');

		const halfBadge = render(StarRatingBadge, { props: { rating: 0.5 } }).body;
		const halfStars = render(StarRating, {
			props: { value: 0.5, label: 'Rating for Sub-Star Book', groupKey: 'history-21' },
		}).body;
		expect(halfBadge).toContain('0.5 ★');
		expect(halfBadge).toContain('Your rating: 0.5 stars');
		expect(halfStars).toContain(
			'data-rating-star="history-21-1" data-active="false" data-partial="true" data-fill="50"',
		);
		expect(halfStars).toMatch(/<option value="0\.5" selected(?:="")?>0\.5 stars<\/option>/);
		expect(halfStars).toContain('Clear rating');

		const threeQuarters = render(StarRating, {
			props: { value: 3.75, label: 'Rating for Imported Book', groupKey: 'history-13' },
		}).body;
		expect(threeQuarters).toContain('3.75 out of 5 stars');
		expect(threeQuarters).toContain('aria-label="4 stars" aria-checked="true" tabindex="0"');
		expect(threeQuarters.match(/data-fill="100"/g)).toHaveLength(3);
		expect(threeQuarters).toContain(
			'data-rating-star="history-13-4" data-active="false" data-partial="true" data-fill="75"',
		);
		expect(threeQuarters).toContain('clip-path: inset(0 25% 0 0)');
		expect(threeQuarters.match(/data-fill="0"/g)).toHaveLength(1);
		expect(threeQuarters).toMatch(/<option value="3\.75" selected(?:="")?>3\.75 stars<\/option>/);
		expect(threeQuarters).toContain('Clear rating');

		// Arbitrary valid imported fractional values in (0, max] (e.g. 3.33, 0.1) render losslessly
		// with proportional fill, sr-only description, Clear rating, and a disabled imported option.
		const importedDecimalBadge = render(StarRatingBadge, { props: { rating: 3.33 } }).body;
		const importedDecimal = render(StarRating, {
			props: { value: 3.33, label: 'Rating for Imported Decimal', groupKey: 'history-14' },
		}).body;
		expect(importedDecimalBadge).toContain('3.33 ★');
		expect(importedDecimal).toContain('3.33 out of 5 stars');
		expect(importedDecimal.match(/data-fill="100"/g)).toHaveLength(3);
		expect(importedDecimal).toContain(
			'data-rating-star="history-14-4" data-active="false" data-partial="true" data-fill="33"',
		);
		expect(importedDecimal).toContain('aria-label="3 stars" aria-checked="true" tabindex="0"');
		expect(importedDecimal).toMatch(
			/<option value="3\.33" disabled(?:="")? selected(?:="")?>3\.33 stars \(imported\)<\/option>/,
		);
		expect(importedDecimal).toContain('Clear rating');

		// Out-of-bounds or non-finite values render safely as unrated.
		for (const outOfRange of [-1, 6, Number.NaN]) {
			const invalid = render(StarRating, {
				props: { value: outOfRange, label: 'Out of Range', groupKey: 'history-15' },
			}).body;
			expect(invalid.match(/data-fill="0"/g)).toHaveLength(5);
			expect(invalid).not.toContain('aria-describedby=');
			expect(invalid).not.toContain('Clear rating');
			expect(invalid).toMatch(/<option value="" selected(?:="")?>Unrated<\/option>/);
		}
	});

	it('maintains >= 36px touch targets, pairs the quarter-star selector with a label, and preserves forced-colors and reduced-motion rules', () => {
		const sm = render(StarRating, {
			props: { value: 1.5, label: 'Rating for Small Card', groupKey: 'history-99' },
		}).body;
		expect(sm).toContain('size-9');
		expect(sm).toContain(
			'star-rating-select select min-w-0 w-auto max-w-full preset-tonal-surface disabled:cursor-not-allowed disabled:opacity-60 min-h-9',
		);
		expect(sm).toMatch(
			/<label for="([^"]+)" class="sr-only">Rating for Small Card in 0\.25-star steps<\/label>\s*<select id="\1"/,
		);

		const md = render(StarRating, {
			props: { value: 4.25, labelledBy: 'mark-read-rating-label' },
		}).body;
		expect(md).toContain('size-11');
		expect(md).toContain('min-h-11');

		const disabledStars = render(StarRating, {
			props: { value: 4.25, disabled: true, labelledBy: 'mark-read-rating-label' },
		}).body;
		expect(disabledStars.match(/tabindex="-1"/g)).toHaveLength(5);
		expect(disabledStars).not.toContain('tabindex="0"');

		const source = readFileSync(
			join(process.cwd(), 'src/lib/components/StarRating.svelte'),
			'utf8',
		);
		expect(source).toContain('@media (prefers-reduced-motion: reduce)');
		expect(source).toContain('@media (forced-colors: active)');
		expect(source).toContain(".star-rating-btn[data-partial='true']");
	});
});
