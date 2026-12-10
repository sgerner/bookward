import { once } from 'node:events';
import http from 'node:http';
import { registerHooks } from 'node:module';
import type { AddressInfo } from 'node:net';
import { forwardedAddress } from '@sveltejs/adapter-server/runtime';
import { isActionFailure, isHttpError, isRedirect } from '@sveltejs/kit';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { handle, init, isPublicApiPath, withSecurityHeaders } from './hooks.server';
import { RESTORE_FENCE_DETAIL } from '#lib/restore-fence.js';
import {
	ENGINE_UNAVAILABLE_MESSAGE,
	SERVICE_AUTH_MISMATCH_CODE,
	SERVICE_AUTH_MISMATCH_MESSAGE,
	engine,
	engineFetch,
	resetServiceAuthWarningState
} from '#lib/server/engine.js';
import {
	currentClientIp,
	currentSessionToken,
	resetClientAddressFallbackWarning
} from '#lib/server/request-context.js';
import { load as layoutLoad } from './routes/+layout.server';
import { actions as homeActions, load as homeLoad } from './routes/+page.server';
import { load as accountLoad } from './routes/account/+page.server';
import { load as adminLoad } from './routes/admin/+page.server';
import { GET as getBackups } from './routes/api/backups/+server';
import { GET as getCandidatesQuality } from './routes/api/candidates/quality/+server';
import { PUT as putReadingHistoryItem } from './routes/api/reading-history/[id]/+server';
import { GET as getReadingHistoryScores } from './routes/api/reading-history/scores/+server';
import { GET as getRecommendations } from './routes/api/recommendations/+server';
import { GET as getOpml } from './routes/api/sources/opml/+server';
import { POST as postTelemetry } from './routes/api/telemetry/+server';
import { actions as loginActions } from './routes/login/+page.server';
import { attachOriginGuard, prepareRuntimeEnv } from '../server.js';

type AdapterResponder = (request: Request) => Promise<Response>;

const adapterBridge = globalThis as typeof globalThis & {
	__bookwardHooksSpecRespond?: AdapterResponder;
};

let adapterRunId = 0;

const ADAPTER_SHIM_SOURCE = [
	'export const server = {',
	'  init: () => Promise.resolve(),',
	'  respond: (request) => globalThis.__bookwardHooksSpecRespond(request)',
	'};',
	'export const dir = "/nonexistent";',
	'export const env_prefix = "";',
	'export const base = "";',
	'export const app_path = "_app";',
	'export const origin = undefined;',
	'export const mime_types = {};',
	'export const assets = { entries: [], aliases: [] };',
	'export const prerendered_assets = { entries: [], aliases: [] };'
].join('\n');

const ADAPTER_SHIM_URL = `data:text/javascript,${encodeURIComponent(ADAPTER_SHIM_SOURCE)}`;

registerHooks({
	resolve(specifier, context, nextResolve) {
		if (specifier === '#@sveltejs/adapter-node') {
			return { url: ADAPTER_SHIM_URL, shortCircuit: true };
		}
		if (
			specifier.startsWith('./') &&
			context.parentURL?.includes('/@sveltejs/adapter-node/src/')
		) {
			const resolved = nextResolve(specifier, context);
			return { ...resolved, url: `${resolved.url.split('?')[0]}?hooksSpecRun=${adapterRunId}` };
		}
		return nextResolve(specifier, context);
	}
});

const adapterRespond = vi.fn<AdapterResponder>();
adapterBridge.__bookwardHooksSpecRespond = (request) => adapterRespond(request);

afterEach(() => {
	resetClientAddressFallbackWarning();
	resetServiceAuthWarningState();
	vi.unstubAllGlobals();
	vi.unstubAllEnvs();
	vi.restoreAllMocks();
	adapterRespond.mockReset();
});

function eventFor(request: Request, session?: string) {
	return {
		url: new URL(request.url),
		request,
		locals: {},
		cookies: {
			get: (name: string) => (name === 'bookward_session' ? session : undefined),
			set: vi.fn(),
			delete: vi.fn()
		}
	} as never;
}

function mockSessionLookup(profileId = 'alice-profile') {
	const fetchMock = vi.fn().mockImplementation(
		() =>
			new Response(
				JSON.stringify({
					id: 'alice',
					profile_id: profileId,
					username: 'alice',
					display_name: 'Alice',
					role: 'user',
					must_change_password: false
				}),
				{ status: 200, headers: { 'content-type': 'application/json' } }
			)
	);
	vi.stubGlobal('fetch', fetchMock);
	return fetchMock;
}

function serializeCookie(
	name: string,
	value: string,
	options: { path?: string; httpOnly?: boolean; secure?: boolean; sameSite?: string; maxAge?: number }
): string {
	const parts = [`${name}=${encodeURIComponent(value)}`];
	if (options.path) parts.push(`Path=${options.path}`);
	if (options.maxAge !== undefined) parts.push(`Max-Age=${options.maxAge}`);
	if (options.httpOnly) parts.push('HttpOnly');
	if (options.sameSite) {
		parts.push(`SameSite=${options.sameSite[0].toUpperCase()}${options.sameSite.slice(1)}`);
	}
	if (options.secure) parts.push('Secure');
	return parts.join('; ');
}

describe('authentication boundary', () => {
	it('recognizes only the versioned API paths as token-authenticated routes', () => {
		expect(isPublicApiPath('/api/v1')).toBe(true);
		expect(isPublicApiPath('/api/v1/recommendations')).toBe(true);
		expect(isPublicApiPath('/api/v1/%72ecommendations')).toBe(true);
		expect(isPublicApiPath('/api/v1/%2e%2e/settings')).toBe(false);
		expect(isPublicApiPath('/api/v1/%5c%2e%2e%5csettings')).toBe(false);
		expect(isPublicApiPath('/api/v10/recommendations')).toBe(false);
		expect(isPublicApiPath('/settings')).toBe(false);
	});

	it('adds baseline browser security headers to every response', () => {
		const response = withSecurityHeaders(new Response('ok'));

		expect(response.headers.get('x-content-type-options')).toBe('nosniff');
		expect(response.headers.get('x-frame-options')).toBe('DENY');
		expect(response.headers.get('referrer-policy')).toBe('strict-origin-when-cross-origin');
		expect(response.headers.get('permissions-policy')).toBe('camera=(), geolocation=(), microphone=()');
	});

	it('allows public v1 API docs and OpenAPI routes without a browser session and applies security headers', async () => {
		for (const docPath of [
			'/api/v1/docs',
			'/api/v1/openapi.json',
			'/api/v1/docs/assets/swagger-ui-bundle.js',
			'/api/v1/docs/assets/swagger-ui.css'
		]) {
			expect(isPublicApiPath(docPath)).toBe(true);
			const resolve = vi.fn().mockResolvedValue(
				new Response('ok', { status: 200, headers: { 'content-type': 'text/html; charset=utf-8' } })
			);
			const response = await handle({
				event: eventFor(new Request(`http://afterword.test${docPath}`)),
				resolve
			} as never);

			expect(resolve).toHaveBeenCalledTimes(1);
			expect(response.status).toBe(200);
			expect(response.headers.get('x-content-type-options')).toBe('nosniff');
			expect(response.headers.get('x-frame-options')).toBe('DENY');
			expect(response.headers.get('referrer-policy')).toBe('strict-origin-when-cross-origin');
			expect(response.headers.get('permissions-policy')).toBe('camera=(), geolocation=(), microphone=()');
		}
	});

	it('denies private API routes without a browser session', async () => {
		const request = new Request('http://afterword.test/api/telemetry');
		const response = await handle({
			event: eventFor(request),
			resolve: vi.fn()
		} as never);

		expect(response.status).toBe(401);
	});

	it('rejects cross-origin mutations before resolving the session', async () => {
		const fetchMock = mockSessionLookup();
		const request = new Request('http://afterword.test/api/telemetry', {
			method: 'POST',
			headers: { origin: 'https://attacker.test', 'content-type': 'application/json' },
			body: JSON.stringify({ expected_profile_id: 'alice-profile', events: [] })
		});
		const response = await handle({
			event: eventFor(request, 'valid-session'),
			resolve: vi.fn()
		} as never);

		expect(response.status).toBe(403);
		await expect(response.json()).resolves.toEqual({
			detail: 'Request origin could not be verified',
			message: 'Request origin could not be verified'
		});
		expect(fetchMock).not.toHaveBeenCalled();
	});

	it('never lowers Secure when refreshing session cookies unless a plain-HTTP ORIGIN is explicitly configured', async () => {
		mockSessionLookup();
		vi.stubEnv('ORIGIN', '');

		const unconfiguredHttpEvent = eventFor(new Request('http://books.example.com/'), 'valid-session');
		await handle({
			event: unconfiguredHttpEvent,
			resolve: vi.fn(() => Promise.resolve(new Response('ok')))
		} as never);
		expect(
			(unconfiguredHttpEvent as { cookies: { set: ReturnType<typeof vi.fn> } }).cookies.set
		).toHaveBeenCalledWith(
			'bookward_session',
			'valid-session',
			expect.objectContaining({ httpOnly: true, secure: true, sameSite: 'lax', path: '/' })
		);

		vi.stubEnv('ORIGIN', 'http://127.0.0.1:3000');
		const explicitHttpEvent = eventFor(new Request('http://127.0.0.1:3000/'), 'valid-session');
		await handle({
			event: explicitHttpEvent,
			resolve: vi.fn(() => Promise.resolve(new Response('ok')))
		} as never);
		expect(
			(explicitHttpEvent as { cookies: { set: ReturnType<typeof vi.fn> } }).cookies.set
		).toHaveBeenCalledWith(
			'bookward_session',
			'valid-session',
			expect.objectContaining({ httpOnly: true, secure: false, sameSite: 'lax', path: '/' })
		);

		vi.stubGlobal(
			'fetch',
			vi.fn().mockImplementation(
				() =>
					new Response(JSON.stringify({ detail: 'Invalid session' }), {
						status: 401,
						headers: { 'content-type': 'application/json' }
					})
			)
		);
		const expiredHttpsEvent = eventFor(new Request('https://books.example.com/login'), 'expired');
		await handle({
			event: expiredHttpsEvent,
			resolve: vi.fn(() => Promise.resolve(new Response('ok')))
		} as never);
		expect(
			(expiredHttpsEvent as { cookies: { delete: ReturnType<typeof vi.fn> } }).cookies.delete
		).toHaveBeenCalledWith('bookward_session', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/'
		});
	});

	it('sets and refreshes Secure session cookies on forwarded https requests with PROTOCOL_HEADER=x-forwarded-proto', async () => {
		vi.stubEnv('ORIGIN', '');
		vi.stubEnv('PROTOCOL_HEADER', 'x-forwarded-proto');
		const originConfig = prepareRuntimeEnv(process.env);

		adapterRunId += 1;
		const adapterHandlerUrl = `${new URL(
			'../node_modules/@sveltejs/adapter-node/src/handler.js',
			import.meta.url
		).href}?hooksSpecRun=${adapterRunId}`;
		const { handler } = (await import(/* @vite-ignore */ adapterHandlerUrl)) as {
			handler: (
				req: http.IncomingMessage,
				res: http.ServerResponse,
				next: () => void
			) => unknown;
		};

		vi.stubGlobal(
			'fetch',
			vi.fn().mockImplementation((input: string | URL | Request) => {
				const target = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
				if (target.endsWith('/auth/login')) {
					return new Response(
						JSON.stringify({ session_token: 'forwarded-https-session', max_age: 86400 }),
						{ status: 200, headers: { 'content-type': 'application/json' } }
					);
				}
				return new Response(
					JSON.stringify({
						id: 'alice',
						profile_id: 'alice-profile',
						username: 'alice',
						display_name: 'Alice',
						role: 'user',
						must_change_password: false
					}),
					{ status: 200, headers: { 'content-type': 'application/json' } }
				);
			})
		);

		const recordedSetOptions: Array<Record<string, unknown>> = [];
		adapterRespond.mockImplementation(async (request) => {
			const cookieHeader = request.headers.get('cookie') ?? '';
			const sessionMatch = /(?:^|;\s*)bookward_session=([^;]+)/.exec(cookieHeader);
			const incomingSession = sessionMatch ? decodeURIComponent(sessionMatch[1]) : undefined;
			const setCookies: string[] = [];
			const cookies = {
				get: (name: string) => (name === 'bookward_session' ? incomingSession : undefined),
				set: (name: string, value: string, opts: Record<string, unknown>) => {
					recordedSetOptions.push(opts);
					setCookies.push(serializeCookie(name, value, opts));
				},
				delete: (name: string, opts: Record<string, unknown>) => {
					setCookies.push(serializeCookie(name, '', { ...opts, maxAge: 0 }));
				}
			};

			const response = await handle({
				event: {
					url: new URL(request.url),
					request,
					locals: {},
					cookies
				} as never,
				resolve: async (resolvedEvent: { url: URL; request: Request; cookies: typeof cookies }) => {
					if (
						resolvedEvent.request.method === 'POST' &&
						resolvedEvent.url.pathname === '/login'
					) {
						try {
							await loginActions.login(resolvedEvent as never);
						} catch (err) {
							if (isRedirect(err)) {
								return new Response(null, {
									status: err.status,
									headers: { location: err.location }
								});
							}
							throw err;
						}
					}
					return new Response('ok', { status: 200 });
				}
			} as never);

			const headers = new Headers(response.headers);
			for (const cookie of setCookies) {
				headers.append('set-cookie', cookie);
			}
			return new Response(response.body, { status: response.status, headers });
		});

		const server = attachOriginGuard(
			http.createServer((req, res) =>
				handler(req, res, () => {
					res.statusCode = 404;
					res.end();
				})
			),
			originConfig
		);
		onTestFinished(async () => {
			server.closeAllConnections?.();
			await new Promise<void>((resolveClose) => server.close(() => resolveClose()));
		});
		server.listen(0, '127.0.0.1');
		await once(server, 'listening');
		const { port } = server.address() as AddressInfo;

		const sendForwarded = (options: {
			method: string;
			path: string;
			headers: Record<string, string>;
			body?: string;
		}) =>
			new Promise<{ status: number; setCookie: string }>((resolveRes, rejectRes) => {
				const payload = options.body ? Buffer.from(options.body, 'utf8') : undefined;
				const req = http.request(
					{
						host: '127.0.0.1',
						port,
						method: options.method,
						path: options.path,
						headers: {
							...(payload ? { 'content-length': String(payload.byteLength) } : {}),
							...options.headers
						}
					},
					(res) => {
						res.resume();
						res.on('end', () => {
							resolveRes({
								status: res.statusCode ?? 0,
								setCookie: [res.headers['set-cookie'] ?? []].flat().join('; ')
							});
						});
					}
				);
				req.on('error', rejectRes);
				if (payload) req.write(payload);
				req.end();
			});

		const loginForm = new URLSearchParams({
			username: 'alice',
			password: 'Valid-login-password-1'
		}).toString();
		const loginRes = await sendForwarded({
			method: 'POST',
			path: '/login?/login',
			headers: {
				host: 'books.example.com',
				origin: 'https://books.example.com',
				'x-forwarded-proto': 'https',
				'content-type': 'application/x-www-form-urlencoded'
			},
			body: loginForm
		});
		expect(loginRes.status).toBe(303);
		expect(loginRes.setCookie).toContain('bookward_session=forwarded-https-session');
		expect(loginRes.setCookie).toContain('Secure');

		const refreshRes = await sendForwarded({
			method: 'GET',
			path: '/',
			headers: {
				host: 'books.example.com',
				'x-forwarded-proto': 'https',
				cookie: 'bookward_session=forwarded-https-session'
			}
		});
		expect(refreshRes.status).toBe(200);
		expect(refreshRes.setCookie).toContain('bookward_session=forwarded-https-session');
		expect(refreshRes.setCookie).toContain('Secure');
		expect(recordedSetOptions).toEqual([
			expect.objectContaining({ httpOnly: true, secure: true, sameSite: 'lax', path: '/' }),
			expect.objectContaining({ httpOnly: true, secure: true, sameSite: 'lax', path: '/' })
		]);
	});

	it('binds authenticated mutations to the current profile and request session', async () => {
		mockSessionLookup();
		const request = new Request('http://afterword.test/api/telemetry', {
			method: 'POST',
			headers: { origin: 'http://afterword.test', 'content-type': 'application/json' },
			body: JSON.stringify({ expected_profile_id: 'other-profile', events: [] })
		});
		const mismatch = await handle({
			event: eventFor(request, 'valid-session'),
			resolve: vi.fn()
		} as never);
		expect(mismatch.status).toBe(409);
		await expect(mismatch.json()).resolves.toEqual({
			detail: 'This page belongs to a different profile. Reload before continuing.',
			message: 'This page belongs to a different profile. Reload before continuing.'
		});

		const validRequest = new Request('http://afterword.test/api/telemetry', {
			method: 'POST',
			headers: { origin: 'http://afterword.test', 'content-type': 'application/json' },
			body: JSON.stringify({ expected_profile_id: 'alice-profile', events: [] })
		});
		let sessionInRoute: string | undefined;
		const response = await handle({
			event: eventFor(validRequest, 'valid-session'),
			resolve: vi.fn(() => {
				sessionInRoute = currentSessionToken();
				return Promise.resolve(new Response('ok'));
			})
		} as never);
		expect(response.status).toBe(200);
		expect(sessionInRoute).toBe('valid-session');
	});

	it('rejects cross-profile form actions and profile-bound GET fetches with HTTP 409', async () => {
		mockSessionLookup('alice-profile');
		const form = new URLSearchParams({ __profile_id: 'bob-profile', id: '15' });
		const formMismatch = await handle({
			event: eventFor(new Request('http://afterword.test/?/markRead', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: form.toString()
			}), 'valid-session'),
			resolve: vi.fn()
		} as never);
		expect(formMismatch.status).toBe(409);

		const sliceMismatch = await handle({
			event: eventFor(new Request('http://afterword.test/api/recommendations?status=maybe_later&limit=24&offset=0', {
				headers: { 'x-bookward-profile': 'bob-profile' }
			}), 'valid-session'),
			resolve: vi.fn()
		} as never);
		expect(sliceMismatch.status).toBe(409);
	});

	it('returns both detail and message on 401, 403, 409, and 503 JSON responses', async () => {
		const unauthResponse = await handle({
			event: eventFor(new Request('http://afterword.test/api/recommendations')),
			resolve: vi.fn()
		} as never);
		expect(unauthResponse.status).toBe(401);
		const unauthPayload = await unauthResponse.json();
		expect(unauthPayload.detail).toContain('Authentication required');
		expect(unauthPayload.message).toBe(unauthPayload.detail);

		const crossOriginResponse = await handle({
			event: eventFor(
				new Request('http://afterword.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'https://attacker.test', 'content-type': 'application/json' },
					body: '{}'
				}),
				'valid-session'
			),
			resolve: vi.fn()
		} as never);
		expect(crossOriginResponse.status).toBe(403);
		const crossOriginPayload = await crossOriginResponse.json();
		expect(crossOriginPayload.message).toBe(crossOriginPayload.detail);

		mockSessionLookup('alice-profile');
		const conflictResponse = await handle({
			event: eventFor(
				new Request('http://afterword.test/api/recommendations', {
					headers: { 'x-bookward-profile': 'bob-profile' }
				}),
				'valid-session'
			),
			resolve: vi.fn()
		} as never);
		expect(conflictResponse.status).toBe(409);
		const conflictPayload = await conflictResponse.json();
		expect(conflictPayload.detail).toContain('different profile');
		expect(conflictPayload.message).toBe(conflictPayload.detail);

		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')));
		const outageApiEvent = eventFor(new Request('http://afterword.test/api/recommendations'), 'valid-session');
		const outageResponse = await handle({
			event: outageApiEvent,
			resolve: vi.fn()
		} as never);
		expect(outageResponse.status).toBe(503);
		const outagePayload = await outageResponse.json();
		expect(outagePayload.message).toBe(outagePayload.detail);
		expect((outageApiEvent as { cookies: { delete: ReturnType<typeof vi.fn> } }).cookies.delete).not.toHaveBeenCalled();
	});

	it('retains bookward_session and passes locals.engineUnavailable on page loads during engine outages', async () => {
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')));

		for (const pathname of ['/', '/login', '/account', '/admin']) {
			const event = eventFor(new Request(`http://afterword.test${pathname}`), 'valid-session') as {
				locals: App.Locals;
				cookies: { delete: ReturnType<typeof vi.fn> };
			};
			const resolve = vi.fn().mockResolvedValue(new Response('<main id="main-content"></main>', { status: 503 }));
			const response = await handle({ event: event as never, resolve } as never);

			expect(response.status).toBe(503);
			expect(event.locals.engineUnavailable).toBe(true);
			expect(event.cookies.delete).not.toHaveBeenCalled();
			expect(resolve).toHaveBeenCalledTimes(1);
		}
	});

	it('fails closed with HTTP 503 on mutations during engine outages without clearing the session cookie', async () => {
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')));

		const preflightMutationEvent = eventFor(
			new Request('http://afterword.test/account?/changePassword', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile' })
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const preflightResolve = vi.fn();
		const preflightResponse = await handle({
			event: preflightMutationEvent as never,
			resolve: preflightResolve
		} as never);
		expect(preflightResponse.status).toBe(503);
		expect(preflightResolve).not.toHaveBeenCalled();
		expect(preflightMutationEvent.cookies.delete).not.toHaveBeenCalled();

		const bypassedMutationEvent = eventFor(
			new Request('http://afterword.test/?/decide', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const bypassedResolve = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));

		const response = await handle({
			event: bypassedMutationEvent as never,
			resolve: bypassedResolve
		} as never);
		expect(response.status).toBe(503);
		expect(bypassedResolve).toHaveBeenCalledTimes(1);
		expect(bypassedMutationEvent.cookies.delete).not.toHaveBeenCalled();
	});

	it('renders HTML with <main> on unhydrated 409 form posts while keeping the session active', async () => {
		mockSessionLookup('alice-profile');
		const event = eventFor(
			new Request('http://afterword.test/auth/logout', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'text/html,application/xhtml+xml',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'stale-profile' })
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const resolve = vi.fn();

		const response = await handle({ event: event as never, resolve } as never);
		const body = await response.text();

		expect(response.status).toBe(409);
		expect(response.headers.get('content-type')).toContain('text/html');
		expect(body).toContain('<main id="main-content"');
		expect(body).toContain('This page belongs to a different profile. Reload before continuing.');
		expect(resolve).not.toHaveBeenCalled();
		expect(event.cookies.delete).not.toHaveBeenCalled();
	});

	it('propagates verified client IPs to unauthenticated and authenticated handlers and survives missing proxy headers', async () => {
		let loginClientIp: string | undefined;
		const loginEvent = {
			...(eventFor(new Request('http://afterword.test/login')) as Record<string, unknown>),
			getClientAddress: () => '198.51.100.42'
		};
		const loginResponse = await handle({
			event: loginEvent as never,
			resolve: vi.fn(() => {
				loginClientIp = currentClientIp();
				return Promise.resolve(new Response('login'));
			})
		} as never);
		expect(loginResponse.status).toBe(200);
		expect(loginClientIp).toBe('198.51.100.42');

		const fallbackWarnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
		let fallbackClientIp: string | undefined;
		const localEventWithoutProxyHeader = {
			...(eventFor(new Request('http://afterword.test/login')) as Record<string, unknown>),
			getClientAddress: () => {
				throw new Error('Address header was specified with ADDRESS_HEADER=x-forwarded-for but is absent from request');
			},
			platform: { req: { socket: { remoteAddress: '127.0.0.1' } } }
		};
		const fallbackResponse = await handle({
			event: localEventWithoutProxyHeader as never,
			resolve: vi.fn(() => {
				fallbackClientIp = currentClientIp();
				return Promise.resolve(new Response('ok'));
			})
		} as never);
		expect(fallbackResponse.status).toBe(200);
		expect(fallbackClientIp).toBe('127.0.0.1');
		expect(fallbackWarnSpy).toHaveBeenCalledTimes(1);
		expect(fallbackWarnSpy).toHaveBeenCalledWith(
			expect.stringContaining('Configured ADDRESS_HEADER could not resolve a client IP')
		);

		// Subsequent missing-header requests still fall back cleanly without spamming logs.
		const secondFallback = await handle({
			event: localEventWithoutProxyHeader as never,
			resolve: vi.fn(() => Promise.resolve(new Response('ok')))
		} as never);
		expect(secondFallback.status).toBe(200);
		expect(fallbackWarnSpy).toHaveBeenCalledTimes(1);
	});

	it('validates ADDRESS_HEADER / ENGINE_SERVICE_SECRET in init and resolves XFF_DEPTH hops accurately', async () => {
		const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);

		vi.stubEnv('ADDRESS_HEADER', 'x-forwarded-for');
		vi.stubEnv('ENGINE_SERVICE_SECRET', '');
		expect(() => init()).toThrow(/ENGINE_SERVICE_SECRET must be set/);

		vi.stubEnv('ADDRESS_HEADER', '');
		vi.stubEnv('ENGINE_SERVICE_SECRET', '');
		init();
		expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining('ENGINE_SERVICE_SECRET is not set'));

		warnSpy.mockClear();
		vi.stubEnv('ADDRESS_HEADER', 'x-forwarded-for');
		vi.stubEnv('ENGINE_SERVICE_SECRET', 'shared-proxy-secret');
		vi.stubEnv('XFF_DEPTH', '1');
		init();
		expect(warnSpy).not.toHaveBeenCalled();

		const runAdapterAddressCase = async (options: {
			addressHeader: string;
			xffDepth: number;
			headers?: Record<string, string>;
			socketIp: string;
		}) => {
			const reqHeaders = new Headers(options.headers);
			const request = new Request('http://afterword.test/login', { headers: reqHeaders });
			let resolvedIp: string | undefined;
			const addressHeaderLower = options.addressHeader.toLowerCase();
			await handle({
				event: {
					...(eventFor(request) as Record<string, unknown>),
					platform: { req: { socket: { remoteAddress: options.socketIp } } },
					getClientAddress: () => {
						if (addressHeaderLower) {
							return forwardedAddress({
								header: addressHeaderLower,
								value: reqHeaders.get(addressHeaderLower) ?? undefined,
								depth: options.xffDepth,
								envPrefix: ''
							});
						}
						return options.socketIp;
					}
				} as never,
				resolve: vi.fn(() => {
					resolvedIp = currentClientIp();
					return Promise.resolve(new Response('ok'));
				})
			} as never);
			return resolvedIp;
		};

		// Unset ADDRESS_HEADER ignores spoofed X-Forwarded-For and uses the socket peer IP.
		await expect(
			runAdapterAddressCase({
				addressHeader: '',
				xffDepth: 1,
				headers: { 'x-forwarded-for': '203.0.113.9' },
				socketIp: '172.18.0.5'
			})
		).resolves.toBe('172.18.0.5');

		// XFF_DEPTH=1 picks the rightmost X-Forwarded-For entry (ignoring client-prepended spoofed IPs).
		await expect(
			runAdapterAddressCase({
				addressHeader: 'x-forwarded-for',
				xffDepth: 1,
				headers: { 'x-forwarded-for': '192.0.2.99, 198.51.100.42' },
				socketIp: '172.18.0.5'
			})
		).resolves.toBe('198.51.100.42');

		// XFF_DEPTH=2 picks the second-from-right entry behind two trusted proxy hops.
		await expect(
			runAdapterAddressCase({
				addressHeader: 'x-forwarded-for',
				xffDepth: 2,
				headers: { 'x-forwarded-for': '192.0.2.99, 198.51.100.42, 10.0.0.2' },
				socketIp: '172.18.0.5'
			})
		).resolves.toBe('198.51.100.42');

		// Single-value proxy header (e.g. cf-connecting-ip) returns the header value directly.
		await expect(
			runAdapterAddressCase({
				addressHeader: 'cf-connecting-ip',
				xffDepth: 1,
				headers: { 'cf-connecting-ip': '198.51.100.88' },
				socketIp: '172.18.0.5'
			})
		).resolves.toBe('198.51.100.88');

		// Missing configured ADDRESS_HEADER or XFF_DEPTH hop underflow logs once and falls back to socket remoteAddress.
		resetClientAddressFallbackWarning();
		warnSpy.mockClear();
		await expect(
			runAdapterAddressCase({
				addressHeader: 'x-forwarded-for',
				xffDepth: 1,
				headers: {},
				socketIp: '127.0.0.1'
			})
		).resolves.toBe('127.0.0.1');
		expect(warnSpy).toHaveBeenCalledTimes(1);
		expect(warnSpy).toHaveBeenCalledWith(
			expect.stringContaining('Configured ADDRESS_HEADER could not resolve a client IP')
		);

		await expect(
			runAdapterAddressCase({
				addressHeader: 'x-forwarded-for',
				xffDepth: 3,
				headers: { 'x-forwarded-for': '198.51.100.42' },
				socketIp: '127.0.0.1'
			})
		).resolves.toBe('127.0.0.1');
		expect(warnSpy).toHaveBeenCalledTimes(1);

		// Blank single-value header with ADDRESS_HEADER set also warns once and falls back to socket remoteAddress.
		resetClientAddressFallbackWarning();
		warnSpy.mockClear();
		vi.stubEnv('ADDRESS_HEADER', 'cf-connecting-ip');
		await expect(
			runAdapterAddressCase({
				addressHeader: 'cf-connecting-ip',
				xffDepth: 1,
				headers: { 'cf-connecting-ip': '   ' },
				socketIp: '127.0.0.1'
			})
		).resolves.toBe('127.0.0.1');
		expect(warnSpy).toHaveBeenCalledTimes(1);
	});

	it('parses multipart uploads once without cloning the request and reuses formData in actions', async () => {
		mockSessionLookup();
		const form = new FormData();
		form.set('__profile_id', 'alice-profile');
		form.set(
			'file',
			new File(['Title,Author\nDune,Frank Herbert\n'], 'goodreads.csv', { type: 'text/csv' })
		);
		const request = new Request('http://afterword.test/?/importGoodreadsCsv', {
			method: 'POST',
			headers: {
				origin: 'http://afterword.test',
				accept: 'application/json',
				'x-sveltekit-action': 'true'
			},
			body: form
		});
		const cloneSpy = vi.spyOn(request, 'clone');
		const nativeFormData = request.formData.bind(request);
		const formDataSpy = vi.spyOn(request, 'formData').mockImplementation(() => nativeFormData());

		let actionFileText = '';
		const response = await handle({
			event: eventFor(request, 'valid-session'),
			resolve: vi.fn(async (resolvedEvent: { request: Request }) => {
				const parsed = await resolvedEvent.request.formData();
				const uploaded = parsed.get('file');
				actionFileText = uploaded instanceof File ? await uploaded.text() : '';
				return new Response('ok');
			})
		} as never);

		expect(response.status).toBe(200);
		expect(cloneSpy).not.toHaveBeenCalled();
		expect(formDataSpy).toHaveBeenCalledTimes(1);
		expect(actionFileText).toContain('Dune,Frank Herbert');

		const wrongProfileForm = new FormData();
		wrongProfileForm.set('__profile_id', 'other-profile');
		wrongProfileForm.set(
			'file',
			new File(['Title,Author\n'], 'goodreads.csv', { type: 'text/csv' })
		);
		const mismatch = await handle({
			event: eventFor(
				new Request('http://afterword.test/?/importGoodreadsCsv', {
					method: 'POST',
					headers: { origin: 'http://afterword.test', accept: 'application/json' },
					body: wrongProfileForm
				}),
				'valid-session'
			),
			resolve: vi.fn()
		} as never);
		expect(mismatch.status).toBe(409);
	});

	it('returns HTTP 413 instead of 409 when multipart parsing hits BODY_SIZE_LIMIT', async () => {
		mockSessionLookup();
		const oversizedStream = () =>
			new ReadableStream({
				start(controller) {
					controller.error(
						Object.assign(new Error('Content-length exceeds limit'), { status: 413 })
					);
				}
			});

		const jsonRequest = new Request('http://afterword.test/?/importGoodreadsCsv', {
			method: 'POST',
			// @ts-expect-error Node fetch requires half-duplex for streaming request bodies
			duplex: 'half',
			headers: {
				origin: 'http://afterword.test',
				accept: 'application/json',
				'x-sveltekit-action': 'true',
				'content-type': 'multipart/form-data; boundary=----bookward'
			},
			body: oversizedStream()
		});
		const jsonResponse = await handle({
			event: eventFor(jsonRequest, 'valid-session'),
			resolve: vi.fn()
		} as never);

		expect(jsonResponse.status).toBe(413);
		expect(jsonResponse.headers.get('x-content-type-options')).toBe('nosniff');
		const payload = (await jsonResponse.json()) as { detail: string; message: string };
		expect(payload.detail).toContain('10 MB');
		expect(payload.message).toBe(payload.detail);

		const htmlRequest = new Request('http://afterword.test/?/importGoodreadsCsv', {
			method: 'POST',
			// @ts-expect-error Node fetch requires half-duplex for streaming request bodies
			duplex: 'half',
			headers: {
				origin: 'http://afterword.test',
				accept: 'text/html,application/xhtml+xml',
				'content-type': 'multipart/form-data; boundary=----bookward'
			},
			body: oversizedStream()
		});
		await expect(
			handle({
				event: eventFor(htmlRequest, 'valid-session'),
				resolve: vi.fn()
			} as never)
		).rejects.toMatchObject({
			status: 413,
			body: { message: expect.stringContaining('10 MB') }
		});
	});

	it('enforces same-origin, profile_id binding, and 503 outage fail-closed on /auth/oidc/start?intent=enroll', async () => {
		mockSessionLookup('alice-profile');

		const crossSite = new Request(
			'http://afterword.test/auth/oidc/start?intent=enroll&profile_id=alice-profile',
			{ headers: { 'sec-fetch-site': 'cross-site' } }
		);
		const crossSiteResponse = await handle({
			event: eventFor(crossSite, 'valid-session'),
			resolve: vi.fn()
		} as never);
		expect(crossSiteResponse.status).toBe(403);

		const wrongProfile = new Request(
			'http://afterword.test/auth/oidc/start?intent=enroll&profile_id=other-profile',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		const wrongProfileResponse = await handle({
			event: eventFor(wrongProfile, 'valid-session'),
			resolve: vi.fn()
		} as never);
		expect(wrongProfileResponse.status).toBe(409);

		const validEnroll = new Request(
			'http://afterword.test/auth/oidc/start?intent=enroll&profile_id=alice-profile',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		const validResponse = await handle({
			event: eventFor(validEnroll, 'valid-session'),
			resolve: vi.fn(() => Promise.resolve(new Response('ok', { status: 302 })))
		} as never);
		expect(validResponse.status).toBe(302);

		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')));
		const outageEnroll = new Request(
			'http://afterword.test/auth/oidc/start?intent=enroll&profile_id=alice-profile',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		const outageResponse = await handle({
			event: eventFor(outageEnroll, 'valid-session'),
			resolve: vi.fn()
		} as never);
		expect(outageResponse.status).toBe(503);
	});

	it('redirects 403 and 409 OIDC link requests and unauthenticated link starts back to the originating /account context while retaining bookward_session', async () => {
		mockSessionLookup('alice-profile');

		const crossSiteLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile',
			{ headers: { 'sec-fetch-site': 'cross-site' } }
		);
		const crossSiteEvent = eventFor(crossSiteLink, 'valid-session') as {
			cookies: { delete: ReturnType<typeof vi.fn> };
		};
		await expect(
			handle({ event: crossSiteEvent as never, resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=1'
		});
		expect(crossSiteEvent.cookies.delete).not.toHaveBeenCalled();

		const forcedCrossSiteLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile&force_password_change=1',
			{ headers: { 'sec-fetch-site': 'cross-site' } }
		);
		await expect(
			handle({ event: eventFor(forcedCrossSiteLink, 'valid-session'), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=1&force_password_change=1'
		});

		const staleProfileLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=other-profile',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		const staleEvent = eventFor(staleProfileLink, 'valid-session') as {
			cookies: { delete: ReturnType<typeof vi.fn> };
		};
		await expect(
			handle({ event: staleEvent as never, resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?stale_profile=1'
		});
		expect(staleEvent.cookies.delete).not.toHaveBeenCalled();

		const missingProfileLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		await expect(
			handle({ event: eventFor(missingProfileLink, 'valid-session'), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?stale_profile=1'
		});

		const unauthLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile&force_password_change=1'
		);
		await expect(
			handle({ event: eventFor(unauthLink), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/login?next=%2Faccount%3Fforce_password_change%3D1'
		});

		const loginWithNext = new Request(
			'http://afterword.test/login?next=%2Faccount%3Fforce_password_change%3D1'
		);
		await expect(
			handle({ event: eventFor(loginWithNext, 'valid-session'), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1'
		});

		const loginSelfNext = new Request('http://afterword.test/login?next=%2Flogin');
		await expect(
			handle({ event: eventFor(loginSelfNext, 'valid-session'), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/'
		});
	});

	it('allows POST /auth/logout to clear bookward_session and redirect 303 during an engine outage', async () => {
		vi.stubEnv('ORIGIN', 'http://afterword.test');
		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed: ECONNREFUSED')));

		const headerCases: Array<Record<string, string>> = [
			{
				origin: 'http://afterword.test',
				accept: 'application/json',
				'x-sveltekit-action': 'true',
				'content-type': 'application/x-www-form-urlencoded'
			},
			{
				origin: 'http://afterword.test',
				accept: 'text/html,application/xhtml+xml',
				'content-type': 'application/x-www-form-urlencoded'
			}
		];
		for (const headers of headerCases) {
			const event = eventFor(
				new Request('http://afterword.test/auth/logout', {
					method: 'POST',
					headers,
					body: new URLSearchParams({ __profile_id: 'alice-profile' })
				}),
				'valid-session'
			) as { cookies: { delete: ReturnType<typeof vi.fn> } };
			const resolve = vi.fn();

			await expect(handle({ event: event as never, resolve } as never)).rejects.toMatchObject({
				status: 303,
				location: '/login?manual=1'
			});
			expect(event.cookies.delete).toHaveBeenCalledWith('bookward_session', {
				httpOnly: true,
				secure: false,
				sameSite: 'lax',
				path: '/'
			});
			expect(resolve).not.toHaveBeenCalled();
		}

		vi.stubEnv('ORIGIN', '');
		const httpsEvent = eventFor(
			new Request('https://books.example.com/auth/logout', {
				method: 'POST',
				headers: {
					origin: 'https://books.example.com',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile' })
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		await expect(handle({ event: httpsEvent as never, resolve: vi.fn() } as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?manual=1'
		});
		expect(httpsEvent.cookies.delete).toHaveBeenCalledWith('bookward_session', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/'
		});
	});

	it('returns JSON 401 for unauthenticated or expired enhanced SvelteKit actions outside /auth/* while redirecting native posts and /auth/logout', async () => {
		vi.stubEnv('ORIGIN', 'http://afterword.test');

		const noSessionAction = new Request('http://afterword.test/?/decide', {
			method: 'POST',
			headers: {
				origin: 'http://afterword.test',
				accept: 'application/json',
				'x-sveltekit-action': 'true',
				'content-type': 'application/x-www-form-urlencoded'
			},
			body: new URLSearchParams({ id: '7', status: 'saved' })
		});
		const noSessionResponse = await handle({
			event: eventFor(noSessionAction),
			resolve: vi.fn()
		} as never);
		expect(noSessionResponse.status).toBe(401);
		await expect(noSessionResponse.json()).resolves.toEqual({
			detail: 'Authentication required. Sign in again to continue.',
			message: 'Authentication required. Sign in again to continue.'
		});

		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify({ detail: 'Session expired' }), {
					status: 401,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		const expiredEvent = eventFor(
			new Request('http://afterword.test/?/decide', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
			}),
			'expired-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const expiredResponse = await handle({
			event: expiredEvent as never,
			resolve: vi.fn()
		} as never);
		expect(expiredResponse.status).toBe(401);
		expect(expiredEvent.cookies.delete).toHaveBeenCalledWith('bookward_session', {
			httpOnly: true,
			secure: false,
			sameSite: 'lax',
			path: '/'
		});
		await expect(expiredResponse.json()).resolves.toEqual({
			detail: 'Authentication required. Sign in again to continue.',
			message: 'Authentication required. Sign in again to continue.'
		});

		const nativePost = new Request('http://afterword.test/?/decide', {
			method: 'POST',
			headers: {
				origin: 'http://afterword.test',
				accept: 'text/html,application/xhtml+xml',
				'content-type': 'application/x-www-form-urlencoded'
			},
			body: new URLSearchParams({ id: '7', status: 'saved' })
		});
		await expect(
			handle({ event: eventFor(nativePost), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: `/login?next=${encodeURIComponent('/?/decide')}`
		});

		const logoutWithoutSession = new Request('http://afterword.test/auth/logout', {
			method: 'POST',
			headers: {
				origin: 'http://afterword.test',
				accept: 'application/json',
				'x-sveltekit-action': 'true',
				'content-type': 'application/x-www-form-urlencoded'
			},
			body: new URLSearchParams()
		});
		await expect(
			handle({ event: eventFor(logoutWithoutSession), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/login?manual=1'
		});
	});

	it('preserves bookward_session across SSR routes, mutations, API calls, and OIDC start during service_auth_mismatch while allowing explicit logout', async () => {
		const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
		vi.stubEnv('ORIGIN', 'http://afterword.test');
		vi.stubGlobal(
			'fetch',
			vi.fn().mockImplementation(
				() =>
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

		for (const pathname of ['/', '/account', '/admin', '/login']) {
			const event = eventFor(new Request(`http://afterword.test${pathname}`), 'valid-session') as {
				locals: App.Locals;
				cookies: { delete: ReturnType<typeof vi.fn> };
			};
			const resolve = vi
				.fn()
				.mockResolvedValue(new Response('<main id="main-content"></main>', { status: 503 }));
			const response = await handle({ event: event as never, resolve } as never);

			expect(response.status).toBe(503);
			expect(response.headers.get('cache-control')).toBe('private, no-store');
			expect(event.locals.engineUnavailable).toBe(true);
			expect(event.locals.engineUnavailableReason).toBe(SERVICE_AUTH_MISMATCH_CODE);
			expect(event.cookies.delete).not.toHaveBeenCalled();
		}

		// Preflight-checked mutations return typed 503 JSON before resolve without clearing bookward_session.
		const accountMutationEvent = eventFor(
			new Request('http://afterword.test/account?/changePassword', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'text/html,application/xhtml+xml',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile' })
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn>; set: ReturnType<typeof vi.fn> } };
		const accountMutationResolve = vi.fn();
		const accountMutationResponse = await handle({
			event: accountMutationEvent as never,
			resolve: accountMutationResolve
		} as never);
		expect(accountMutationResponse.status).toBe(503);
		await expect(accountMutationResponse.json()).resolves.toEqual({
			detail: SERVICE_AUTH_MISMATCH_MESSAGE,
			message: SERVICE_AUTH_MISMATCH_MESSAGE,
			code: SERVICE_AUTH_MISMATCH_CODE
		});
		expect(accountMutationResolve).not.toHaveBeenCalled();
		expect(accountMutationEvent.cookies.delete).not.toHaveBeenCalled();
		expect(accountMutationEvent.cookies.set).not.toHaveBeenCalled();

		// Preflight-bypassed / actions and private /api/* requests return typed 503 JSON without clearing or renewing bookward_session (both on downstream engine calls and early-exit fallback).
		const bypassedMismatchCases: Array<{
			request: Request;
			resolve: () => Promise<Response>;
		}> = [
			{
				request: new Request('http://afterword.test/?/decide', {
					method: 'POST',
					headers: {
						origin: 'http://afterword.test',
						accept: 'application/json',
						'x-sveltekit-action': 'true',
						'content-type': 'application/x-www-form-urlencoded'
					},
					body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
				}),
				resolve: async () => {
					await engine('/api/candidates/7/decision', { method: 'POST', body: '{}' }).catch(
						() => null
					);
					return new Response('{}', { status: 503 });
				}
			},
			{
				request: new Request('http://afterword.test/api/recommendations'),
				resolve: async () => getRecommendations({ url: new URL('http://afterword.test/api/recommendations') } as never)
			},
			{
				request: new Request('http://afterword.test/api/recommendations?limit=999'),
				resolve: async () =>
					getRecommendations({
						url: new URL('http://afterword.test/api/recommendations?limit=999')
					} as never)
			}
		];
		for (const { request, resolve: routeResolve } of bypassedMismatchCases) {
			const event = eventFor(request, 'valid-session') as {
				cookies: { delete: ReturnType<typeof vi.fn>; set: ReturnType<typeof vi.fn> };
			};
			const resolve = vi.fn(routeResolve);
			const response = await handle({ event: event as never, resolve } as never);

			expect(response.status).toBe(503);
			await expect(response.json()).resolves.toEqual({
				detail: SERVICE_AUTH_MISMATCH_MESSAGE,
				message: SERVICE_AUTH_MISMATCH_MESSAGE,
				code: SERVICE_AUTH_MISMATCH_CODE
			});
			expect(resolve).toHaveBeenCalledTimes(1);
			expect(event.cookies.delete).not.toHaveBeenCalled();
			expect(event.cookies.set).not.toHaveBeenCalled();
		}

		// Session-bound OIDC start fails closed with 503 and preserves bookward_session.
		const oidcEvent = eventFor(
			new Request(
				'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile',
				{ headers: { 'sec-fetch-site': 'same-origin' } }
			),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const oidcResponse = await handle({ event: oidcEvent as never, resolve: vi.fn() } as never);
		expect(oidcResponse.status).toBe(503);
		await expect(oidcResponse.text()).resolves.toBe(SERVICE_AUTH_MISMATCH_MESSAGE);
		expect(oidcEvent.cookies.delete).not.toHaveBeenCalled();

		expect(warnSpy).toHaveBeenCalledTimes(1);

		// Explicit POST /auth/logout still deletes bookward_session and redirects with HTTP 303.
		const logoutEvent = eventFor(
			new Request('http://afterword.test/auth/logout', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'text/html',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams()
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };

		await expect(
			handle({ event: logoutEvent as never, resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/login?manual=1'
		});
		expect(logoutEvent.cookies.delete).toHaveBeenCalledWith('bookward_session', {
			httpOnly: true,
			secure: false,
			sameSite: 'lax',
			path: '/'
		});
	});

	it('deletes bookward_session and retains existing redirect and 401 JSON behavior when a session is expired', async () => {
		vi.stubEnv('ORIGIN', 'http://afterword.test');
		vi.stubGlobal(
			'fetch',
			vi.fn().mockImplementation(
				() =>
					new Response(JSON.stringify({ detail: 'Authentication required' }), {
						status: 401,
						headers: { 'content-type': 'application/json' }
					})
			)
		);
		const expectedDeleteOptions = {
			httpOnly: true,
			secure: false,
			sameSite: 'lax',
			path: '/'
		};

		// SSR page loads delete the expired cookie and redirect 303 to /login?next=...
		for (const target of ['/', '/?view=settings', '/account?reauth=1', '/admin']) {
			const event = eventFor(new Request(`http://afterword.test${target}`), 'expired-session') as {
				cookies: { delete: ReturnType<typeof vi.fn> };
			};
			const resolve = vi.fn();

			await expect(
				handle({ event: event as never, resolve } as never)
			).rejects.toMatchObject({
				status: 303,
				location: `/login?next=${encodeURIComponent(target)}`
			});
			expect(event.cookies.delete).toHaveBeenCalledWith('bookward_session', expectedDeleteOptions);
			expect(resolve).not.toHaveBeenCalled();
		}

		// Native unhydrated form posts with an expired session delete the cookie and redirect 303 to /login?next=...
		const expiredNativePostEvent = eventFor(
			new Request('http://afterword.test/?/decide', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'text/html,application/xhtml+xml',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
			}),
			'expired-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		await expect(
			handle({ event: expiredNativePostEvent as never, resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: `/login?next=${encodeURIComponent('/?/decide')}`
		});
		expect(expiredNativePostEvent.cookies.delete).toHaveBeenCalledWith(
			'bookward_session',
			expectedDeleteOptions
		);

		// /login and /auth/oidc/callback delete the expired cookie and resolve without redirecting in a loop.
		for (const passthroughPath of ['/login', '/auth/oidc/callback']) {
			const event = eventFor(
				new Request(`http://afterword.test${passthroughPath}`),
				'expired-session'
			) as {
				locals: App.Locals;
				cookies: { delete: ReturnType<typeof vi.fn> };
			};
			const resolve = vi.fn().mockResolvedValue(new Response('ok', { status: 200 }));
			const response = await handle({ event: event as never, resolve } as never);

			expect(response.status).toBe(200);
			expect(event.locals.engineUnavailable).toBeUndefined();
			expect(event.cookies.delete).toHaveBeenCalledWith('bookward_session', expectedDeleteOptions);
			expect(resolve).toHaveBeenCalledTimes(1);
		}

		// Explicit /auth/logout with an expired cookie clears it and redirects 303 to /login?manual=1.
		const expiredLogoutEvent = eventFor(
			new Request('http://afterword.test/auth/logout', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams()
			}),
			'expired-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		await expect(
			handle({ event: expiredLogoutEvent as never, resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/login?manual=1'
		});
		expect(expiredLogoutEvent.cookies.delete).toHaveBeenCalledWith(
			'bookward_session',
			expectedDeleteOptions
		);

		// Private /api/* requests with an expired cookie delete it and return 401 JSON.
		const expiredApiEvent = eventFor(
			new Request('http://afterword.test/api/recommendations'),
			'expired-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const expiredApiResponse = await handle({
			event: expiredApiEvent as never,
			resolve: vi.fn()
		} as never);
		expect(expiredApiResponse.status).toBe(401);
		expect(expiredApiEvent.cookies.delete).toHaveBeenCalledWith(
			'bookward_session',
			expectedDeleteOptions
		);
		await expect(expiredApiResponse.json()).resolves.toEqual({
			detail: 'Authentication required. Sign in again to continue.',
			message: 'Authentication required. Sign in again to continue.'
		});
	});

	it('preserves safe next destinations when redirecting must_change_password sessions while keeping /account and /auth/logout reachable', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn().mockImplementation(
				() =>
					new Response(
						JSON.stringify({
							id: 'temp-admin',
							profile_id: 'temp-admin-profile',
							username: 'temp-admin',
							display_name: 'Temp Admin',
							role: 'admin',
							must_change_password: true
						}),
						{ status: 200, headers: { 'content-type': 'application/json' } }
					)
			)
		);

		await expect(
			handle({
				event: eventFor(new Request('http://afterword.test/'), 'temp-session'),
				resolve: vi.fn()
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1'
		});

		await expect(
			handle({
				event: eventFor(new Request('http://afterword.test/admin'), 'temp-session'),
				resolve: vi.fn()
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1&next=%2Fadmin'
		});

		await expect(
			handle({
				event: eventFor(new Request('http://afterword.test/?view=settings'), 'temp-session'),
				resolve: vi.fn()
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1&next=%2F%3Fview%3Dsettings'
		});

		await expect(
			handle({
				event: eventFor(
					new Request('http://afterword.test/login?next=%2Fadmin'),
					'temp-session'
				),
				resolve: vi.fn()
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1&next=%2Fadmin'
		});

		const accountResolve = vi.fn().mockResolvedValue(new Response('account-page', { status: 200 }));
		const accountRes = await handle({
			event: eventFor(
				new Request('http://afterword.test/account?force_password_change=1&next=%2Fadmin'),
				'temp-session'
			),
			resolve: accountResolve
		} as never);
		expect(accountRes.status).toBe(200);
		expect(accountResolve).toHaveBeenCalledTimes(1);

		const logoutResolve = vi.fn().mockResolvedValue(new Response(null, { status: 303 }));
		const logoutRes = await handle({
			event: eventFor(
				new Request('http://afterword.test/auth/logout', {
					method: 'POST',
					headers: {
						origin: 'http://afterword.test',
						'content-type': 'application/x-www-form-urlencoded'
					},
					body: new URLSearchParams({ __profile_id: 'temp-admin-profile' })
				}),
				'temp-session'
			),
			resolve: logoutResolve
		} as never);
		expect(logoutRes.status).toBe(303);
		expect(logoutResolve).toHaveBeenCalledTimes(1);

		// /login with OIDC recovery query params in next preserves them when redirecting a forced-password session.
		await expect(
			handle({
				event: eventFor(
					new Request(
						'http://afterword.test/login?next=%2Faccount%3Flink_error%3Dexpired'
					),
					'temp-session'
				),
				resolve: vi.fn()
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=expired&force_password_change=1'
		});

		await expect(
			handle({
				event: eventFor(
					new Request(
						'http://afterword.test/login?next=%2Faccount%3Fenroll_error%3Dexpired%26next%3D%252Fadmin'
					),
					'temp-session'
				),
				resolve: vi.fn()
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?enroll_error=expired&next=%2Fadmin&force_password_change=1'
		});

		// Expired session on session-bound /auth/oidc/start (link and enroll) deletes bookward_session and redirects to /login?next=... with originating context.
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify({ detail: 'Authentication required' }), {
					status: 401,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		for (const [startUrl, expectedLoginLocation] of [
			[
				'http://afterword.test/auth/oidc/start?intent=link&profile_id=temp-admin-profile&force_password_change=1',
				'/login?next=%2Faccount%3Fforce_password_change%3D1'
			],
			[
				'http://afterword.test/auth/oidc/start?intent=enroll&profile_id=temp-admin-profile&force_password_change=1',
				'/login?next=%2Faccount%3Fforce_password_change%3D1'
			],
			[
				'http://afterword.test/auth/oidc/start?intent=enroll&profile_id=temp-admin-profile&next=%2Fadmin',
				'/login?next=%2Fadmin'
			]
		]) {
			const expiredStartEvent = eventFor(
				new Request(startUrl, { headers: { 'sec-fetch-site': 'same-origin' } }),
				'expired-session'
			) as { cookies: { delete: ReturnType<typeof vi.fn> } };
			await expect(
				handle({ event: expiredStartEvent as never, resolve: vi.fn() } as never)
			).rejects.toMatchObject({
				status: 303,
				location: expectedLoginLocation
			});
			expect(expiredStartEvent.cookies.delete).toHaveBeenCalledWith('bookward_session', {
				httpOnly: true,
				secure: false,
				sameSite: 'lax',
				path: '/'
			});
		}
	});

	it('skips GET /auth/me preflight on /api/* and / form actions so single-endpoint routes execute 1 engine HTTP call', async () => {
		const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
			const url = String(input);
			if (url.endsWith('/api/sources/opml')) {
				return new Response('<opml version="2.0"></opml>', {
					status: 200,
					headers: { 'content-type': 'application/xml' }
				});
			}
			return new Response(JSON.stringify({ ok: true, init_method: init?.method ?? 'GET' }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		});
		vi.stubGlobal('fetch', fetchMock);

		// 1. POST /?/decide -> 1 engine HTTP call with x-bookward-session and x-bookward-profile
		const decideEvent = eventFor(
			new Request('http://afterword.test/?/decide', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
			}),
			'valid-session'
		) as { cookies: { set: ReturnType<typeof vi.fn>; delete: ReturnType<typeof vi.fn> } };
		const decideRes = await handle({
			event: decideEvent as never,
			resolve: async () => {
				await engine('/api/candidates/7/decision', { method: 'POST', body: '{"status":"saved"}' });
				return new Response(JSON.stringify({ type: 'success' }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				});
			}
		} as never);
		expect(decideRes.status).toBe(200);
		expect(decideRes.headers.get('cache-control')).toBe('private, no-store');
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(String(fetchMock.mock.calls[0][0])).toContain('/api/candidates/7/decision');
		const decideHeaders = new Headers(fetchMock.mock.calls[0][1]?.headers);
		expect(decideHeaders.get('x-bookward-session')).toBe('valid-session');
		expect(decideHeaders.get('x-bookward-profile')).toBe('alice-profile');
		expect(decideEvent.cookies.set).toHaveBeenCalledTimes(1);

		// 2. GET /api/candidates/quality -> 1 engine HTTP call
		fetchMock.mockClear();
		const qualityRes = await handle({
			event: eventFor(
				new Request('http://afterword.test/api/candidates/quality', {
					headers: { 'x-bookward-profile': 'alice-profile' }
				}),
				'valid-session'
			),
			resolve: async () => {
				await engine('/api/candidates/quality');
				return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
			}
		} as never);
		expect(qualityRes.status).toBe(200);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(String(fetchMock.mock.calls[0][0])).toContain('/api/candidates/quality');
		expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('x-bookward-profile')).toBe(
			'alice-profile'
		);

		// 3. GET /api/reading-history/scores -> 1 engine HTTP call
		fetchMock.mockClear();
		const scoresRes = await handle({
			event: eventFor(new Request('http://afterword.test/api/reading-history/scores'), 'valid-session'),
			resolve: async () => {
				await engine('/api/reading-history/scores?offset=0&limit=50');
				return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
			}
		} as never);
		expect(scoresRes.status).toBe(200);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(String(fetchMock.mock.calls[0][0])).toContain('/api/reading-history/scores');
		expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('x-bookward-profile')).toBeNull();

		// 4. POST /api/telemetry -> 1 engine HTTP call with expected_profile_id propagated as x-bookward-profile
		fetchMock.mockClear();
		const telemetryRes = await handle({
			event: eventFor(
				new Request('http://afterword.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'http://afterword.test', 'content-type': 'application/json' },
					body: JSON.stringify({
						expected_profile_id: 'alice-profile',
						events: [{ name: 'view', candidate_id: 1 }]
					})
				}),
				'valid-session'
			),
			resolve: async () => {
				await engine('/api/telemetry', { method: 'POST', body: '{"events":[{"name":"view"}]}' });
				return new Response(null, { status: 204 });
			}
		} as never);
		expect(telemetryRes.status).toBe(204);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(String(fetchMock.mock.calls[0][0])).toContain('/api/telemetry');
		expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('x-bookward-profile')).toBe(
			'alice-profile'
		);

		// 5. GET /api/sources/opml via engineFetch -> 1 engine HTTP call
		fetchMock.mockClear();
		const opmlRes = await handle({
			event: eventFor(
				new Request('http://afterword.test/api/sources/opml', {
					headers: { 'x-bookward-profile': 'alice-profile' }
				}),
				'valid-session'
			),
			resolve: async () => {
				const upstream = await engineFetch('/api/sources/opml', undefined, 'application/xml');
				return new Response(await upstream.text(), { status: 200 });
			}
		} as never);
		expect(opmlRes.status).toBe(200);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(String(fetchMock.mock.calls[0][0])).toContain('/api/sources/opml');
		expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('x-bookward-profile')).toBe(
			'alice-profile'
		);
	});

	it('preserves downstream 401, 409 profile_mismatch, route-level 409, and 403 must_change_password outcomes on preflight-skipped routes', async () => {
		// 1. Downstream 401 on POST /api/telemetry (even when route catches EngineError) deletes cookie & returns 401 JSON.
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify({ detail: 'Authentication required' }), {
					status: 401,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		const revokedTelemetryEvent = eventFor(
			new Request('http://afterword.test/api/telemetry', {
				method: 'POST',
				headers: { origin: 'http://afterword.test', 'content-type': 'application/json' },
				body: JSON.stringify({ expected_profile_id: 'alice-profile', events: [{ name: 'x' }] })
			}),
			'revoked-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn>; set: ReturnType<typeof vi.fn> } };
		const revokedTelemetryRes = await handle({
			event: revokedTelemetryEvent as never,
			resolve: async () => {
				await engine('/api/telemetry', { method: 'POST', body: '{}' }).catch(() => null);
				return new Response(null, { status: 204 });
			}
		} as never);
		expect(revokedTelemetryRes.status).toBe(401);
		expect(revokedTelemetryEvent.cookies.delete).toHaveBeenCalledTimes(1);
		expect(revokedTelemetryEvent.cookies.set).not.toHaveBeenCalled();

		// 2. Downstream 409 profile_mismatch on native HTML / form POST returns unhydrated <main> without deleting cookie.
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({
						detail: 'This page belongs to a different profile. Reload before continuing.',
						code: 'profile_mismatch'
					}),
					{ status: 409, headers: { 'content-type': 'application/json' } }
				)
			)
		);
		const mismatchHtmlEvent = eventFor(
			new Request('http://afterword.test/?/decide', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'text/html,application/xhtml+xml',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'stale-profile', id: '7', status: 'saved' })
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn>; set: ReturnType<typeof vi.fn> } };
		const mismatchHtmlRes = await handle({
			event: mismatchHtmlEvent as never,
			resolve: async () => {
				await engine('/api/candidates/7/decision', { method: 'POST', body: '{}' }).catch(() => null);
				return new Response('ignored', { status: 200 });
			}
		} as never);
		expect(mismatchHtmlRes.status).toBe(409);
		expect(mismatchHtmlRes.headers.get('content-type')).toContain('text/html');
		await expect(mismatchHtmlRes.text()).resolves.toContain('<main id="main-content"');
		expect(mismatchHtmlEvent.cookies.delete).not.toHaveBeenCalled();
		expect(mismatchHtmlEvent.cookies.set).not.toHaveBeenCalled();

		// 3. Route-level 409 without code='profile_mismatch' passes through and refreshes cookie.
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({ detail: 'Profile database was restored during this request; retry the action.' }),
					{ status: 409, headers: { 'content-type': 'application/json' } }
				)
			)
		);
		const restoreConflictEvent = eventFor(
			new Request('http://afterword.test/api/sync', {
				method: 'POST',
				headers: { origin: 'http://afterword.test', 'content-type': 'application/json' },
				body: JSON.stringify({ expected_profile_id: 'alice-profile' })
			}),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn>; set: ReturnType<typeof vi.fn> } };
		const restoreConflictRes = await handle({
			event: restoreConflictEvent as never,
			resolve: async () => {
				try {
					await engine('/api/sync', { method: 'POST', body: '{}' });
					return new Response('{}', { status: 200 });
				} catch (error) {
					return new Response(
						JSON.stringify({ detail: (error as Error).message, message: (error as Error).message }),
						{ status: 409, headers: { 'content-type': 'application/json' } }
					);
				}
			}
		} as never);
		expect(restoreConflictRes.status).toBe(409);
		await expect(restoreConflictRes.json()).resolves.toMatchObject({
			detail: expect.stringContaining('restored during this request')
		});
		expect(restoreConflictEvent.cookies.delete).not.toHaveBeenCalled();
		expect(restoreConflictEvent.cookies.set).toHaveBeenCalledTimes(1);

		// 4. Downstream 403 must_change_password redirects 303 to /account?force_password_change=1.
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({
						detail: 'Choose a new password before continuing.',
						code: 'must_change_password'
					}),
					{ status: 403, headers: { 'content-type': 'application/json' } }
				)
			)
		);
		const forcedPwEvent = eventFor(
			new Request('http://afterword.test/api/candidates/quality'),
			'temp-pw-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		await expect(
			handle({
				event: forcedPwEvent as never,
				resolve: async () => {
					await engine('/api/candidates/quality').catch(() => null);
					return new Response('{}', { status: 200 });
				}
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1'
		});
		expect(forcedPwEvent.cookies.delete).not.toHaveBeenCalled();
	});

	it('preserves 401 > 503 > 413 > 409 precedence when preflight-skipped routes exit before calling the engine', async () => {
		// Oversized upload (> 10 MB) with expired session returns 401 instead of 413.
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify({ detail: 'Authentication required' }), {
					status: 401,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		const oversizedExpiredEvent = eventFor(
			new Request('http://afterword.test/?/importGoodreadsCsv', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-length': String(11 * 1024 * 1024),
					'content-type': 'multipart/form-data; boundary=x'
				},
				body: 'x'
			}),
			'expired-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const oversizedExpiredRes = await handle({
			event: oversizedExpiredEvent as never,
			resolve: vi.fn()
		} as never);
		expect(oversizedExpiredRes.status).toBe(401);
		expect(oversizedExpiredEvent.cookies.delete).toHaveBeenCalledTimes(1);

		// Missing __profile_id on POST /?/decide with expired session returns 401 instead of 409.
		const missingProfileExpiredEvent = eventFor(
			new Request('http://afterword.test/?/decide', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ id: '7', status: 'saved' })
			}),
			'expired-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const missingProfileExpiredRes = await handle({
			event: missingProfileExpiredEvent as never,
			resolve: vi.fn()
		} as never);
		expect(missingProfileExpiredRes.status).toBe(401);
		expect(missingProfileExpiredEvent.cookies.delete).toHaveBeenCalledTimes(1);
	});

	it('refreshes and clears bookward_session cleanly when SvelteKit seals event.cookies.set after resolve(event)', async () => {
		function createSealedCookiesEvent(request: Request, session: string) {
			const recorded: Array<{ name: string; value: string; opts: Record<string, unknown> }> = [];
			const cookies = {
				get: (name: string) => (name === 'bookward_session' ? session : undefined),
				set(name: string, value: string, opts: Record<string, unknown>) {
					recorded.push({ name, value, opts });
				},
				delete(name: string, opts: Record<string, unknown>) {
					cookies.set(name, '', { ...opts, maxAge: 0 });
				},
				serialize(name: string, value: string, opts: Record<string, unknown>) {
					return serializeCookie(name, value, opts as never);
				}
			};
			const seal = () => {
				cookies.set = () => {
					throw new Error('Cannot use `cookies.set(...)` after the response has been generated');
				};
			};
			return {
				event: { url: new URL(request.url), request, locals: {}, cookies },
				recorded,
				seal
			};
		}

		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify({ items: [] }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		const okRun = createSealedCookiesEvent(
			new Request('http://afterword.test/api/recommendations?status=recommended'),
			'live-session'
		);
		const okRes = await handle({
			event: okRun.event as never,
			resolve: async () => {
				try {
					await engine('/api/recommendations?status=recommended');
					return new Response(JSON.stringify({ items: [] }), {
						status: 200,
						headers: { 'content-type': 'application/json' }
					});
				} finally {
					okRun.seal();
				}
			}
		} as never);
		expect(okRes.status).toBe(200);
		expect(okRes.headers.get('set-cookie')).toContain('bookward_session=live-session');
		expect(okRun.recorded).toHaveLength(1);

		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(JSON.stringify({ detail: 'Authentication required' }), {
					status: 401,
					headers: { 'content-type': 'application/json' }
				})
			)
		);
		const unauthJsonRun = createSealedCookiesEvent(
			new Request('http://afterword.test/api/recommendations?status=recommended'),
			'revoked-session'
		);
		const unauthJsonRes = await handle({
			event: unauthJsonRun.event as never,
			resolve: async () => {
				try {
					await engine('/api/recommendations?status=recommended').catch(() => null);
					return new Response('{}', { status: 401 });
				} finally {
					unauthJsonRun.seal();
				}
			}
		} as never);
		expect(unauthJsonRes.status).toBe(401);
		expect(unauthJsonRes.headers.get('set-cookie')).toContain('Max-Age=0');
		expect(unauthJsonRun.recorded).toEqual([
			expect.objectContaining({ name: 'bookward_session', value: '', opts: expect.objectContaining({ maxAge: 0 }) })
		]);

		const unauthRedirectRun = createSealedCookiesEvent(
			new Request('http://afterword.test/?/decide', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'text/html',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
			}),
			'revoked-session'
		);
		await expect(
			handle({
				event: unauthRedirectRun.event as never,
				resolve: async () => {
					try {
						await engine('/api/candidates/7/decision', { method: 'POST', body: '{}' }).catch(() => null);
						return new Response('ignored', { status: 200 });
					} finally {
						unauthRedirectRun.seal();
					}
				}
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/login?next=%2F%3F%2Fdecide' });
		expect(unauthRedirectRun.recorded).toEqual([
			expect.objectContaining({ name: 'bookward_session', value: '', opts: expect.objectContaining({ maxAge: 0 }) })
		]);
	});

	describe('SSR and direct API parity across auth, profile, restore, validation, and cookie renewal', () => {
		type SimulatedSession = {
			accountId: string;
			profileId: string;
			username: string;
			displayName: string;
			role: 'admin' | 'user';
			mustChangePassword: boolean;
		};

		function createSimulatedEngine() {
			const sessions = new Map<string, SimulatedSession>();
			const deletedProfiles = new Set<string>();
			const restoreFencedProfiles = new Set<string>();
			let outageMode: 'none' | 'network' | 'bad_gateway' = 'none';
			const engineCalls: Array<{ method: string; path: string; expectedProfile: string | null }> = [];

			const jsonRes = (body: unknown, status = 200, privateCache = true) =>
				new Response(JSON.stringify(body), {
					status,
					headers: {
						'content-type': 'application/json',
						...(privateCache ? { 'cache-control': 'private, no-store' } : {})
					}
				});

			const fetchMock = vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
				const rawUrl =
					typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
				const parsed = new URL(rawUrl);
				const pathWithSearch = `${parsed.pathname}${parsed.search}`;
				const method = (init?.method || 'GET').toUpperCase();
				const headers = new Headers(init?.headers);
				const sessionToken = headers.get('x-bookward-session') || '';
				const expectedProfile = headers.get('x-bookward-profile');
				engineCalls.push({ method, path: pathWithSearch, expectedProfile });

				if (outageMode === 'network') {
					throw new TypeError('fetch failed: ECONNREFUSED');
				}
				if (outageMode === 'bad_gateway') {
					return new Response(JSON.stringify({ detail: 'Upstream gateway unavailable' }), {
						status: 503,
						headers: { 'content-type': 'application/json' }
					});
				}

				const session = sessions.get(sessionToken);
				if (!session) {
					return jsonRes({ detail: 'Authentication required' }, 401, false);
				}
				if (
					expectedProfile !== null &&
					(!expectedProfile || expectedProfile !== session.profileId)
				) {
					return jsonRes(
						{
							detail: 'This page belongs to a different profile. Reload before continuing.',
							code: 'profile_mismatch'
						},
						409
					);
				}
				if (session.mustChangePassword && !parsed.pathname.startsWith('/auth/')) {
					return jsonRes(
						{
							detail: 'Update your temporary sign-in credential before continuing.',
							code: 'must_change_password'
						},
						403
					);
				}
				if (!parsed.pathname.startsWith('/auth/') && deletedProfiles.has(session.profileId)) {
					return jsonRes({ detail: 'Authentication required' }, 401);
				}
				if (
					!parsed.pathname.startsWith('/auth/') &&
					!parsed.pathname.startsWith('/admin/') &&
					restoreFencedProfiles.has(session.profileId) &&
					!(method === 'GET' && parsed.pathname === '/api/backups')
				) {
					return jsonRes({ detail: RESTORE_FENCE_DETAIL, code: 'restore_fence' }, 503);
				}

				if (parsed.pathname === '/auth/me') {
					return jsonRes({
						id: session.accountId,
						profile_id: session.profileId,
						username: session.username,
						display_name: session.displayName,
						role: session.role,
						must_change_password: session.mustChangePassword
					});
				}
				if (parsed.pathname === '/auth/config') {
					return jsonRes({ oidc_enabled: false });
				}
				if (parsed.pathname === '/auth/methods' || parsed.pathname === '/auth/identities') {
					return jsonRes({
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						recent_auth_verified: false,
						oidc_identities: []
					});
				}
				if (parsed.pathname === '/auth/sessions') {
					return jsonRes({ sessions: [] });
				}
				if (parsed.pathname === '/admin/accounts') {
					if (session.role !== 'admin') return jsonRes({ detail: 'Forbidden' }, 403);
					return jsonRes({ accounts: [], unattached_fenced_profiles: [] });
				}
				if (parsed.pathname === '/admin/auth-backups') {
					return jsonRes({
						enabled: false,
						interval_hours: 24,
						last_success_at: null,
						last_attempt_at: null,
						last_error: null,
						last_restore_at: null,
						backups: []
					});
				}
				if (parsed.pathname === '/api/overview') {
					return jsonRes({
						recommendation_run_id: 'run-1',
						recommendations: [],
						recommendations_has_more: false,
						decisions: [],
						decisions_has_more: false,
						history: [],
						sources: [],
						settings: {}
					});
				}
				if (parsed.pathname === '/api/backups') {
					return jsonRes({
						enabled: false,
						interval_hours: 24,
						retention_count: 14,
						last_success_at: null,
						last_error: null,
						next_backup_at: null,
						backups: [
							{ id: 'snap-1', created_at: '2026-11-01T00:00:00Z', size_bytes: 4096 }
						]
					});
				}
				if (parsed.pathname === '/api/recommendations') {
					return jsonRes([]);
				}
				if (parsed.pathname === '/api/candidates/quality') {
					return jsonRes({ total_candidates: 0, flagged_candidates: 0 });
				}
				if (parsed.pathname === '/api/reading-history/scores') {
					return jsonRes([]);
				}
				if (parsed.pathname.startsWith('/api/reading-history/')) {
					return jsonRes({
						id: 7,
						title: 'Book',
						author: 'Author',
						rating: 5,
						read_at: '2026-01-15',
						source: 'manual',
						created_at: '2026-01-15T00:00:00Z',
						job_id: null
					});
				}
				if (parsed.pathname === '/api/telemetry/events') {
					return jsonRes({ accepted: true });
				}
				if (parsed.pathname === '/api/sources/opml') {
					return new Response('<opml version="2.0"></opml>', {
						status: 200,
						headers: {
							'content-type': 'application/xml; charset=utf-8',
							'cache-control': 'private, no-store'
						}
					});
				}
				if (parsed.pathname.startsWith('/api/candidates/') && parsed.pathname.endsWith('/decision')) {
					return jsonRes({ ok: true, id: 7, status: 'saved' });
				}
				return jsonRes({ ok: true });
			});

			vi.stubGlobal('fetch', fetchMock);
			return {
				sessions,
				deletedProfiles,
				restoreFencedProfiles,
				engineCalls,
				setOutage(mode: 'none' | 'network' | 'bad_gateway') {
					outageMode = mode;
				},
				snapshotAuth(): Map<string, SimulatedSession> {
					return new Map(
						[...sessions.entries()].map(([token, value]) => [token, { ...value }])
					);
				},
				restoreAuth(snapshot: Map<string, SimulatedSession>) {
					sessions.clear();
					for (const [token, value] of snapshot.entries()) {
						sessions.set(token, { ...value });
					}
				}
			};
		}

		async function dispatchRealRoute(request: Request, sessionCookie?: string): Promise<Response> {
			const url = new URL(request.url);
			const newCookies = new Map<string, string>();
			const cookies = {
				get: (name: string) => (name === 'bookward_session' ? sessionCookie : undefined),
				set(name: string, value: string, opts: Record<string, unknown>) {
					newCookies.set(name, serializeCookie(name, value, opts as never));
				},
				delete(name: string, opts: Record<string, unknown>) {
					cookies.set(name, '', { ...opts, maxAge: 0 });
				},
				serialize(name: string, value: string, opts: Record<string, unknown>) {
					return serializeCookie(name, value, opts as never);
				}
			};
			const event = {
				url,
				request,
				locals: {} as App.Locals,
				params: {} as Record<string, string>,
				cookies
			};

			const appendRecordedCookies = (headers: Headers) => {
				for (const serialized of newCookies.values()) {
					headers.append('set-cookie', serialized);
				}
			};

			try {
				return await handle({
					event: event as never,
					resolve: async () => {
						let response: Response;
						try {
							if (url.pathname === '/' && request.method === 'GET') {
								const [layoutData, pageData] = await Promise.all([
									layoutLoad(event as never),
									homeLoad(event as never)
								]);
								const status = (pageData as { restoreFenced?: boolean })?.restoreFenced ? 503 : 200;
								response = Response.json({ layoutData, pageData }, { status });
							} else if (url.pathname === '/account' && request.method === 'GET') {
								const [layoutData, pageData] = await Promise.all([
									layoutLoad(event as never),
									accountLoad(event as never)
								]);
								response = Response.json({ layoutData, pageData }, { status: 200 });
							} else if (url.pathname === '/admin' && request.method === 'GET') {
								const [layoutData, pageData] = await Promise.all([
									layoutLoad(event as never),
									adminLoad(event as never)
								]);
								response = Response.json({ layoutData, pageData }, { status: 200 });
							} else if (url.pathname === '/' && request.method === 'POST') {
								const actionResult = await homeActions.decide(event as never);
								const isEnhanced = request.headers.get('x-sveltekit-action') === 'true';
								if (isEnhanced) {
									if (isActionFailure(actionResult)) {
										response = Response.json(
											{
												type: 'failure',
												status: actionResult.status,
												data: actionResult.data
											},
											{ status: actionResult.status }
										);
									} else {
										response = Response.json({
											type: 'success',
											status: 200,
											data: actionResult
										});
									}
								} else {
									const [layoutData, pageData] = await Promise.all([
										layoutLoad(event as never),
										homeLoad(event as never)
									]);
									const status = isActionFailure(actionResult)
										? actionResult.status
										: (pageData as { restoreFenced?: boolean })?.restoreFenced
											? 503
											: 200;
									response = new Response(
										JSON.stringify({
											actionResult: isActionFailure(actionResult)
												? actionResult.data
												: actionResult,
											layoutData,
											pageData
										}),
										{
											status,
											headers: { 'content-type': 'text/html; charset=utf-8' }
										}
									);
								}
							} else if (url.pathname === '/api/recommendations') {
								response = await getRecommendations(event as never);
							} else if (url.pathname === '/api/reading-history/scores') {
								response = await getReadingHistoryScores(event as never);
							} else if (url.pathname.startsWith('/api/reading-history/')) {
								event.params.id = url.pathname.slice('/api/reading-history/'.length);
								response = await putReadingHistoryItem(event as never);
							} else if (url.pathname === '/api/telemetry') {
								response = await postTelemetry(event as never);
							} else if (url.pathname === '/api/candidates/quality') {
								response = await getCandidatesQuality(event as never);
							} else if (url.pathname === '/api/backups') {
								response = await getBackups(event as never);
							} else if (url.pathname === '/api/sources/opml') {
								response = await getOpml(event as never);
							} else {
								response = new Response('not found', { status: 404 });
							}
							response = new Response(response.body, {
								status: response.status,
								headers: new Headers(response.headers)
							});
							appendRecordedCookies(response.headers);
							return response;
						} catch (err) {
							if (isHttpError(err)) {
								const errRes = Response.json({ message: err.body.message }, { status: err.status });
								appendRecordedCookies(errRes.headers);
								return errRes;
							}
							throw err;
						} finally {
							cookies.set = () => {
								throw new Error(
									'Cannot use `cookies.set(...)` after the response has been generated'
								);
							};
						}
					}
				} as never);
			} catch (err) {
				if (isRedirect(err)) {
					const redirectHeaders = new Headers({ location: err.location });
					appendRecordedCookies(redirectHeaders);
					return new Response(null, { status: err.status, headers: redirectHeaders });
				}
				if (isHttpError(err)) {
					const errHeaders = new Headers({ 'content-type': 'application/json' });
					appendRecordedCookies(errHeaders);
					return new Response(JSON.stringify({ message: err.body.message }), {
						status: err.status,
						headers: errHeaders
					});
				}
				throw err;
			}
		}

		it('enforces forced-password redirects without renewing cookies across SSR loads, form actions, and direct API calls (including early validation)', async () => {
			const sim = createSimulatedEngine();
			sim.sessions.set('temp-session', {
				accountId: 'u-temp',
				profileId: 'temp-profile',
				username: 'reader',
				displayName: 'Reader',
				role: 'admin',
				mustChangePassword: true
			});

			// SSR GET / and GET /admin redirect 303 to forced-password /account without renewing cookie or calling data routes.
			for (const [ssrUrl, expectedLocation] of [
				['https://books.test/', '/account?force_password_change=1'],
				['https://books.test/admin', '/account?force_password_change=1&next=%2Fadmin']
			]) {
				sim.engineCalls.length = 0;
				const res = await dispatchRealRoute(new Request(ssrUrl), 'temp-session');
				expect(res.status).toBe(303);
				expect(res.headers.get('location')).toBe(expectedLocation);
				expect(res.headers.get('set-cookie')).toBeNull();
				expect(sim.engineCalls.map((c) => c.path)).toEqual(['/auth/me']);
			}

			// SSR GET /account succeeds (200) and renews bookward_session so the user can change their temporary credential.
			const accountRes = await dispatchRealRoute(
				new Request('https://books.test/account'),
				'temp-session'
			);
			expect(accountRes.status).toBe(200);
			expect(accountRes.headers.get('set-cookie')).toContain('bookward_session=temp-session');

			// Unhydrated HTML POST /?/decide (both valid payload and early-validation payload) redirects 303 without renewing cookie.
			for (const formBody of [
				new URLSearchParams({ __profile_id: 'temp-profile', id: '7', status: 'saved' }),
				new URLSearchParams({ __profile_id: 'temp-profile', id: 'not-a-number', status: 'saved' })
			]) {
				const htmlPostRes = await dispatchRealRoute(
					new Request('https://books.test/?/decide', {
						method: 'POST',
						headers: {
							origin: 'https://books.test',
							accept: 'text/html',
							'content-type': 'application/x-www-form-urlencoded'
						},
						body: formBody
					}),
					'temp-session'
				);
				expect(htmlPostRes.status).toBe(303);
				expect(htmlPostRes.headers.get('location')).toBe('/account?force_password_change=1');
				expect(htmlPostRes.headers.get('set-cookie')).toBeNull();
			}

			// Direct API calls: normal GET /api/recommendations, best-effort POST /api/telemetry, and early-validation GET /api/recommendations?limit=999 + empty POST /api/telemetry all redirect 303 without renewing cookie.
			for (const apiReq of [
				new Request('https://books.test/api/recommendations'),
				new Request('https://books.test/api/recommendations?limit=999'),
				new Request('https://books.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'https://books.test', 'content-type': 'application/json' },
					body: JSON.stringify({
						expected_profile_id: 'temp-profile',
						events: [{ name: 'impression', candidate_id: 1 }]
					})
				}),
				new Request('https://books.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'https://books.test', 'content-type': 'application/json' },
					body: JSON.stringify({ expected_profile_id: 'temp-profile', events: [] })
				})
			]) {
				const apiRes = await dispatchRealRoute(apiReq, 'temp-session');
				expect(apiRes.status).toBe(303);
				expect(apiRes.headers.get('location')).toBe('/account?force_password_change=1');
				expect(apiRes.headers.get('set-cookie')).toBeNull();
			}
		});

		it('covers missing, stale, and deleted profiles across SSR, form actions, and direct API calls', async () => {
			const sim = createSimulatedEngine();
			sim.sessions.set('alice-session', {
				accountId: 'alice',
				profileId: 'alice-profile',
				username: 'alice',
				displayName: 'Alice',
				role: 'user',
				mustChangePassword: false
			});

			// 1. SSR GET / with blank or mismatched x-bookward-profile returns 409 JSON without touching cookie.
			for (const badHeader of ['', 'bob-profile']) {
				const ssrMismatch = await dispatchRealRoute(
					new Request('https://books.test/', {
						headers: { 'x-bookward-profile': badHeader }
					}),
					'alice-session'
				);
				expect(ssrMismatch.status).toBe(409);
				expect(ssrMismatch.headers.get('set-cookie')).toBeNull();
			}

			// 2. Unhydrated HTML POST /?/decide with missing __profile_id or stale __profile_id (including early validation) returns 409 HTML <main> without touching cookie.
			for (const formBody of [
				new URLSearchParams({ id: '7', status: 'saved' }),
				new URLSearchParams({ __profile_id: 'bob-profile', id: '7', status: 'saved' }),
				new URLSearchParams({ __profile_id: 'bob-profile', id: 'bad-id', status: 'saved' })
			]) {
				const htmlMismatch = await dispatchRealRoute(
					new Request('https://books.test/?/decide', {
						method: 'POST',
						headers: {
							origin: 'https://books.test',
							accept: 'text/html',
							'content-type': 'application/x-www-form-urlencoded'
						},
						body: formBody
					}),
					'alice-session'
				);
				expect(htmlMismatch.status).toBe(409);
				expect(htmlMismatch.headers.get('content-type')).toContain('text/html');
				await expect(htmlMismatch.text()).resolves.toContain('<main id="main-content"');
				expect(htmlMismatch.headers.get('set-cookie')).toBeNull();
			}

			// 3. Direct API mutations missing expected_profile_id / x-bookward-profile and GETs with blank/stale x-bookward-profile return 409 JSON without touching cookie.
			for (const apiReq of [
				new Request('https://books.test/api/reading-history/7', {
					method: 'PUT',
					headers: { origin: 'https://books.test', 'content-type': 'application/json' },
					body: JSON.stringify({ rating: 4 })
				}),
				new Request('https://books.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'https://books.test', 'content-type': 'application/json' },
					body: JSON.stringify({ events: [{ name: 'view', candidate_id: 1 }] })
				}),
				new Request('https://books.test/api/recommendations', {
					headers: { 'x-bookward-profile': '' }
				}),
				new Request('https://books.test/api/candidates/quality', {
					headers: { 'x-bookward-profile': 'bob-profile' }
				}),
				new Request('https://books.test/api/recommendations?limit=999', {
					headers: { 'x-bookward-profile': 'bob-profile' }
				})
			]) {
				const apiMismatch = await dispatchRealRoute(apiReq, 'alice-session');
				expect(apiMismatch.status).toBe(409);
				expect(apiMismatch.headers.get('set-cookie')).toBeNull();
			}

			// 4. Deleted profile (ProfileDeletedError -> 401 in engine) clears cookie on direct API (401 JSON) and SSR after session revocation (303 /login).
			sim.deletedProfiles.add('alice-profile');
			const deletedApiRes = await dispatchRealRoute(
				new Request('https://books.test/api/recommendations', {
					headers: { 'x-bookward-profile': 'alice-profile' }
				}),
				'alice-session'
			);
			expect(deletedApiRes.status).toBe(401);
			expect(deletedApiRes.headers.get('set-cookie')).toContain('Max-Age=0');

			sim.sessions.delete('alice-session');
			const deletedSsrRes = await dispatchRealRoute(
				new Request('https://books.test/'),
				'alice-session'
			);
			expect(deletedSsrRes.status).toBe(303);
			expect(deletedSsrRes.headers.get('location')).toBe('/login?next=%2F');
			expect(deletedSsrRes.headers.get('set-cookie')).toContain('Max-Age=0');
		});

		it('preserves #437 session revocation and auth-backup restore semantics across SSR and direct API calls', async () => {
			const sim = createSimulatedEngine();
			sim.sessions.set('keep-session', {
				accountId: 'alice',
				profileId: 'alice-profile',
				username: 'alice',
				displayName: 'Alice',
				role: 'user',
				mustChangePassword: false
			});
			const snap = sim.snapshotAuth();
			sim.sessions.set('sibling-session', {
				accountId: 'alice',
				profileId: 'alice-profile',
				username: 'alice',
				displayName: 'Alice',
				role: 'user',
				mustChangePassword: false
			});

			// Both sessions work initially across SSR and direct API.
			expect(
				(await dispatchRealRoute(new Request('https://books.test/'), 'sibling-session')).status
			).toBe(200);
			expect(
				(
					await dispatchRealRoute(
						new Request('https://books.test/api/recommendations'),
						'sibling-session'
					)
				).status
			).toBe(200);

			// 1. Simulate #437 revoke_other_sessions / revoke_account_session: sibling-session is revoked while keep-session remains valid.
			sim.sessions.delete('sibling-session');

			const revokedSsr = await dispatchRealRoute(
				new Request('https://books.test/?view=settings'),
				'sibling-session'
			);
			expect(revokedSsr.status).toBe(303);
			expect(revokedSsr.headers.get('location')).toBe('/login?next=%2F%3Fview%3Dsettings');
			expect(revokedSsr.headers.get('set-cookie')).toContain('Max-Age=0');

			const revokedHtmlPost = await dispatchRealRoute(
				new Request('https://books.test/?/decide', {
					method: 'POST',
					headers: {
						origin: 'https://books.test',
						accept: 'text/html',
						'content-type': 'application/x-www-form-urlencoded'
					},
					body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
				}),
				'sibling-session'
			);
			expect(revokedHtmlPost.status).toBe(303);
			expect(revokedHtmlPost.headers.get('location')).toBe('/login?next=%2F%3F%2Fdecide');
			expect(revokedHtmlPost.headers.get('set-cookie')).toContain('Max-Age=0');

			const revokedEnhancedPost = await dispatchRealRoute(
				new Request('https://books.test/?/decide', {
					method: 'POST',
					headers: {
						origin: 'https://books.test',
						accept: 'application/json',
						'x-sveltekit-action': 'true',
						'content-type': 'application/x-www-form-urlencoded'
					},
					body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
				}),
				'sibling-session'
			);
			expect(revokedEnhancedPost.status).toBe(401);
			expect(revokedEnhancedPost.headers.get('set-cookie')).toContain('Max-Age=0');

			for (const apiReq of [
				new Request('https://books.test/api/recommendations'),
				new Request('https://books.test/api/sources/opml'),
				new Request('https://books.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'https://books.test', 'content-type': 'application/json' },
					body: JSON.stringify({
						expected_profile_id: 'alice-profile',
						events: [{ name: 'view', candidate_id: 1 }]
					})
				}),
				new Request('https://books.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'https://books.test', 'content-type': 'application/json' },
					body: JSON.stringify({ expected_profile_id: 'alice-profile', events: [] })
				}),
				new Request('https://books.test/api/reading-history/not-an-int', {
					method: 'PUT',
					headers: {
						origin: 'https://books.test',
						'x-bookward-profile': 'alice-profile',
						'content-type': 'application/json'
					},
					body: JSON.stringify({ rating: 5 })
				})
			]) {
				const revokedApi = await dispatchRealRoute(apiReq, 'sibling-session');
				expect(revokedApi.status).toBe(401);
				expect(revokedApi.headers.get('set-cookie')).toContain('Max-Age=0');
			}

			// Current session continues succeeding and renewing cookies across SSR and direct API.
			const keepSsr = await dispatchRealRoute(new Request('https://books.test/'), 'keep-session');
			expect(keepSsr.status).toBe(200);
			expect(keepSsr.headers.get('set-cookie')).toContain('bookward_session=keep-session');

			const keepApi = await dispatchRealRoute(
				new Request('https://books.test/api/recommendations'),
				'keep-session'
			);
			expect(keepApi.status).toBe(200);
			expect(keepApi.headers.get('set-cookie')).toContain('bookward_session=keep-session');

			// 2. Simulate #437 restore_auth_backup: restoring an auth snapshot revokes ALL sessions (including pre-snapshot sessions).
			expect(snap.has('keep-session')).toBe(true);
			sim.sessions.clear();

			const restoredSsr = await dispatchRealRoute(
				new Request('https://books.test/'),
				'keep-session'
			);
			expect(restoredSsr.status).toBe(303);
			expect(restoredSsr.headers.get('location')).toBe('/login?next=%2F');
			expect(restoredSsr.headers.get('set-cookie')).toContain('Max-Age=0');

			const restoredApi = await dispatchRealRoute(
				new Request('https://books.test/api/recommendations'),
				'keep-session'
			);
			expect(restoredApi.status).toBe(401);
			expect(restoredApi.headers.get('set-cookie')).toContain('Max-Age=0');
		});

		it('handles early validation, cookie renewal, and #437 restore-fence vs outage 5xx across SSR and direct API calls', async () => {
			const sim = createSimulatedEngine();
			sim.sessions.set('valid-session', {
				accountId: 'alice',
				profileId: 'alice-profile',
				username: 'alice',
				displayName: 'Alice',
				role: 'user',
				mustChangePassword: false
			});

			// 1. Valid session on early-validation routes returns route validation status (400 / 204) AND renews bookward_session cookie.
			const badRecs = await dispatchRealRoute(
				new Request('https://books.test/api/recommendations?limit=999'),
				'valid-session'
			);
			expect(badRecs.status).toBe(400);
			expect(badRecs.headers.get('cache-control')).toBe('private, no-store');
			expect(badRecs.headers.get('set-cookie')).toContain('bookward_session=valid-session');
			expect(badRecs.headers.get('set-cookie')).toContain('Max-Age=86400');
			expect(badRecs.headers.get('set-cookie')).toContain('Secure');

			const badScores = await dispatchRealRoute(
				new Request('https://books.test/api/reading-history/scores?offset=-1'),
				'valid-session'
			);
			expect(badScores.status).toBe(400);
			expect(badScores.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			const badHistoryPut = await dispatchRealRoute(
				new Request('https://books.test/api/reading-history/bad-id', {
					method: 'PUT',
					headers: {
						origin: 'https://books.test',
						'x-bookward-profile': 'alice-profile',
						'content-type': 'application/json'
					},
					body: JSON.stringify({ rating: 5 })
				}),
				'valid-session'
			);
			expect(badHistoryPut.status).toBe(400);
			expect(badHistoryPut.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			const emptyTelemetry = await dispatchRealRoute(
				new Request('https://books.test/api/telemetry', {
					method: 'POST',
					headers: { origin: 'https://books.test', 'content-type': 'application/json' },
					body: JSON.stringify({ expected_profile_id: 'alice-profile', events: [] })
				}),
				'valid-session'
			);
			expect(emptyTelemetry.status).toBe(204);
			expect(emptyTelemetry.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			const badEnhancedDecide = await dispatchRealRoute(
				new Request('https://books.test/?/decide', {
					method: 'POST',
					headers: {
						origin: 'https://books.test',
						accept: 'application/json',
						'x-sveltekit-action': 'true',
						'content-type': 'application/x-www-form-urlencoded'
					},
					body: new URLSearchParams({ __profile_id: 'alice-profile', id: 'bad', status: 'saved' })
				}),
				'valid-session'
			);
			expect(badEnhancedDecide.status).toBe(400);
			expect(badEnhancedDecide.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			// 2. #437 restore fence preserves RESTORE_FENCE_DETAIL (not generic outage copy) AND renews bookward_session across SSR, form actions, and direct API calls.
			sim.restoreFencedProfiles.add('alice-profile');

			const fencedSsr = await dispatchRealRoute(
				new Request('https://books.test/'),
				'valid-session'
			);
			expect(fencedSsr.status).toBe(503);
			await expect(fencedSsr.json()).resolves.toMatchObject({
				pageData: {
					restoreFenced: true,
					restoreFenceDetail: RESTORE_FENCE_DETAIL,
					backupStatus: { backups: [expect.objectContaining({ id: 'snap-1' })] }
				}
			});
			expect(fencedSsr.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			const fencedDecide = await dispatchRealRoute(
				new Request('https://books.test/?/decide', {
					method: 'POST',
					headers: {
						origin: 'https://books.test',
						accept: 'application/json',
						'x-sveltekit-action': 'true',
						'content-type': 'application/x-www-form-urlencoded'
					},
					body: new URLSearchParams({ __profile_id: 'alice-profile', id: '7', status: 'saved' })
				}),
				'valid-session'
			);
			expect(fencedDecide.status).toBe(503);
			await expect(fencedDecide.json()).resolves.toMatchObject({
				type: 'failure',
				status: 503,
				data: expect.objectContaining({ message: RESTORE_FENCE_DETAIL })
			});
			expect(fencedDecide.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			const fencedApiRecs = await dispatchRealRoute(
				new Request('https://books.test/api/recommendations'),
				'valid-session'
			);
			expect(fencedApiRecs.status).toBe(503);
			await expect(fencedApiRecs.json()).resolves.toEqual({ message: RESTORE_FENCE_DETAIL });
			expect(fencedApiRecs.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			const fencedApiBackups = await dispatchRealRoute(
				new Request('https://books.test/api/backups'),
				'valid-session'
			);
			expect(fencedApiBackups.status).toBe(200);
			expect(fencedApiBackups.headers.get('set-cookie')).toContain('bookward_session=valid-session');

			sim.restoreFencedProfiles.clear();

			// 3. Real upstream 5xx / network outages fail closed with 503 ENGINE_UNAVAILABLE_MESSAGE (even on best-effort POST /api/telemetry and early-validation routes) WITHOUT renewing or deleting bookward_session.
			for (const mode of ['bad_gateway', 'network'] as const) {
				sim.setOutage(mode);
				for (const req of [
					new Request('https://books.test/'),
					new Request('https://books.test/api/recommendations'),
					new Request('https://books.test/api/recommendations?limit=999'),
					new Request('https://books.test/api/telemetry', {
						method: 'POST',
						headers: { origin: 'https://books.test', 'content-type': 'application/json' },
						body: JSON.stringify({
							expected_profile_id: 'alice-profile',
							events: [{ name: 'view', candidate_id: 1 }]
						})
					})
				]) {
					const outageRes = await dispatchRealRoute(req, 'valid-session');
					expect(outageRes.status).toBe(503);
					await expect(outageRes.json()).resolves.toMatchObject({
						message: ENGINE_UNAVAILABLE_MESSAGE
					});
					expect(outageRes.headers.get('set-cookie')).toBeNull();
				}
			}
		});
	});

	it('allows unauthenticated access to /setup-password/[token] with no-store and no-referrer headers while enforcing CSRF on POST', async () => {
		const getResponse = await handle({
			event: eventFor(new Request('https://books.test/setup-password/test-token-123')),
			resolve: async () => new Response('setup page', { status: 200 })
		});
		expect(getResponse.status).toBe(200);
		expect(getResponse.headers.get('cache-control')).toBe('no-store');
		expect(getResponse.headers.get('referrer-policy')).toBe('no-referrer');

		const crossOriginPost = await handle({
			event: eventFor(
				new Request('https://books.test/setup-password/test-token-123', {
					method: 'POST',
					headers: { origin: 'https://evil.example' }
				})
			),
			resolve: async () => new Response('should not reach', { status: 200 })
		});
		expect(crossOriginPost.status).toBe(403);

		const sameOriginPost = await handle({
			event: eventFor(
				new Request('https://books.test/setup-password/test-token-123', {
					method: 'POST',
					headers: { origin: 'https://books.test' }
				})
			),
			resolve: async () => new Response('ok', { status: 200 })
		});
		expect(sameOriginPost.status).toBe(200);
		expect(sameOriginPost.headers.get('cache-control')).toBe('no-store');
		expect(sameOriginPost.headers.get('referrer-policy')).toBe('no-referrer');
	});

	it('preserves bookward_session on Librarr connection test 502 errors, scrubs leaked paths, and still evicts expired sessions on 401', async () => {
		const dispatchTestLibrar = async (
			engineResponse: Response,
			session = 'valid-session'
		) => {
			vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(engineResponse));
			const request = new Request('https://books.test/?/testLibrar', {
				method: 'POST',
				headers: {
					origin: 'https://books.test',
					accept: 'application/json',
					'x-sveltekit-action': 'true',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({
					__profile_id: 'alice-profile',
					url: 'http://librarr:5050',
					apiKey: 'wrong-key-99',
					mediaType: 'audiobook'
				})
			});
			const event = eventFor(request, session) as {
				cookies: { set: ReturnType<typeof vi.fn>; delete: ReturnType<typeof vi.fn> };
			};
			const response = await handle({
				event: event as never,
				resolve: async () => {
					const actionResult = await homeActions.testLibrar!(event as never);
					if (isActionFailure(actionResult)) {
						return Response.json(
							{
								type: 'failure',
								status: actionResult.status,
								data: actionResult.data
							},
							{ status: actionResult.status }
						);
					}
					return Response.json({ type: 'success', status: 200, data: actionResult });
				}
			} as never);
			return { response, event };
		};

		// 1. Rejected Librarr API key (HTTP 502) keeps bookward_session intact and returns the sanitized Librarr message
		const rejectedMsg =
			'Librarr connection test failed: Librarr rejected the API key (HTTP 401). Check your Librarr API key.';
		const rejected = await dispatchTestLibrar(
			new Response(JSON.stringify({ detail: rejectedMsg }), {
				status: 502,
				headers: { 'content-type': 'application/json' }
			})
		);
		expect(rejected.response.status).toBe(502);
		await expect(rejected.response.json()).resolves.toMatchObject({
			type: 'failure',
			status: 502,
			data: { message: rejectedMsg }
		});
		expect(rejected.event.cookies.delete).not.toHaveBeenCalled();
		expect(rejected.event.cookies.set).toHaveBeenCalledWith(
			'bookward_session',
			'valid-session',
			expect.objectContaining({ httpOnly: true, path: '/' })
		);

		// 2. Unreachable / upstream HTTP 500 Librarr failure (HTTP 502) keeps session and surfaces Librarr reason instead of ENGINE_UNAVAILABLE_MESSAGE
		const upstreamMsg =
			'Librarr connection test failed: Librarr returned HTTP 500: upstream unavailable';
		const upstream = await dispatchTestLibrar(
			new Response(JSON.stringify({ detail: upstreamMsg }), {
				status: 502,
				headers: { 'content-type': 'application/json' }
			})
		);
		expect(upstream.response.status).toBe(502);
		await expect(upstream.response.json()).resolves.toMatchObject({
			type: 'failure',
			status: 502,
			data: { message: upstreamMsg }
		});
		expect(upstream.event.cookies.delete).not.toHaveBeenCalled();

		// 3. Scrubbed internal leak string (local file path) still fails closed to ENGINE_UNAVAILABLE_MESSAGE without deleting the session
		const leaked = await dispatchTestLibrar(
			new Response(
				JSON.stringify({
					detail: 'Librarr connection test failed: unable to read /etc/bookward/librarr.key'
				}),
				{
					status: 502,
					headers: { 'content-type': 'application/json' }
				}
			)
		);
		expect(leaked.response.status).toBe(503);
		await expect(leaked.response.json()).resolves.toMatchObject({
			message: ENGINE_UNAVAILABLE_MESSAGE
		});
		expect(leaked.event.cookies.delete).not.toHaveBeenCalled();

		// 4. Expired Bookward session (HTTP 401 from engine auth middleware) still clears bookward_session
		const expired = await dispatchTestLibrar(
			new Response(JSON.stringify({ detail: 'Authentication required' }), {
				status: 401,
				headers: { 'content-type': 'application/json' }
			}),
			'expired-session'
		);
		expect(expired.response.status).toBe(401);
		expect(expired.event.cookies.delete).toHaveBeenCalledWith(
			'bookward_session',
			expect.objectContaining({ path: '/' })
		);
	});
});
