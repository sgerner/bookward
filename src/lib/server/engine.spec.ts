import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	ADMIN_DELETE_DEFERRED_MESSAGE,
	ENGINE_UNAVAILABLE_MESSAGE,
	EngineError,
	IDENTITY_BACKUP_FAILED_MESSAGE,
	IMPORT_QUEUE_FULL_MESSAGE,
	LIBRARR_REQUEST_TIMEOUT_MS,
	LIBRARR_STREAM_TIMEOUT_MS,
	SELF_DELETE_DEFERRED_MESSAGE,
	SERVICE_AUTH_MISMATCH_CODE,
	SERVICE_AUTH_MISMATCH_MESSAGE,
	SERVICE_AUTH_WARN_COOLDOWN_MS,
	engine,
	engineFetch,
	engineStatus,
	engineStream,
	isEngineUnavailable,
	isServiceAuthMismatch,
	resetServiceAuthWarningState,
	resolveDeferredSessionUser,
	sanitizeEngineCode,
	sanitizeEngineMessage,
	sanitizeJobError,
	validateClientIpConfig
} from './engine';
import {
	ALLOWED_CLIENT_LABELS,
	DEFAULT_CLIENT_LABEL,
	type EngineVerificationTracker,
	parseClientLabel,
	resolveClientLabel,
	withRequestContext,
	withSessionToken
} from './request-context';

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
		const feedToken = ['bkf', 'fixture', 'tok99'].join('_');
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
			sanitizeEngineMessage(`Feed token ${feedToken} rejected`, 401)
		).toBe('Feed token [redacted] rejected');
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
		expect(
			sanitizeEngineMessage('Feed token verification is busy. Try again shortly.', 503)
		).toBe('Feed token verification is busy. Try again shortly.');
		expect(
			sanitizeEngineMessage(
				'Feed token verification is busy. Try again shortly. /data/afterword.db',
				503
			)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(sanitizeEngineMessage(IMPORT_QUEUE_FULL_MESSAGE, 503)).toBe(
			IMPORT_QUEUE_FULL_MESSAGE
		);
		expect(
			sanitizeEngineMessage(`${IMPORT_QUEUE_FULL_MESSAGE} /data/afterword.db`, 503)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage(`${IMPORT_QUEUE_FULL_MESSAGE} sqlite3.OperationalError`, 503)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(sanitizeEngineMessage(IDENTITY_BACKUP_FAILED_MESSAGE, 500)).toBe(
			IDENTITY_BACKUP_FAILED_MESSAGE
		);
		expect(
			sanitizeEngineMessage(`${IDENTITY_BACKUP_FAILED_MESSAGE} /data/auth.db`, 500)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage(`${IDENTITY_BACKUP_FAILED_MESSAGE} sqlite3.OperationalError`, 500)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage(`${IDENTITY_BACKUP_FAILED_MESSAGE} [Errno 28] No space left on device`, 500)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage(
				`${IDENTITY_BACKUP_FAILED_MESSAGE}\nTraceback (most recent call last)\n  File "/app/main.py", line 1`,
				500
			)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(sanitizeEngineMessage(SELF_DELETE_DEFERRED_MESSAGE, 503)).toBe(
			SELF_DELETE_DEFERRED_MESSAGE
		);
		expect(sanitizeEngineMessage(ADMIN_DELETE_DEFERRED_MESSAGE, 503)).toBe(
			ADMIN_DELETE_DEFERRED_MESSAGE
		);
		expect(
			sanitizeEngineMessage(`${SELF_DELETE_DEFERRED_MESSAGE} /data/profiles/u1.sqlite3`, 503)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(sanitizeEngineMessage('Librarr search failed: HTTP 401 Unauthorized', 502)).toBe(
			'Librarr search failed: HTTP 401 Unauthorized'
		);
		expect(
			sanitizeEngineMessage('Librarr connection test failed: connection refused', 502)
		).toBe('Librarr connection test failed: connection refused');
		expect(
			sanitizeEngineMessage(
				'Librarr connection test failed: upstream rejected Bearer tok123 at https://user:pw@librarr.local',
				502
			)
		).toBe(
			'Librarr connection test failed: upstream rejected Bearer [redacted] at https://[redacted]@librarr.local'
		);
		expect(
			sanitizeEngineMessage('Librarr connection test failed: connection refused', 500)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage('Librarr connection test failed: connection refused', 503)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(sanitizeEngineMessage('Unable to fetch models.dev catalog: timed out', 502)).toBe(
			'Unable to fetch models.dev catalog: timed out'
		);
		expect(
			sanitizeEngineMessage('Unable to fetch models from ollama endpoint: connection refused', 502)
		).toBe('Unable to fetch models from ollama endpoint: connection refused');
		expect(sanitizeEngineMessage('The SSO provider could not be reached', 502)).toBe(
			'The SSO provider could not be reached'
		);
		expect(sanitizeEngineMessage('Google Books preview failed: HTTP 503', 502)).toBe(
			'Google Books preview failed: HTTP 503'
		);
		expect(
			sanitizeEngineMessage('LLM connection check failed: HTTP 401: Incorrect API key [redacted]', 502)
		).toBe('LLM connection check failed: HTTP 401: Incorrect API key [redacted]');
		expect(
			sanitizeEngineMessage('LLM connection test failed: HTTP 401: Incorrect API key [redacted]', 502)
		).toBe('LLM connection test failed: HTTP 401: Incorrect API key [redacted]');
		expect(
			sanitizeEngineMessage('LLM connection verification failed: timed out after 8s', 502)
		).toBe('LLM connection verification failed: timed out after 8s');
		expect(
			sanitizeEngineMessage('Embedding connection test failed: HTTP 401: invalid_api_key', 502)
		).toBe('Embedding connection test failed: HTTP 401: invalid_api_key');
		expect(
			sanitizeEngineMessage(
				'Embedding connection test failed: sqlite3.OperationalError /var/lib/engine.db',
				502
			)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage('LLM connection check failed: sqlite3.OperationalError /var/lib/engine.db', 502)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage('LLM connection test failed: sqlite3.OperationalError /var/lib/engine.db', 502)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage('Librarr request failed: FileNotFoundError /var/run/librarr.sock', 502)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage(
				'Librarr connection test failed: FileNotFoundError /var/run/librarr.sock',
				502
			)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage(
				'Librarr connection test failed: Traceback (most recent call last)\n  File "/app/main.py", line 1',
				502
			)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
	});

	it('strips allowlisted network and DNS errno prefixes while preserving leak checks', () => {
		const allowedCases: ReadonlyArray<readonly [string, string]> = [
			['[Errno -2] Name or service not known', 'Name or service not known'],
			['[Errno -2] Name does not resolve', 'Name does not resolve'],
			[
				'[Errno 8] nodename nor servname provided, or not known',
				'nodename nor servname provided, or not known'
			],
			['[Errno -3] Temporary failure in name resolution', 'Temporary failure in name resolution'],
			['[Errno 2] Temporary failure in name resolution', 'Temporary failure in name resolution'],
			[
				'[Errno -4] Non-recoverable failure in name resolution',
				'Non-recoverable failure in name resolution'
			],
			[
				'[Errno 4] Non-recoverable failure in name resolution',
				'Non-recoverable failure in name resolution'
			],
			[
				'[Errno -5] No address associated with hostname',
				'No address associated with hostname'
			],
			[
				'[Errno 7] No address associated with nodename',
				'No address associated with nodename'
			],
			['[Errno 111] Connection refused', 'Connection refused'],
			['[Errno 61] Connection refused', 'Connection refused'],
			['[Errno 110] Connection timed out', 'Connection timed out'],
			['[Errno 60] Operation timed out', 'Operation timed out'],
			['[Errno 104] Connection reset by peer', 'Connection reset by peer'],
			['[Errno 54] Connection reset by peer', 'Connection reset by peer'],
			['[Errno 103] Software caused connection abort', 'Software caused connection abort'],
			['[Errno 53] Software caused connection abort', 'Software caused connection abort'],
			['[Errno 101] Network is unreachable', 'Network is unreachable'],
			['[Errno 51] Network is unreachable', 'Network is unreachable'],
			['[Errno 100] Network is down', 'Network is down'],
			['[Errno 50] Network is down', 'Network is down'],
			[
				'[Errno 102] Network dropped connection on reset',
				'Network dropped connection on reset'
			],
			[
				'[Errno 52] Network dropped connection on reset',
				'Network dropped connection on reset'
			],
			['[Errno 113] No route to host', 'No route to host'],
			['[Errno 65] No route to host', 'No route to host'],
			['[Errno 112] Host is down', 'Host is down'],
			['[Errno 64] Host is down', 'Host is down']
		];

		for (const [rawTag, expectedReason] of allowedCases) {
			expect(sanitizeEngineMessage(`Librarr connection test failed: ${rawTag}`, 502)).toBe(
				`Librarr connection test failed: ${expectedReason}`
			);
			expect(sanitizeEngineMessage(`Embedding provider check failed: ${rawTag}`, 400)).toBe(
				`Embedding provider check failed: ${expectedReason}`
			);
		}

		expect(
			sanitizeEngineMessage('LLM connection test failed: [Errno 111] Connection refused', 502)
		).toBe('LLM connection test failed: Connection refused');
		expect(
			sanitizeEngineMessage('LLM connection test failed: [Errno 61] Connection refused', 502)
		).toBe('LLM connection test failed: Connection refused');
		expect(
			sanitizeEngineMessage(
				'Librarr connection test failed: [Errno -2] Name or service not known at https://user:pw@librarr.local',
				502
			)
		).toBe(
			'Librarr connection test failed: Name or service not known at https://[redacted]@librarr.local'
		);
		expect(
			sanitizeEngineMessage('Unexpected worker failure: [Errno 111] Connection refused', 502)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);
		expect(
			sanitizeEngineMessage('Librarr connection test failed: [Errno 111] Connection refused', 500)
		).toBe(ENGINE_UNAVAILABLE_MESSAGE);

		const blockedErrnoPayloads = [
			'[Errno 13] Permission denied',
			'[Errno 2] No such file or directory',
			'[Errno 21] Is a directory',
			'[Errno 28] No space left on device',
			'[Errno 30] Read-only file system',
			'[Errno 8] Exec format error',
			'[Errno 111] Arbitrary internal message',
			'[Errno -2] Permission denied'
		];

		for (const payload of blockedErrnoPayloads) {
			expect(sanitizeEngineMessage(`Librarr connection test failed: ${payload}`, 502)).toBe(
				ENGINE_UNAVAILABLE_MESSAGE
			);
			expect(sanitizeEngineMessage(`Embedding provider check failed: ${payload}`, 400)).toBe(
				'The request could not be completed.'
			);
		}

		const combinedLeakPayloads = [
			'[Errno 111] Connection refused while reading /etc/bookward/config.toml',
			'[Errno -2] Name or service not known\nTraceback (most recent call last):\n  File "/app/main.py", line 12',
			'PermissionError: [Errno 111] Connection refused',
			'[Errno 111] Connection refused; [Errno 13] Permission denied',
			'[Errno -2] Name or service not known; [Errno 2] No such file or directory'
		];

		for (const payload of combinedLeakPayloads) {
			expect(sanitizeEngineMessage(`Librarr connection test failed: ${payload}`, 502)).toBe(
				ENGINE_UNAVAILABLE_MESSAGE
			);
			expect(sanitizeEngineMessage(`Embedding provider check failed: ${payload}`, 400)).toBe(
				'The request could not be completed.'
			);
		}
	});

	it('sanitizes stored job errors while surfacing safe network errno diagnostics', () => {
		expect(sanitizeJobError(null)).toBeNull();
		expect(sanitizeJobError(undefined)).toBeNull();
		expect(sanitizeJobError('   ')).toBeNull();
		expect(sanitizeJobError('[Errno 111] Connection refused')).toBe('Connection refused');
		expect(sanitizeJobError('[Errno 61] Connection refused')).toBe('Connection refused');
		expect(sanitizeJobError('[Errno -2] Name or service not known')).toBe(
			'Name or service not known'
		);
		expect(sanitizeJobError('[Errno 13] Permission denied')).toBe(
			'The request could not be completed.'
		);
		expect(sanitizeJobError('[Errno 2] No such file or directory')).toBe(
			'The request could not be completed.'
		);
		expect(
			sanitizeJobError('[Errno 111] Connection refused for /var/run/smtp.sock')
		).toBe('The request could not be completed.');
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

	it('captures Retry-After seconds on HTTP 429 and HTTP 503 EngineError responses', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn()
				.mockResolvedValueOnce(
					new Response(JSON.stringify({ detail: 'Too many failed password attempts.' }), {
						status: 429,
						headers: { 'content-type': 'application/json', 'retry-after': '840' }
					})
				)
				.mockResolvedValueOnce(
					new Response(
						JSON.stringify({ detail: 'Password verification is busy. Try again shortly.' }),
						{
							status: 503,
							headers: {
								'content-type': 'application/json',
								'cache-control': 'no-store',
								'retry-after': '1'
							}
						}
					)
				)
		);

		expect(
			 await engine('/auth/login', { method: 'POST', body: '{}' }).catch((error: unknown) => error)
		).toMatchObject({
			status: 429,
			retryAfterSeconds: 840,
			message: 'Too many failed password attempts.'
		} satisfies Partial<EngineError>);

		await expect(engine('/auth/login', { method: 'POST', body: '{}' })).rejects.toMatchObject({
			status: 503,
			retryAfterSeconds: 1,
			message: 'Password verification is busy. Try again shortly.'
		} satisfies Partial<EngineError>);
	});

	it('forwards allowlisted machine-readable error codes onto EngineError while scrubbing unsafe messages', async () => {
		expect(sanitizeEngineCode('account_disabled')).toBe('account_disabled');
		expect(sanitizeEngineCode('  stale_auth_time  ')).toBe('stale_auth_time');
		expect(sanitizeEngineCode('UPPER_CASE')).toBeUndefined();
		expect(sanitizeEngineCode('has-hyphen')).toBeUndefined();
		expect(sanitizeEngineCode('123start')).toBeUndefined();
		expect(sanitizeEngineCode('a'.repeat(65))).toBeUndefined();
		expect(sanitizeEngineCode(42)).toBeUndefined();

		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						detail: 'Traceback (most recent call last):\n  File "/app/oidc.py", line 10',
						code: 'oidc_provider_error'
					}),
					{
						status: 502,
						headers: { 'content-type': 'application/json' }
					}
				)
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						detail: 'This SSO account is disabled',
						code: 'account_disabled'
					}),
					{
						status: 403,
						headers: { 'content-type': 'application/json' }
					}
				)
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						detail: 'Stream rate limited',
						code: 'rate_limited'
					}),
					{
						status: 429,
						headers: { 'content-type': 'application/json', 'retry-after': '15' }
					}
				)
			);
		vi.stubGlobal('fetch', fetchMock);

		await expect(engine('/auth/oidc/callback?code=x&state=y')).rejects.toMatchObject({
			status: 502,
			message: ENGINE_UNAVAILABLE_MESSAGE,
			code: 'oidc_provider_error'
		} satisfies Partial<EngineError>);

		await expect(engine('/auth/oidc/callback?code=x&state=y')).rejects.toMatchObject({
			status: 403,
			message: 'This SSO account is disabled',
			code: 'account_disabled'
		} satisfies Partial<EngineError>);

		await expect(engineStream('/api/librarr/search/stream')).rejects.toMatchObject({
			status: 429,
			retryAfterSeconds: 15,
			message: 'Stream rate limited',
			code: 'rate_limited'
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

		// Non-mismatch 403 errors (e.g. must_change_password) stay 403 without triggering mismatch handling.
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						detail: 'Password change required before continuing.',
						code: 'must_change_password'
					}),
					{
						status: 403,
						headers: { 'content-type': 'application/json' }
					}
				)
			)
		);
		let domainForbidden: unknown;
		try {
			await engine('/api/overview');
		} catch (error) {
			domainForbidden = error;
		}
		expect(domainForbidden).toBeInstanceOf(EngineError);
		expect((domainForbidden as EngineError).status).toBe(403);
		expect((domainForbidden as EngineError).code).toBe('must_change_password');
		expect(isServiceAuthMismatch(domainForbidden)).toBe(false);
		expect(isEngineUnavailable(domainForbidden)).toBe(false);
		expect(warnSpy).toHaveBeenCalledTimes(2);
	});

	it('maps User-Agent strings to allowlisted coarse labels and strips spoofed client label headers', async () => {
		expect(
			parseClientLabel(
				'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:131.0) Gecko/20100101 Firefox/131.0'
			)
		).toBe('Firefox on macOS');
		expect(
			parseClientLabel(
				'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1'
			)
		).toBe('Safari on iPhone');
		expect(
			parseClientLabel(
				'Mozilla/5.0 (Linux; U; Android 2.0; en-us;) AppleWebKit/533.1 (KHTML, like Gecko) Version/4.0 Mobile Safari/533.1 (Kobo Touch)'
			)
		).toBe('Kobo e-reader');
		expect(
			parseClientLabel(
				'Mozilla/5.0 (X11; U; Linux armv7l like Android; en-us) AppleWebKit/531.2+ (KHTML, like Gecko) Version/5.0 Safari/533.2+ Kindle/3.0+'
			)
		).toBe('Kindle');
		expect(parseClientLabel('CustomAgent/9.9\r\ninjected: 1')).toBe(DEFAULT_CLIENT_LABEL);
		for (const sample of [
			'Firefox on macOS',
			'Safari on iPhone',
			'Kobo e-reader',
			'Kindle',
			DEFAULT_CLIENT_LABEL
		]) {
			expect(ALLOWED_CLIENT_LABELS.has(sample)).toBe(true);
		}

		expect(
			resolveClientLabel({
				request: new Request('https://bookward.test/account', {
					headers: { 'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/131.0.0.0' }
				})
			})
		).toBe('Edge on Windows');

		const fetchMock = vi.fn().mockImplementation(() =>
			Promise.resolve(
				new Response(JSON.stringify({ ok: true }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		vi.stubGlobal('fetch', fetchMock);

		await withRequestContext({ clientLabel: 'Kobo e-reader' }, () =>
			engine('/auth/login', {
				method: 'POST',
				headers: { 'x-bookward-client-label': 'Safari on iPhone' },
				body: '{}'
			})
		);

		let [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
		let headers = new Headers(init.headers);
		expect(headers.get('x-bookward-client-label')).toBe('Kobo e-reader');

		await withRequestContext({ clientLabel: 'Unallowlisted Custom String' }, () =>
			engine('/auth/login', {
				method: 'POST',
				headers: { 'x-bookward-client-label': 'Firefox on macOS' },
				body: '{}'
			})
		);
		[, init] = fetchMock.mock.calls[1] as [string, RequestInit];
		headers = new Headers(init.headers);
		expect(headers.get('x-bookward-client-label')).toBeNull();
	});

	it('keeps a 30-second default timeout budget and honors explicit timeoutMs overrides', async () => {
		const timeoutSpy = vi.spyOn(AbortSignal, 'timeout');
		vi.stubGlobal(
			'fetch',
			vi.fn().mockImplementation(() =>
				Promise.resolve(
					new Response(JSON.stringify({ ok: true }), {
						status: 200,
						headers: { 'content-type': 'application/json' }
					})
				)
			)
		);

		await engine('/api/overview');
		await engine('/api/settings', { method: 'PUT', body: '{}' }, 120_000);

		expect(timeoutSpy).toHaveBeenNthCalledWith(1, 30_000);
		expect(timeoutSpy).toHaveBeenNthCalledWith(2, 120_000);
		timeoutSpy.mockRestore();
	});

	it('gives engineStream Librarr stream timeout headroom by default and honors explicit timeoutMs overrides', async () => {
		expect(LIBRARR_REQUEST_TIMEOUT_MS).toBe(40_000);
		expect(LIBRARR_STREAM_TIMEOUT_MS).toBe(65_000);

		const timeoutSpy = vi.spyOn(AbortSignal, 'timeout');
		vi.stubGlobal(
			'fetch',
			vi.fn().mockImplementation(() =>
				Promise.resolve(
					new Response('event: complete\ndata: {}\n\n', {
						status: 200,
						headers: { 'content-type': 'text/event-stream; charset=utf-8' }
					})
				)
			)
		);

		await engineStream('/api/librarr/search/stream?q=dune&media_type=ebook');
		await engineStream('/api/librarr/search/stream?q=dune&media_type=ebook', undefined, 75_000);

		expect(timeoutSpy).toHaveBeenNthCalledWith(1, LIBRARR_STREAM_TIMEOUT_MS);
		expect(timeoutSpy).toHaveBeenNthCalledWith(2, 75_000);
		timeoutSpy.mockRestore();
	});

	it('propagates x-bookward-profile from request context and records verification outcomes across engine, engineStream, and engineFetch', async () => {
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ ok: true }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
			)
			.mockResolvedValueOnce(
				new Response('<opml></opml>', {
					status: 200,
					headers: { 'content-type': 'application/xml' }
				})
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						detail: 'This page belongs to a different profile. Reload before continuing.',
						code: 'profile_mismatch'
					}),
					{ status: 409, headers: { 'content-type': 'application/json' } }
				)
			)
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ ok: true }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
			);
		vi.stubGlobal('fetch', fetchMock);

		const tracker: EngineVerificationTracker = { outcome: 'not_called' };
		await withRequestContext(
			{
				sessionToken: 'session-1',
				expectedProfileId: 'alice-profile',
				verification: tracker
			},
			async () => {
				await engine('/api/candidates/quality', {
					headers: { 'x-bookward-profile': 'caller-spoofed' }
				});
				expect(tracker.outcome).toBe('authenticated');

				const xmlRes = await engineFetch('/api/sources/opml', undefined, 'application/xml');
				expect(await xmlRes.text()).toBe('<opml></opml>');

				await expect(engineStream('/api/librarr/search/stream')).rejects.toMatchObject({
					status: 409,
					code: 'profile_mismatch'
				});
				expect(tracker.outcome).toBe('profile_mismatch');

				// Subsequent 200 cannot overwrite a recorded auth failure outcome.
				await engine('/api/overview');
				expect(tracker.outcome).toBe('profile_mismatch');

				// Deferred load helper short-circuits without an extra /auth/me fetch when auth failed.
				const deferred = await resolveDeferredSessionUser({});
				expect(deferred).toBe('failed');
			}
		);

		expect(fetchMock).toHaveBeenCalledTimes(4);
		for (const [, init] of fetchMock.mock.calls as Array<[string, RequestInit]>) {
			const headers = new Headers(init.headers);
			expect(headers.get('x-bookward-session')).toBe('session-1');
			expect(headers.get('x-bookward-profile')).toBe('alice-profile');
		}

		// Concurrent resolveDeferredSessionUser calls (e.g. +layout.server.ts + +page.server.ts) share one /auth/me fetch.
		fetchMock.mockReset();
		fetchMock.mockResolvedValue(
			new Response(
				JSON.stringify({
					id: 'u1',
					profile_id: 'alice-profile',
					username: 'alice',
					display_name: 'Alice',
					role: 'user',
					must_change_password: false
				}),
				{ status: 200, headers: { 'content-type': 'application/json' } }
			)
		);
		const sharedLocals: App.Locals = {};
		await withRequestContext(
			{
				sessionToken: 'session-1',
				expectedProfileId: 'alice-profile',
				verification: { outcome: 'authenticated' }
			},
			async () => {
				const [layoutStatus, pageStatus] = await Promise.all([
					resolveDeferredSessionUser(sharedLocals),
					resolveDeferredSessionUser(sharedLocals)
				]);
				expect(layoutStatus).toBe('ready');
				expect(pageStatus).toBe('ready');
				expect(sharedLocals.user?.profile_id).toBe('alice-profile');
			}
		);
		expect(fetchMock).toHaveBeenCalledTimes(1);

		// Upstream 5xx outages without post-auth markers record 'unavailable', whereas #437 restore_fence and private-scoped 5xx errors record 'authenticated'.
		fetchMock.mockReset();
		fetchMock
			.mockResolvedValueOnce(
				new Response(JSON.stringify({ detail: 'Bad Gateway' }), {
					status: 502,
					headers: { 'content-type': 'application/json' }
				})
			)
			.mockResolvedValueOnce(
				new Response(
					JSON.stringify({
						detail:
							'Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.',
						code: 'restore_fence'
					}),
					{
						status: 503,
						headers: {
							'content-type': 'application/json',
							'cache-control': 'private, no-store'
						}
					}
				)
			);

		const outageTracker: EngineVerificationTracker = { outcome: 'not_called' };
		await withRequestContext(
			{ sessionToken: 'session-1', verification: outageTracker },
			async () => {
				await expect(engine('/api/telemetry/events')).rejects.toMatchObject({ status: 502 });
			}
		);
		expect(outageTracker.outcome).toBe('unavailable');

		const fenceTracker: EngineVerificationTracker = { outcome: 'not_called' };
		await withRequestContext(
			{ sessionToken: 'session-1', verification: fenceTracker },
			async () => {
				await expect(engine('/api/overview')).rejects.toMatchObject({
					status: 503,
					code: 'restore_fence'
				});
			}
		);
		expect(fenceTracker.outcome).toBe('authenticated');

		fetchMock.mockResolvedValueOnce(
			new Response(JSON.stringify({ detail: IDENTITY_BACKUP_FAILED_MESSAGE }), {
				status: 500,
				headers: { 'content-type': 'application/json' }
			})
		);
		const backupFailureTracker: EngineVerificationTracker = { outcome: 'not_called' };
		await withRequestContext(
			{ sessionToken: 'session-1', verification: backupFailureTracker },
			async () => {
				await expect(
					engine('/admin/auth-backups/create', { method: 'POST', body: '{}' })
				).rejects.toMatchObject({
					status: 500,
					message: IDENTITY_BACKUP_FAILED_MESSAGE
				});
			}
		);
		expect(backupFailureTracker.outcome).toBe('authenticated');

		const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
		fetchMock.mockReset();
		fetchMock.mockResolvedValue(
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
		);
		const mismatchTracker: EngineVerificationTracker = { outcome: 'not_called' };
		const mismatchLocals: App.Locals = {};
		await withRequestContext(
			{ sessionToken: 'session-1', verification: mismatchTracker },
			async () => {
				await expect(engineFetch('/api/sources/opml', undefined, 'application/xml')).rejects.toMatchObject({
					status: 503,
					code: SERVICE_AUTH_MISMATCH_CODE
				});
				expect(await resolveDeferredSessionUser(mismatchLocals)).toBe('failed');
			}
		);
		expect(mismatchTracker.outcome).toBe('unavailable');
		expect(mismatchTracker.unavailableReason).toBe(SERVICE_AUTH_MISMATCH_CODE);
		expect(mismatchLocals.engineUnavailableReason).toBe(SERVICE_AUTH_MISMATCH_CODE);
		expect(warnSpy).toHaveBeenCalledTimes(1);
	});
});
