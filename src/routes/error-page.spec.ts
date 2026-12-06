import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { RESTORE_FENCE_DETAIL } from '#lib/restore-fence.js';

const { mockPage } = vi.hoisted(() => ({
	mockPage: {
		status: 503,
		error: null as App.Error | null
	}
}));

vi.mock('$app/state', () => ({
	page: mockPage
}));

import ErrorPage from './+error.svelte';

describe('+error.svelte HTTP 503 operator guidance', () => {
	it('directs administrators to match ENGINE_SERVICE_SECRET and AFTERWORD_SERVICE_SECRET on service_auth_mismatch', () => {
		mockPage.status = 503;
		mockPage.error = {
			status: 503,
			message: 'Bookward is temporarily unavailable due to a server configuration mismatch.',
			code: 'service_auth_mismatch'
		};

		const { body } = render(ErrorPage);
		expect(body).toContain('A short intermission');
		expect(body).toContain('server configuration mismatch');
		expect(body).toContain('Server administrator?');
		expect(body).toContain('ENGINE_SERVICE_SECRET');
		expect(body).toContain('AFTERWORD_SERVICE_SECRET');
		expect(body).not.toContain('Check that the recommendation service is running and reachable');
	});

	it('keeps unreachable engine recovery guidance on standard HTTP 503 outages', () => {
		mockPage.status = 503;
		mockPage.error = {
			status: 503,
			message: "Bookward's recommendation engine is unavailable."
		};

		const { body } = render(ErrorPage);
		expect(body).toContain('A short intermission');
		expect(body).toContain('We couldn’t reach your book library.');
		expect(body).toContain(
			'Check that the recommendation service is running and reachable from the web server.'
		);
		expect(body).not.toContain('ENGINE_SERVICE_SECRET');
	});

	it('preserves database restore-fence recovery guidance without service-secret administrator instructions', () => {
		mockPage.status = 503;
		mockPage.error = {
			status: 503,
			message: RESTORE_FENCE_DETAIL
		};

		const { body } = render(ErrorPage);
		expect(body).toContain('Database recovery needed');
		expect(body).toContain('Open Settings recovery');
		expect(body).not.toContain('Server administrator?');
		expect(body).not.toContain('ENGINE_SERVICE_SECRET');
	});

	it('renders page.error?.message on non-CSV HTTP 413 responses and falls back to CSV guidance on generic 413s', () => {
		mockPage.status = 413;
		mockPage.error = {
			status: 413,
			message:
				'OPML files must be 2 MB or smaller (up to 250 feeds). Choose a smaller OPML file and try again.'
		};

		const opmlRendered = render(ErrorPage);
		expect(opmlRendered.body).toContain('File too large');
		expect(opmlRendered.body).toContain('OPML files must be 2 MB or smaller');
		expect(opmlRendered.body).not.toContain('Goodreads CSV exports');
		expect(opmlRendered.body).toContain('href="/?view=sources"');
		expect(opmlRendered.body).toContain('Back to Sources');

		mockPage.status = 413;
		mockPage.error = {
			status: 413,
			message: 'Payload Too Large'
		};

		const genericRendered = render(ErrorPage);
		expect(genericRendered.body).toContain('File too large');
		expect(genericRendered.body).toContain('Goodreads CSV exports must be 10 MB or smaller');
		expect(genericRendered.body).toContain('href="/?view=settings"');
		expect(genericRendered.body).toContain('Back to Settings');
	});
});
