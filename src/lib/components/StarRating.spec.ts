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
		expect(body).toContain('aria-label="Decrease rating by 0.25 stars"');
		expect(body).toContain('aria-label="Increase rating by 0.25 stars"');
	});

	it('renders fractional fill, a single checked radio, quarter-step buttons, and Clear rating for Piranesi (4.5) and sub-1-star ratings (0.25)', () => {
		const { body: piranesiBody } = render(StarRating, {
			props: {
				value: 4.5,
				label: 'Rating for Piranesi',
				groupKey: 'history-1',
			},
		});

		expect(piranesiBody.match(/role="radio"/g)).toHaveLength(5);
		expect(piranesiBody.match(/data-active="true"/g)).toHaveLength(5);
		expect(piranesiBody).toContain('data-fill="0.5"');
		expect(piranesiBody).toContain('width: 50%');
		expect(piranesiBody.match(/aria-checked="true"/g)).toHaveLength(1);
		expect(piranesiBody.match(/tabindex="0"/g)).toHaveLength(1);
		expect(piranesiBody).toContain('aria-label="5 stars" aria-checked="true" tabindex="0"');
		expect(piranesiBody).toContain('4.5 out of 5 stars');
		expect(piranesiBody).toContain('data-rating-step-down="history-1"');
		expect(piranesiBody).toContain('data-rating-step-up="history-1"');
		expect(piranesiBody).toContain('data-rating-clear="history-1"');
		expect(piranesiBody).toContain('Clear rating');

		const { body: subOneBody } = render(StarRating, {
			props: {
				value: 0.25,
				label: 'Rating for Disliked Book',
				groupKey: 'history-2',
			},
		});

		expect(subOneBody.match(/role="radio"/g)).toHaveLength(5);
		expect(subOneBody.match(/data-active="true"/g)).toHaveLength(1);
		expect(subOneBody.match(/data-active="false"/g)).toHaveLength(4);
		expect(subOneBody).toContain('data-fill="0.25"');
		expect(subOneBody).toContain('aria-label="1 star" aria-checked="true" tabindex="0"');
		expect(subOneBody).toMatch(/disabled[^>]*data-rating-step-down="history-2"/);
		expect(subOneBody).toContain('Clear rating');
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
		expect(quarterStar).toContain('aria-label="1 star" aria-checked="true" tabindex="0"');
		expect(quarterStar).toContain('Clear rating');
	});
});
