import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	ENGINE_UNAVAILABLE_MESSAGE,
	EngineError,
	SERVICE_AUTH_MISMATCH_CODE,
	SERVICE_AUTH_MISMATCH_MESSAGE,
	SERVICE_AUTH_WARN_COOLDOWN_MS,
	engine,
	engineStatus,
	engineStream,
	isEngineUnavailable,
	isServiceAuthMismatch,
	probeEngineServiceAuth,
	resetServiceAuthWarningState,
	sanitizeEngineMessage,
	validateClientIpConfig
} from './engine';
import { withRequestContext, withSessionToken } from './request-context';

afterEach(() => {
	resetServiceAuthWarningState();
	vi.useRealTimers();
	vi.restoreAllMocks();
	vi.unstubAllGlobals();
	vi.unstubAllEnvs();
});

describe('private engine client', () => {
	it('uses the request session instead of a caller-provided session header', async () => {
		const fetchMock = vi.fn().mockResolvedValue(
			new Response(JSON.stringify({ ok: true }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			})
		);
		vi.stubGlobal('fetch', fetchMock);

		await withSessionToken('server-session-token', () =>
			engine('/api/overview', {
				headers: { 'x-bookward-session': 'client-controlled-token' }
			})
		);

		const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
		const headers = new Headers(init.headers);
		expect(headers.get('x-bookward-session')).toBe('server-session-token');
	});

	it('classifies upstream connection failures as 503 EngineError without leaking low-level fetch details', async () => {
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed: ECONNREFUSED 127.0.0.1:8000')));

		let caught: unknown;
		try {
			await engine('/auth/me');
		} catch (error) {
			caught = error;
		}

		expect(caught).toBeInstanceOf(EngineError);
		expect((caught as EngineError).status).toBe(503);
		expect((caught as EngineError).message).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(isEngineUnavailable(caught)).toBe(true);
		expect(engineStatus(caught)).toBe(503);
	});

	it('distinguishes 401 authentication errors from upstream unavailability and maps engineStatus branches', () => {
		const unauthorized = new EngineError('Authentication required', 401);
		const notImplemented = new EngineError('Stream unsupported', 501);
		const badGateway = new EngineError('Upstream failed', 502);
		const internalError = new EngineError('Internal failure', 500);
		const unavailable = new EngineError(ENGINE_UNAVAILABLE_MESSAGE, 503, true);

		expect(isEngineUnavailable(unauthorized)).toBe(false);
		expect(engineStatus(unauthorized)).toBe(401);
		expect(engineStatus(notImplemented, 501)).toBe(501);
		expect(engineStatus(notImplemented)).toBe(502);
		expect(isEngineUnavailable(badGateway)).toBe(true);
		expect(engineStatus(badGateway)).toBe(502);
		expect(engineStatus(internalError)).toBe(502);
		expect(engineStatus(unavailable)).toBe(503);
		expect(engineStatus(new TypeError('network down'))).toBe(503);
	});

	it('redacts service secrets, tokens, URL credentials, local paths, and Python tracebacks from error messages', () => {
		const serviceSecret = ['svc', 'fixture', 'redacted'].join('-');
		const signingSecret = ['app', 'fixture', 'redacted'].join('-');
		const apiToken = ['bkw', 'fixture', 'tok99'].join('_');
		const bearerHeader = ['Bearer', 'fixture-opaque-value'].join(' ');
		const credUrl = ['https://reader', 'fixture-cred@goodreads.example/feed'].join(':');

		vi.stubEnv('ENGINE_SERVICE_SECRET', serviceSecret);
		vi.stubEnv('AFTERWORD_SECRET_KEY', signingSecret);

		expect(
			sanitizeEngineMessage(`Header mismatch for ${serviceSecret} and ${signingSecret}`, 403)
		).toBe('Header mismatch for [redacted] and [redacted]');
		expect(
			sanitizeEngineMessage(`Token ${apiToken} or ${bearerHeader} failed on ${credUrl}`, 400)
		).toBe('Token [redacted] or Bearer [redacted] failed on https://[redacted]@goodreads.example/feed');
		expect(
			sanitizeEngineMessage('sqlite3.OperationalError: unable to open /var/lib/bookward/engine.db-wal', 500)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage('Traceback (most recent call last):\n  File "/app/main.py", line 12\nRuntimeError', 500)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage('PermissionError: [Errno 13] Permission denied: /etc/bookward/config.toml', 400)
		).toBe('The request could not be completed.');
		expect(
			sanitizeEngineMessage('Failed reading C:\\Users\\admin\\afterword.sqlite', 422)
		).toBe('The request could not be completed.');
		expect(
			sanitizeEngineMessage('Choose a text/csv file from https://www.goodreads.com/review/import', 400)
		).toBe('Choose a text/csv file from https://www.goodreads.com/review/import');
	});

	it('fails closed on raw 5xx details while preserving safe recovery messages and 502 integration prefixes', () => {
		expect(sanitizeEngineMessage('KeyError: "profile_id"', 500)).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(sanitizeEngineMessage('Unexpected worker failure in recommendation pipeline', 500)).toBe(
			ENGINE_UNAVAILABLE_MESSAGE
		);
		expect(sanitizeEngineMessage('Bad Gateway: upstream 10.0.0.14:8000 connection reset', 502)).toBe(
			ENGINE_UNAVAILABLE_MESSAGE
		);
		expect(sanitizeEngineMessage('Database pool exhausted', 503)).toBe(ENGINE_UNAVAILABLE_MESSAGE);

		expect(
			sanitizeEngineMessage(
				'Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.',
				503
			)
		).toContain('interrupted restore');
		expect(
			sanitizeEngineMessage('API token verification is busy. Try again shortly.', 503)
		).toBe('API token verification is busy. Try again shortly.');
		expect(sanitizeEngineMessage('Librarr search failed: HTTP 401 Unauthorized', 502)).toBe(
			'Librarr search failed: HTTP 401 Unauthorized'
		);
		expect(sanitizeEngineMessage('Unable to fetch models.dev catalog: timed out', 502)).toBe(
			'Unable to fetch models.dev catalog: timed out'
		);
		expect(sanitizeEngineMessage('The SSO provider could not be reached', 502)).toBe(
			'The SSO provider could not be reached'
		);
		expect(sanitizeEngineMessage('Google Books preview failed: HTTP 503', 502)).toBe(
			'Google Books preview failed: HTTP 503'
		);
		expect(
			sanitizeEngineMessage('Librarr request failed: FileNotFoundError /var/run/librarr.sock', 502)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
	});

	it('forwards verified client IPs from request context and strips spoofed headers', async () => {
		const fetchMock = vi.fn().mockImplementation(() =>
			Promise.resolve(
				new Response(JSON.stringify({ ok: true }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		vi.stubGlobal('fetch', fetchMock);

		await withRequestContext({ clientIp: '198.51.100.42' }, () =>
			engine('/auth/login', {
				method: 'POST',
				headers: { 'x-bookward-client-ip': '203.0.113.9' },
				body: JSON.stringify({ username: 'reader', password: 'secret' })
			})
		);

		let [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
		let headers = new Headers(init.headers);
		expect(headers.get('x-bookward-client-ip')).toBe('198.51.100.42');

		await engine('/auth/config', {
			headers: {
				'x-bookward-client-ip': '203.0.113.9',
				'x-bookward-service': 'forged-secret'
			}
		});
		[, init] = fetchMock.mock.calls[1] as [string, RequestInit];
		headers = new Headers(init.headers);
		expect(headers.get('x-bookward-client-ip')).toBeNull();
		expect(headers.get('x-bookward-service')).toBeNull();
	});

	it('captures Retry-After seconds on HTTP 429 EngineError responses', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify({ detail: 'Too many failed password attempts.' }), {
					status: 429,
					headers: { 'content-type': 'application/json', 'retry-after': '840' }
				})
			)
		);

		await expect(engine('/auth/login', { method: 'POST', body: '{}' })).rejects.toMatchObject({
			status: 429,
			retryAfterSeconds: 840,
			message: 'Too many failed password attempts.'
		} satisfies Partial<EngineError>);
	});

	it('requires ENGINE_SERVICE_SECRET when ADDRESS_HEADER is set and warns on shared-bucket defaults', async () => {
		expect(() =>
			validateClientIpConfig({ ADDRESS_HEADER: 'x-forwarded-for', ENGINE_SERVICE_SECRET: '' })
		).toThrow(/ENGINE_SERVICE_SECRET must be set/);

		expect(() =>
			validateClientIpConfig({
				ADDRESS_HEADER: 'x-forwarded-for',
				ENGINE_SERVICE_SECRET: 'service-secret',
				XFF_DEPTH: '0'
			})
		).toThrow(/XFF_DEPTH must be a positive integer/);

		const warnings: string[] = [];
		validateClientIpConfig(
			{ ADDRESS_HEADER: '', ENGINE_SERVICE_SECRET: '' },
			{ warn: (msg) => warnings.push(msg) }
		);
		expect(warnings).toHaveLength(1);
		expect(warnings[0]).toContain('ENGINE_SERVICE_SECRET is not set');

		warnings.length = 0;
		validateClientIpConfig(
			{ ADDRESS_HEADER: '', ENGINE_SERVICE_SECRET: 'service-secret' },
			{ warn: (msg) => warnings.push(msg) }
		);
		expect(warnings).toHaveLength(1);
		expect(warnings[0]).toContain('ADDRESS_HEADER is not set');

		warnings.length = 0;
		validateClientIpConfig(
			{ ADDRESS_HEADER: 'x-forwarded-for', ENGINE_SERVICE_SECRET: 'service-secret', XFF_DEPTH: '2' },
			{ warn: (msg) => warnings.push(msg) }
		);
		expect(warnings).toHaveLength(0);

		vi.stubEnv('ADDRESS_HEADER', 'x-forwarded-for');
		vi.stubEnv('ENGINE_SERVICE_SECRET', '');
		await expect(engine('/auth/config')).rejects.toThrow(/ENGINE_SERVICE_SECRET must be set/);
	});

	it('maps HTTP 403 service_auth_mismatch responses to 503 EngineError, trims headers, and rate-limits warnings', async () => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date('2026-11-28T12:00:00Z'));
		const webSecret = ['web', 'secret', 'fixture'].join('-');
		const engineSecret = ['engine', 'secret', 'fixture'].join('-');
		vi.stubEnv('ENGINE_SERVICE_SECRET', `  ${webSecret}  `);
		vi.stubEnv('AFTERWORD_SERVICE_SECRET', engineSecret);
		const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);

		const fetchMock = vi.fn().mockImplementation(() =>
			Promise.resolve(
				new Response(
					JSON.stringify({
						detail: 'Engine service authentication mismatch.',
						code: SERVICE_AUTH_MISMATCH_CODE
					}),
					{
						status: 403,
						headers: {
							'content-type': 'application/json',
							'x-bookward-error-code': SERVICE_AUTH_MISMATCH_CODE
						}
					}
				)
			)
		);
		vi.stubGlobal('fetch', fetchMock);

		for (let attempt = 0; attempt < 4; attempt += 1) {
			let caught: unknown;
			try {
				await engine('/auth/me');
			} catch (error) {
				caught = error;
			}
			expect(caught).toBeInstanceOf(EngineError);
			expect((caught as EngineError).status).toBe(503);
			expect((caught as EngineError).message).toBe(SERVICE_AUTH_MISMATCH_MESSAGE);
			expect(isServiceAuthMismatch(caught)).toBe(true);
			expect(isEngineUnavailable(caught)).toBe(true);
			expect(engineStatus(caught)).toBe(503);
		}

		const [, firstInit] = fetchMock.mock.calls[0] as [string, RequestInit];
		expect(new Headers(firstInit.headers).get('x-bookward-service')).toBe(webSecret);
		expect(warnSpy).toHaveBeenCalledTimes(1);
		expect(warnSpy.mock.calls[0]?.[0]).toContain('ENGINE_SERVICE_SECRET');
		expect(warnSpy.mock.calls[0]?.[0]).toContain('AFTERWORD_SERVICE_SECRET');
		expect(warnSpy.mock.calls[0]?.[0]).not.toContain(webSecret);
		expect(warnSpy.mock.calls[0]?.[0]).not.toContain(engineSecret);

		// Advance past cooldown; next stream mismatch logs suppressed count.
		vi.advanceTimersByTime(SERVICE_AUTH_WARN_COOLDOWN_MS + 1_000);
		await expect(engineStream('/api/librarr/search/stream?q=dune')).rejects.toMatchObject({
			status: 503,
			code: SERVICE_AUTH_MISMATCH_CODE
		});
		expect(warnSpy).toHaveBeenCalledTimes(2);
		expect(warnSpy.mock.calls[1]?.[0]).toContain('(3 mismatched requests suppressed)');
		expect(sanitizeEngineMessage(`Leaked ${engineSecret}`, 403)).toBe('Leaked [redacted]');
	});

	it('runs non-blocking startup health probe and warns only on service_auth_mismatch', async () => {
		const probeSecret = ['probe', 'secret', 'fixture'].join('-');
		const warnings: string[] = [];

		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValueOnce(
				new Response(JSON.stringify({ ok: true }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		await expect(
			probeEngineServiceAuth(
				{ ENGINE_URL: 'http://127.0.0.1:8000', ENGINE_SERVICE_SECRET: ` ${probeSecret} ` },
				{ warn: (msg) => warnings.push(msg) }
			)
		).resolves.toBe(true);
		expect(warnings).toHaveLength(0);

		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValueOnce(
				new Response(JSON.stringify({ code: SERVICE_AUTH_MISMATCH_CODE }), {
					status: 403,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		await expect(
			probeEngineServiceAuth(
				{ ENGINE_URL: 'http://127.0.0.1:8000', ENGINE_SERVICE_SECRET: probeSecret },
				{ warn: (msg) => warnings.push(msg) }
			)
		).resolves.toBe(false);
		expect(warnings).toHaveLength(1);
		expect(warnings[0]).toContain('startup probe');
		expect(warnings[0]).not.toContain(probeSecret);

		// Transient connection refusal during startup returns false quietly without false mismatch warnings.
		resetServiceAuthWarningState();
		warnings.length = 0;
		vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('fetch failed')));
		await expect(
			probeEngineServiceAuth(
				{ ENGINE_URL: 'http://127.0.0.1:8000', ENGINE_SERVICE_SECRET: probeSecret },
				{ warn: (msg) => warnings.push(msg) }
			)
		).resolves.toBe(false);
		expect(warnings).toHaveLength(0);
	});
});
