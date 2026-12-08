import { randomUUID } from 'node:crypto';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { engine } = vi.hoisted(() => ({
	engine: vi.fn(),
}));

vi.mock('#lib/server/engine.js', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/server/engine.js')>();
	return {
		...actual,
		engine,
	};
});

import {
	EngineError,
	SERVICE_AUTH_MISMATCH_CODE,
	SERVICE_AUTH_MISMATCH_MESSAGE
} from '#lib/server/engine.js';
import { currentClientIp } from '#lib/server/request-context.js';
import { actions, load } from './+page.server';

const oidcConfig = { setup_required: false, local_login_enabled: true, oidc_enabled: true };
const makeLongInput = () => randomUUID();
const makeShortInput = () => randomUUID().slice(0, 8);

function assertNoPasswordEcho(result: unknown, submitted: string) {
	const payload = (result as { data?: { values?: Record<string, unknown> } })?.data;
	expect(payload).not.toHaveProperty('password');
	expect(payload?.values).not.toHaveProperty('password');
	expect(JSON.stringify(result)).not.toContain(submitted);
}

describe('login page loader', () => {
	beforeEach(() => {
		vi.stubEnv('OIDC_AUTO_LOGIN', 'false');
		engine.mockReset();
	});
	afterEach(() => vi.unstubAllEnvs());

	it('starts configured SSO automatically and keeps the requested page', async () => {
		vi.stubEnv('OIDC_AUTO_LOGIN', 'true');
		engine.mockResolvedValue(oidcConfig);

		await expect(load({ url: new URL('https://bookward.test/login?next=%2Faccount') } as never))
			.rejects.toMatchObject({ status: 303, location: '/auth/oidc/start?intent=login&next=%2Faccount' });
	});

	it('does not auto-start SSO during setup, after an SSO failure, or on the explicit local-login route', async () => {
		vi.stubEnv('OIDC_AUTO_LOGIN', 'true');
		engine.mockResolvedValue(oidcConfig);
		const manual = await load({ url: new URL('https://bookward.test/login?manual=1') } as never);
		expect(manual).toMatchObject({ auto_sso: true, manual_login: true, oidc_enabled: true });

		const failed = await load({ url: new URL('https://bookward.test/login?error=unlinked&next=%2Faccount') } as never);
		expect(failed).toMatchObject({ next: '/account', error: expect.stringContaining('not linked yet') });

		const disabled = await load({ url: new URL('https://bookward.test/login?error=disabled&next=%2Faccount') } as never);
		expect(disabled).toMatchObject({
			next: '/account',
			auto_sso: true,
			error: 'This account is disabled. Contact an administrator to restore access.'
		});

		engine.mockResolvedValue({ ...oidcConfig, setup_required: true });
		const setup = await load({ url: new URL('https://bookward.test/login') } as never);
		expect(setup).toMatchObject({ setup_required: true, auto_sso: true });

		engine.mockResolvedValue(oidcConfig);
		const deleted = await load({ url: new URL('https://bookward.test/login?deleted=1') } as never);
		expect(deleted).toMatchObject({
			auto_sso: true,
			notice: 'Your account was deleted.',
			error: ''
		});

		const cleanup = await load({
			url: new URL('https://bookward.test/login?manual=1&deleted=cleanup')
		} as never);
		expect(cleanup).toMatchObject({
			auto_sso: true,
			manual_login: true,
			notice: 'Account access was revoked; remaining profile cleanup will finish automatically.',
			error: ''
		});

		for (const [code, expectedSnippet, expectedTone] of [
			['callback_https', 'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL', 'error'],
			['issuer_https', 'The configured SSO issuer must use HTTPS', 'error'],
			['misconfigured', 'Single sign-on is misconfigured on this server', 'error'],
			['provider_error', 'The SSO provider returned an invalid discovery', 'error'],
			['unavailable', 'Single sign-on is temporarily unavailable', 'error'],
			['rate_limited', 'Too many single sign-on attempts', 'warning']
		] as const) {
			const recovered = await load({
				url: new URL(`https://bookward.test/login?error=${code}&next=%2Faccount`)
			} as never);
			expect(recovered).toMatchObject({
				auto_sso: true,
				local_login_enabled: true,
				next: '/account',
				error: expect.stringContaining(expectedSnippet),
				error_tone: expectedTone
			});
		}
		const unhydratedLoginAction = await load({
			url: new URL('https://bookward.test/login?/login')
		} as never);
		expect(unhydratedLoginAction).toMatchObject({
			auto_sso: true,
			manual_login: false,
			oidc_enabled: true
		});

		const manualLoginAction = await load({
			url: new URL('https://bookward.test/login?/login&manual=1')
		} as never);
		expect(manualLoginAction).toMatchObject({
			auto_sso: true,
			manual_login: true,
			oidc_enabled: true
		});
	});

	it('keeps the local form when no OIDC provider is configured', async () => {
		vi.stubEnv('OIDC_AUTO_LOGIN', 'true');
		engine.mockResolvedValue({ ...oidcConfig, oidc_enabled: false });

		const result = await load({ url: new URL('https://bookward.test/login') } as never);
		expect(result).toMatchObject({ oidc_enabled: false, auto_sso: false });
	});

	it('ignores an unsafe next URL before starting SSO', async () => {
		vi.stubEnv('OIDC_AUTO_LOGIN', 'true');
		engine.mockResolvedValue(oidcConfig);

		await expect(load({ url: new URL('https://bookward.test/login?next=%2F%2Fevil.example') } as never))
			.rejects.toMatchObject({ status: 303, location: '/auth/oidc/start?intent=login&next=%2F' });
	});

	it('throws HTTP 503 when /auth/config is unreachable or hooks flagged an outage', async () => {
		engine.mockRejectedValueOnce(new Error('fetch failed'));
		await expect(load({ url: new URL('https://bookward.test/login'), locals: {} } as never))
			.rejects.toMatchObject({ status: 503 });

		await expect(load({ url: new URL('https://bookward.test/login'), locals: { engineUnavailable: true } } as never))
			.rejects.toMatchObject({ status: 503 });
		expect(engine).toHaveBeenCalledTimes(1);

		await expect(
			load({
				url: new URL('https://bookward.test/login'),
				locals: { engineUnavailable: true, engineUnavailableReason: SERVICE_AUTH_MISMATCH_CODE }
			} as never)
		).rejects.toMatchObject({
			status: 503,
			body: { code: SERVICE_AUTH_MISMATCH_CODE, message: SERVICE_AUTH_MISMATCH_MESSAGE }
		});

		engine.mockRejectedValueOnce(
			new EngineError(
				SERVICE_AUTH_MISMATCH_MESSAGE,
				503,
				undefined,
				true,
				SERVICE_AUTH_MISMATCH_CODE
			)
		);
		await expect(
			load({ url: new URL('https://bookward.test/login'), locals: {} } as never)
		).rejects.toMatchObject({
			status: 503,
			body: { code: SERVICE_AUTH_MISMATCH_CODE, message: SERVICE_AUTH_MISMATCH_MESSAGE }
		});
	});

	it('forwards client IPs and distinguishes HTTP 429 wait guidance from HTTP 401 errors', async () => {
		let seenClientIp: string | undefined;
		engine.mockImplementationOnce(() => {
			seenClientIp = currentClientIp();
			return Promise.reject(new EngineError('Username or password is incorrect', 401));
		});
		const candidate = makeLongInput();
		const makeFormRequest = () => {
			const form = new FormData();
			form.set('username', 'bookward');
			form.set('password', candidate);
			return new Request('https://bookward.test/login?/login', { method: 'POST', body: form });
		};
		const setHeaders = vi.fn();

		const wrongPassword = await actions.login({
			request: makeFormRequest(),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login'),
			setHeaders,
			getClientAddress: () => '203.0.113.10'
		} as never);
		expect(seenClientIp).toBe('203.0.113.10');
		expect(wrongPassword).toMatchObject({
			status: 401,
			data: {
				formId: 'login',
				error: true,
				credentialError: true,
				message: 'Username or password is incorrect.',
				values: { username: 'bookward' }
			}
		});
		assertNoPasswordEcho(wrongPassword, candidate);
		expect(setHeaders).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(new EngineError('Too many failed password attempts.', 429, 895));
		const lockedOut = await actions.login({
			request: makeFormRequest(),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login'),
			setHeaders,
			getClientAddress: () => '203.0.113.10'
		} as never);
		expect(setHeaders).toHaveBeenCalledWith({ 'retry-after': '895' });
		expect(lockedOut).toMatchObject({
			status: 429,
			data: {
				formId: 'login',
				error: true,
				rateLimited: true,
				retryAfterSeconds: 895,
				message: expect.stringContaining('Wait 15 minutes'),
				values: { username: 'bookward' }
			}
		});
		expect((lockedOut as { data?: Record<string, unknown> }).data).not.toHaveProperty('credentialError');
		assertNoPasswordEcho(lockedOut, candidate);
	});

	it('omits Secure on HTTP setup and login session cookies and sets Secure on HTTPS', async () => {
		engine.mockResolvedValue({ session_token: 'admin-session', max_age: 86400 });
		const httpCookies = { set: vi.fn() };
		const setupCred = makeLongInput();
		const body = new URLSearchParams({
			username: 'admin',
			password: setupCred,
			confirm_password: setupCred
		});

		await expect(
			actions.setup({
				request: new Request('http://127.0.0.1:3000/login?/setup', {
					method: 'POST',
					headers: { 'content-type': 'application/x-www-form-urlencoded' },
					body
				}),
				cookies: httpCookies,
				url: new URL('http://127.0.0.1:3000/login')
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/' });

		expect(httpCookies.set).toHaveBeenCalledWith('bookward_session', 'admin-session', {
			httpOnly: true,
			secure: false,
			sameSite: 'lax',
			path: '/',
			maxAge: 86400
		});

		const httpsCookies = { set: vi.fn() };
		await expect(
			actions.login({
				request: new Request('https://books.example.com/login?/login', {
					method: 'POST',
					headers: { 'content-type': 'application/x-www-form-urlencoded' },
					body
				}),
				cookies: httpsCookies,
				url: new URL('https://books.example.com/login')
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/' });

		expect(httpsCookies.set).toHaveBeenCalledWith('bookward_session', 'admin-session', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/',
			maxAge: 86400
		});
	});
});

describe('login page actions', () => {
	beforeEach(() => {
		engine.mockReset();
	});

	it('returns fieldErrors, preserves username, and never echoes password when login validation fails', async () => {
		const candidate = makeLongInput();
		const body = new FormData();
		body.set('username', '   ');
		body.set('password', candidate);
		const result = await actions.login!({
			request: new Request('https://bookward.test/login', { method: 'POST', body }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'login',
				error: true,
				fieldErrors: { username: 'Enter your username.' },
				values: { username: '' }
			}
		});
		assertNoPasswordEcho(result, candidate);
		expect(engine).not.toHaveBeenCalled();
	});

	it('returns credentialError summary without per-field password error or password echo on 401 and 503 login failures', async () => {
		engine.mockRejectedValueOnce(new EngineError('Unauthorized', 401));
		const candidate = makeLongInput();
		const body = new FormData();
		body.set('username', 'reader');
		body.set('password', candidate);
		const result = await actions.login!({
			request: new Request('https://bookward.test/login', { method: 'POST', body }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(result).toMatchObject({
			status: 401,
			data: {
				formId: 'login',
				error: true,
				credentialError: true,
				message: 'Username or password is incorrect.',
				fieldErrors: {},
				values: { username: 'reader' }
			}
		});
		assertNoPasswordEcho(result, candidate);

		engine.mockRejectedValueOnce(new EngineError('Bookward engine is temporarily unavailable.', 503));
		const unavailableCandidate = makeLongInput();
		const unavailableBody = new FormData();
		unavailableBody.set('username', 'reader');
		unavailableBody.set('password', unavailableCandidate);
		const unavailableResult = await actions.login!({
			request: new Request('https://bookward.test/login', { method: 'POST', body: unavailableBody }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(unavailableResult).toMatchObject({
			status: 503,
			data: {
				formId: 'login',
				error: true,
				message: 'Bookward engine is temporarily unavailable.',
				fieldErrors: {},
				values: { username: 'reader' }
			}
		});
		assertNoPasswordEcho(unavailableResult, unavailableCandidate);

		engine.mockRejectedValueOnce(
			new EngineError(
				SERVICE_AUTH_MISMATCH_MESSAGE,
				503,
				undefined,
				true,
				SERVICE_AUTH_MISMATCH_CODE
			)
		);
		const mismatchPassword = makeLongInput();
		const mismatchBody = new FormData();
		mismatchBody.set('username', 'reader');
		mismatchBody.set('password', mismatchPassword);
		const mismatchResult = await actions.login!({
			request: new Request('https://bookward.test/login?/login', {
				method: 'POST',
				body: mismatchBody
			}),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(mismatchResult).toMatchObject({
			status: 503,
			data: {
				formId: 'login',
				error: true,
				code: SERVICE_AUTH_MISMATCH_CODE,
				message: SERVICE_AUTH_MISMATCH_MESSAGE,
				fieldErrors: {},
				values: { username: 'reader' }
			}
		});
		expect((mismatchResult as { data?: Record<string, unknown> }).data).not.toHaveProperty(
			'credentialError'
		);
		expect(
			String((mismatchResult as { data?: { message?: string } }).data?.message)
		).not.toContain('Username or password is incorrect.');
		assertNoPasswordEcho(mismatchResult, mismatchPassword);
	});

	it('enforces the 12-character password rule during setup, preserves username, and never echoes password', async () => {
		const shortCandidate = makeShortInput();
		const body = new FormData();
		body.set('username', 'admin');
		body.set('password', shortCandidate);
		const validationResult = await actions.setup!({
			request: new Request('https://bookward.test/login', { method: 'POST', body }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(validationResult).toMatchObject({
			status: 400,
			data: {
				formId: 'setup',
				error: true,
				fieldErrors: { password: 'Use a password between 12 and 1024 characters.' },
				values: { username: 'admin' }
			}
		});
		assertNoPasswordEcho(validationResult, shortCandidate);
		expect(engine).not.toHaveBeenCalled();
	});

	it('maps setup engine errors, preserves username, and never echoes password across 400 and 403 responses', async () => {
		engine.mockRejectedValueOnce(new EngineError('Password cannot contain control characters.', 400));
		const rejectedCandidate = makeLongInput();
		const rejectedBody = new FormData();
		rejectedBody.set('username', 'admin');
		rejectedBody.set('password', rejectedCandidate);
		rejectedBody.set('confirm_password', rejectedCandidate);
		const rejectedResult = await actions.setup!({
			request: new Request('https://bookward.test/login', { method: 'POST', body: rejectedBody }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(rejectedResult).toMatchObject({
			status: 400,
			data: {
				formId: 'setup',
				error: true,
				fieldErrors: { password: 'Password cannot contain control characters.' },
				values: { username: 'admin' }
			}
		});
		assertNoPasswordEcho(rejectedResult, rejectedCandidate);

		engine.mockRejectedValueOnce(new EngineError('Initial setup has already completed.', 403));
		const lockedSetupCandidate = makeLongInput();
		const engineBody = new FormData();
		engineBody.set('username', 'admin');
		engineBody.set('password', lockedSetupCandidate);
		engineBody.set('confirm_password', lockedSetupCandidate);
		const engineResult = await actions.setup!({
			request: new Request('https://bookward.test/login', { method: 'POST', body: engineBody }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(engineResult).toMatchObject({
			status: 403,
			data: {
				formId: 'setup',
				error: true,
				fieldErrors: {},
				values: { username: 'admin' }
			}
		});
		assertNoPasswordEcho(engineResult, lockedSetupCandidate);

		engine.mockRejectedValueOnce(
			new EngineError(
				SERVICE_AUTH_MISMATCH_MESSAGE,
				503,
				undefined,
				true,
				SERVICE_AUTH_MISMATCH_CODE
			)
		);
		const mismatchSetupCandidate = makeLongInput();
		const mismatchSetupBody = new FormData();
		mismatchSetupBody.set('username', 'admin');
		mismatchSetupBody.set('password', mismatchSetupCandidate);
		mismatchSetupBody.set('confirm_password', mismatchSetupCandidate);
		const mismatchSetupResult = await actions.setup!({
			request: new Request('https://bookward.test/login?/setup', {
				method: 'POST',
				body: mismatchSetupBody
			}),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);
		expect(mismatchSetupResult).toMatchObject({
			status: 503,
			data: {
				formId: 'setup',
				error: true,
				code: SERVICE_AUTH_MISMATCH_CODE,
				message: SERVICE_AUTH_MISMATCH_MESSAGE,
				fieldErrors: {},
				values: { username: 'admin' }
			}
		});
		assertNoPasswordEcho(mismatchSetupResult, mismatchSetupCandidate);
	});

	it('forwards Retry-After headers when password verification returns HTTP 503 during login or setup', async () => {
		const busyMessage = 'Password verification is busy. Try again shortly.';
		const loginCandidate = makeLongInput();
		const loginForm = new FormData();
		loginForm.set('username', 'reader');
		loginForm.set('password', loginCandidate);
		const loginHeaders = vi.fn();
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));

		const loginBusy = await actions.login!({
			request: new Request('https://bookward.test/login?/login', { method: 'POST', body: loginForm }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login'),
			setHeaders: loginHeaders
		} as never);
		expect(loginHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(loginBusy).toMatchObject({
			status: 503,
			data: {
				formId: 'login',
				error: true,
				message: busyMessage,
				values: { username: 'reader' }
			}
		});
		assertNoPasswordEcho(loginBusy, loginCandidate);

		const setupCandidate = makeLongInput();
		const setupForm = new FormData();
		setupForm.set('username', 'admin');
		setupForm.set('password', setupCandidate);
		setupForm.set('confirm_password', setupCandidate);
		const setupHeaders = vi.fn();
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));

		const setupBusy = await actions.setup!({
			request: new Request('https://bookward.test/login?/setup', { method: 'POST', body: setupForm }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login'),
			setHeaders: setupHeaders
		} as never);
		expect(setupHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(setupBusy).toMatchObject({
			status: 503,
			data: {
				formId: 'setup',
				error: true,
				message: busyMessage,
				values: { username: 'admin' }
			}
		});
		assertNoPasswordEcho(setupBusy, setupCandidate);
	});

	it('redirects must_change_password sign-ins directly to /account while preserving safe next paths', async () => {
		const password = makeLongInput();
		engine.mockResolvedValueOnce({
			session_token: 'temp-session-1',
			max_age: 3600,
			account: { must_change_password: true }
		});
		const adminNextForm = new FormData();
		adminNextForm.set('username', 'temp-admin');
		adminNextForm.set('password', password);
		adminNextForm.set('next', '/admin');

		await expect(
			actions.login({
				request: new Request('https://bookward.test/login?/login', {
					method: 'POST',
					body: adminNextForm
				}),
				cookies: { set: vi.fn() },
				url: new URL('https://bookward.test/login?next=%2Fadmin'),
				getClientAddress: () => '198.51.100.10'
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1&next=%2Fadmin'
		});

		engine.mockResolvedValueOnce({
			session_token: 'temp-session-2',
			max_age: 3600,
			account: { must_change_password: true }
		});
		const unsafeNextForm = new FormData();
		unsafeNextForm.set('username', 'temp-reader');
		unsafeNextForm.set('password', password);
		unsafeNextForm.set('next', '//evil.example');

		await expect(
			actions.login({
				request: new Request('https://bookward.test/login?/login', {
					method: 'POST',
					body: unsafeNextForm
				}),
				cookies: { set: vi.fn() },
				url: new URL('https://bookward.test/login'),
				getClientAddress: () => '198.51.100.10'
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1'
		});
	});

	it('validates and forwards optional display_name during first-time setup without echoing passwords', async () => {
		const candidate = makeLongInput();
		const overlongForm = new FormData();
		overlongForm.set('username', 'admin');
		overlongForm.set('display_name', 'x'.repeat(161));
		overlongForm.set('password', candidate);
		overlongForm.set('confirm_password', candidate);

		const overlongResult = await actions.setup!({
			request: new Request('https://bookward.test/login?/setup', {
				method: 'POST',
				body: overlongForm
			}),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);
		expect(overlongResult).toMatchObject({
			status: 400,
			data: {
				formId: 'setup',
				error: true,
				fieldErrors: { display_name: 'Use 160 characters or fewer.' },
				values: { username: 'admin', display_name: 'x'.repeat(161) }
			}
		});
		assertNoPasswordEcho(overlongResult, candidate);
		expect(engine).not.toHaveBeenCalled();

		const controlForm = new FormData();
		controlForm.set('username', 'admin');
		controlForm.set('display_name', 'Bad\x07Name');
		controlForm.set('password', candidate);
		controlForm.set('confirm_password', candidate);
		const controlResult = await actions.setup!({
			request: new Request('https://bookward.test/login?/setup', {
				method: 'POST',
				body: controlForm
			}),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);
		expect(controlResult).toMatchObject({
			status: 400,
			data: {
				formId: 'setup',
				error: true,
				fieldErrors: { display_name: 'Enter a valid display name.' }
			}
		});
		assertNoPasswordEcho(controlResult, candidate);

		engine.mockResolvedValueOnce({ session_token: 'setup-tok', max_age: 3600 });
		const validForm = new FormData();
		validForm.set('username', '  owner  ');
		validForm.set('display_name', '  Library Steward  ');
		validForm.set('password', candidate);
		validForm.set('confirm_password', candidate);
		await expect(
			actions.setup!({
				request: new Request('https://bookward.test/login?/setup', {
					method: 'POST',
					body: validForm
				}),
				cookies: { set: vi.fn() },
				url: new URL('https://bookward.test/login')
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/' });
		expect(engine).toHaveBeenCalledWith('/auth/setup', {
			method: 'POST',
			body: JSON.stringify({
				username: 'owner',
				display_name: 'Library Steward',
				password: candidate
			})
		});
	});

	it('rejects mismatched or missing confirm_password during first-time setup without echoing passwords', async () => {
		const first = makeLongInput();
		const second = makeLongInput();
		const form = new FormData();
		form.set('username', 'owner');
		form.set('password', first);
		form.set('confirm_password', second);

		const result = await actions.setup!({
			request: new Request('https://bookward.test/login?/setup', { method: 'POST', body: form }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/login')
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'setup',
				error: true,
				message: 'Passwords do not match.',
				fieldErrors: {
					confirm_password: 'Passwords do not match.'
				},
				values: { username: 'owner' }
			}
		});
		expect(engine).not.toHaveBeenCalled();
		assertNoPasswordEcho(result, first);
		assertNoPasswordEcho(result, second);
	});
});
