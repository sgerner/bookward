import { once } from 'node:events';
import http from 'node:http';
import { registerHooks } from 'node:module';
import type { AddressInfo } from 'node:net';
import { forwardedAddress } from '@sveltejs/adapter-server/runtime';
import { isRedirect } from '@sveltejs/kit';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { handle, init, isPublicApiPath, withSecurityHeaders } from './hooks.server';
import {
	SERVICE_AUTH_MISMATCH_CODE,
	SERVICE_AUTH_MISMATCH_MESSAGE,
	resetServiceAuthWarningState
} from '#lib/server/engine.js';
import {
	currentClientIp,
	currentSessionToken,
	resetClientAddressFallbackWarning
} from '#lib/server/request-context.js';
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
		const event = eventFor(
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
		const resolve = vi.fn();

		const response = await handle({ event: event as never, resolve } as never);
		expect(response.status).toBe(503);
		expect(resolve).not.toHaveBeenCalled();
		expect(event.cookies.delete).not.toHaveBeenCalled();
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

	it('redirects 403, 503, and 409 OIDC link requests to /account while retaining bookward_session', async () => {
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

		const validLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		const validResponse = await handle({
			event: eventFor(validLink, 'valid-session'),
			resolve: vi.fn(() => Promise.resolve(new Response('ok', { status: 302 })))
		} as never);
		expect(validResponse.status).toBe(302);

		vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')));
		const outageLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		const outageEvent = eventFor(outageLink, 'valid-session') as {
			cookies: { delete: ReturnType<typeof vi.fn> };
		};
		await expect(
			handle({ event: outageEvent as never, resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=unavailable'
		});
		expect(outageEvent.cookies.delete).not.toHaveBeenCalled();

		const forcedOutageLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile&force_password_change=1',
			{ headers: { 'sec-fetch-site': 'same-origin' } }
		);
		await expect(
			handle({ event: eventFor(forcedOutageLink, 'valid-session'), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=unavailable&force_password_change=1'
		});
	});

	it('preserves originating /account context on unauthenticated OIDC link starts, authenticated /login?next=... visits, and service_auth_mismatch mutations', async () => {
		const unauthLink = new Request(
			'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile&force_password_change=1'
		);
		await expect(
			handle({ event: eventFor(unauthLink), resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/login?next=%2Faccount%3Fforce_password_change%3D1'
		});

		mockSessionLookup('alice-profile');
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

		vi.spyOn(console, 'warn').mockImplementation(() => undefined);
		vi.stubEnv('ORIGIN', 'http://afterword.test');
		vi.stubGlobal(
			'fetch',
			vi.fn().mockResolvedValue(
				new Response(
					JSON.stringify({
						code: 'service_auth_mismatch',
						detail: 'Engine service token mismatch'
					}),
					{
						status: 403,
						headers: {
							'content-type': 'application/json',
							'x-bookward-error-code': 'service_auth_mismatch'
						}
					}
				)
			)
		);
		const mismatchAction = new Request('http://afterword.test/account?/changePassword', {
			method: 'POST',
			headers: {
				origin: 'http://afterword.test',
				accept: 'application/json',
				'x-sveltekit-action': 'true',
				'content-type': 'application/x-www-form-urlencoded'
			},
			body: new URLSearchParams({ __profile_id: 'alice-profile' })
		});
		const mismatchResponse = await handle({
			event: eventFor(mismatchAction, 'valid-session'),
			resolve: vi.fn()
		} as never);
		expect(mismatchResponse.status).toBe(503);
		expect(mismatchResponse.headers.get('x-bookward-error-code')).toBe('service_auth_mismatch');
		await expect(mismatchResponse.json()).resolves.toMatchObject({
			code: 'service_auth_mismatch'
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

		// Mutations and private /api/* requests return typed 503 JSON without clearing bookward_session.
		const mutationCases = [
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
			new Request('http://afterword.test/account?/changePassword', {
				method: 'POST',
				headers: {
					origin: 'http://afterword.test',
					accept: 'text/html,application/xhtml+xml',
					'content-type': 'application/x-www-form-urlencoded'
				},
				body: new URLSearchParams({ __profile_id: 'alice-profile' })
			}),
			new Request('http://afterword.test/api/recommendations')
		];
		for (const request of mutationCases) {
			const event = eventFor(request, 'valid-session') as {
				cookies: { delete: ReturnType<typeof vi.fn> };
			};
			const resolve = vi.fn();
			const response = await handle({ event: event as never, resolve } as never);

			expect(response.status).toBe(503);
			await expect(response.json()).resolves.toEqual({
				detail: SERVICE_AUTH_MISMATCH_MESSAGE,
				message: SERVICE_AUTH_MISMATCH_MESSAGE,
				code: SERVICE_AUTH_MISMATCH_CODE
			});
			expect(resolve).not.toHaveBeenCalled();
			expect(event.cookies.delete).not.toHaveBeenCalled();
		}

		// Session-bound OIDC link redirects to /account?link_error=unavailable while enroll fails closed with 503, both preserving bookward_session.
		const oidcLinkEvent = eventFor(
			new Request(
				'http://afterword.test/auth/oidc/start?intent=link&profile_id=alice-profile',
				{ headers: { 'sec-fetch-site': 'same-origin' } }
			),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		await expect(
			handle({ event: oidcLinkEvent as never, resolve: vi.fn() } as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=unavailable'
		});
		expect(oidcLinkEvent.cookies.delete).not.toHaveBeenCalled();

		const oidcEnrollEvent = eventFor(
			new Request(
				'http://afterword.test/auth/oidc/start?intent=enroll&profile_id=alice-profile',
				{ headers: { 'sec-fetch-site': 'same-origin' } }
			),
			'valid-session'
		) as { cookies: { delete: ReturnType<typeof vi.fn> } };
		const oidcEnrollResponse = await handle({
			event: oidcEnrollEvent as never,
			resolve: vi.fn()
		} as never);
		expect(oidcEnrollResponse.status).toBe(503);
		await expect(oidcEnrollResponse.text()).resolves.toBe(SERVICE_AUTH_MISMATCH_MESSAGE);
		expect(oidcEnrollEvent.cookies.delete).not.toHaveBeenCalled();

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
});
