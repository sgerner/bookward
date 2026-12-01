import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { RESTORE_FENCE_DETAIL } from '#lib/restore-fence.js';

const { mockPage } = vi.hoisted(() => ({
	mockPage: {
		status: 503,
		error: { message: "Bookward's recommendation engine is unavailable." } as {
			message?: string;
		} | null
	}
}));

vi.mock('$app/state', () => ({
	page: mockPage
}));

import ErrorPage from './+error.svelte';

describe('+error.svelte restore fence vs outage rendering', () => {
	it('displays RESTORE_FENCE_DETAIL and links to /?view=settings when a restore fence error reaches +error.svelte', () => {
		mockPage.status = 503;
		mockPage.error = { message: RESTORE_FENCE_DETAIL };

		const { body } = render(ErrorPage);

		expect(body).toContain('Database recovery needed');
		expect(body).toContain(RESTORE_FENCE_DETAIL);
		expect(body).toContain('href="/?view=settings"');
		expect(body).toContain('Open Settings recovery');
		expect(body).not.toContain('A short intermission');
		expect(body).not.toContain('We couldn’t reach your book library');
	});

	it('preserves generic HTTP 503 outage copy for real engine outages', () => {
		mockPage.status = 503;
		mockPage.error = { message: "Bookward's recommendation engine is unavailable." };

		const { body } = render(ErrorPage);

		expect(body).toContain('A short intermission');
		expect(body).toContain('We couldn’t reach your book library. Please try again in a moment.');
		expect(body).toContain('href="/"');
		expect(body).toContain('Server administrator?');
		expect(body).not.toContain('Database recovery needed');
	});
});
