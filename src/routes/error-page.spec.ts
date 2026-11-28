import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';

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

describe('+error.svelte HTTP 503 and stack trace handling', () => {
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
		expect(body).toContain('Check that the recommendation service is running and reachable from the web server.');
		expect(body).not.toContain('ENGINE_SERVICE_SECRET');
	});

	it('never exposes Python or JavaScript stack traces in fallback error rendering', () => {
		mockPage.status = 500;
		mockPage.error = {
			status: 500,
			message: 'Traceback (most recent call last):\n  File "/app/main.py", line 42\nRuntimeError'
		};

		const { body: pythonTraceBody } = render(ErrorPage);
		expect(pythonTraceBody).toContain('We couldn’t load this page.');
		expect(pythonTraceBody).not.toContain('Traceback');
		expect(pythonTraceBody).not.toContain('/app/main.py');

		mockPage.error = {
			status: 500,
			message: 'Error: boom\n    at load (/app/src/routes/+page.server.ts:10:5)'
		};
		const { body: jsTraceBody } = render(ErrorPage);
		expect(jsTraceBody).toContain('We couldn’t load this page.');
		expect(jsTraceBody).not.toContain('+page.server.ts');
	});
});
