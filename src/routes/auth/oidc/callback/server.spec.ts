import { beforeEach, describe, expect, it, vi } from 'vitest';

const { engine } = vi.hoisted(() => ({ engine: vi.fn() }));

vi.mock('#lib/server/engine.js', () => ({
	EngineError: class EngineError extends Error {
		constructor(
			message = 'Engine error',
			readonly status = 403,
			readonly retryAfterSeconds?: number | boolean,
			readonly unavailable?: boolean,
			readonly code?: string
		) {
			super(message);
		}
	},
	engine,
}));

import { EngineError } from '#lib/server/engine.js';
import { GET } from './+server';

describe('OIDC callback route', () => {
	beforeEach(() => engine.mockReset());

	it('returns a successful sign-in to the original safe route', async () => {
		engine.mockResolvedValue({ session_token: 'session', max_age: 3600 });
		const values: Record<string, string> = {
			oidc_state: 'csrf-value',
			oidc_intent: 'login',
			oidc_next: '/account?tab=security',
		};
		const cookies = {
			get: vi.fn((key: string) => values[key]),
			set: vi.fn(),
			delete: vi.fn(),
		};

		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=code-value&state=state-value'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?tab=security' });

		expect(cookies.delete).toHaveBeenCalledWith('oidc_next', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/auth/oidc',
		});
		expect(cookies.set).toHaveBeenCalledWith('bookward_session', 'session', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/',
			maxAge: 3600,
		});
	});

	it('omits Secure when deleting OIDC cookies and setting session cookies over HTTP', async () => {
		engine.mockResolvedValue({ session_token: 'lan-session', max_age: 3600 });
		const values: Record<string, string> = {
			oidc_state: 'csrf-value',
			oidc_intent: 'login',
			oidc_next: '/',
		};
		const cookies = { get: vi.fn((key: string) => values[key]), set: vi.fn(), delete: vi.fn() };

		await expect(GET({
			url: new URL('http://192.168.1.50:3000/auth/oidc/callback?code=code-value&state=state-value'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/' });

		for (const name of ['oidc_state', 'oidc_intent', 'oidc_next']) {
			expect(cookies.delete).toHaveBeenCalledWith(name, {
				httpOnly: true,
				secure: false,
				sameSite: 'lax',
				path: '/auth/oidc',
			});
		}
		expect(cookies.set).toHaveBeenCalledWith('bookward_session', 'lan-session', {
			httpOnly: true,
			secure: false,
			sameSite: 'lax',
			path: '/',
			maxAge: 3600,
		});
	});

	it('rejects an unsafe saved route and falls back to the Bookward home page', async () => {
		engine.mockResolvedValue({ session_token: 'session', max_age: 3600 });
		const values: Record<string, string> = {
			oidc_state: 'csrf-value',
			oidc_intent: 'login',
			oidc_next: '//evil.example',
		};
		const cookies = { get: vi.fn((key: string) => values[key]), set: vi.fn(), delete: vi.fn() };

		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=code-value&state=state-value'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/' });
	});

	it('routes disabled SSO accounts to /login?error=disabled and unlinked accounts to /login?error=unlinked', async () => {
		const makeCookies = (intent: string, next = '/account') => {
			const values: Record<string, string> = {
				oidc_state: 'csrf-value',
				oidc_intent: intent,
				oidc_next: next
			};
			return { get: vi.fn((key: string) => values[key]), set: vi.fn(), delete: vi.fn() };
		};

		engine.mockRejectedValueOnce(new EngineError('This SSO account is disabled', 403, undefined, undefined, 'account_disabled'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c1&state=s1'),
			cookies: makeCookies('login', '/account')
		} as never)).rejects.toMatchObject({ status: 303, location: '/login?error=disabled&next=%2Faccount' });

		engine.mockRejectedValueOnce(new EngineError('Not linked', 403, undefined, undefined, 'identity_unlinked'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c2&state=s2'),
			cookies: makeCookies('login', '/')
		} as never)).rejects.toMatchObject({ status: 303, location: '/login?error=unlinked' });
	});

	it('maps link and enroll callback codes to specific /account recovery query parameters', async () => {
		const makeCookies = (intent: 'link' | 'enroll', stateCookie = 'csrf-value') => {
			const values: Record<string, string> = {
				...(stateCookie ? { oidc_state: stateCookie } : {}),
				oidc_intent: intent
			};
			return { get: vi.fn((key: string) => values[key]), set: vi.fn(), delete: vi.fn() };
		};

		// Missing state cookie on link/enroll -> expired
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c0&state=s0'),
			cookies: makeCookies('link', '')
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?link_error=expired' });

		const cases: Array<['link' | 'enroll', number, string, string]> = [
			['link', 409, 'identity_conflict', '/account?link_error=conflict'],
			['link', 400, 'invalid_state', '/account?link_error=expired'],
			['link', 429, 'rate_limited', '/account?link_error=rate_limited'],
			['link', 502, 'oidc_provider_unavailable', '/account?link_error=unavailable'],
			['link', 401, 'reauth_required', '/account?reauth=1'],
			['link', 401, 'session_required', '/login?next=%2Faccount'],
			['enroll', 403, 'identity_mismatch', '/account?enroll_error=mismatch'],
			['enroll', 401, 'stale_auth_time', '/account?enroll_error=stale_auth'],
			['enroll', 400, 'no_linked_identity', '/account?enroll_error=no_identity'],
			['enroll', 400, 'invalid_state', '/account?enroll_error=expired'],
			['enroll', 429, 'rate_limited', '/account?enroll_error=rate_limited'],
			['enroll', 502, 'oidc_provider_error', '/account?enroll_error=provider_error'],
			['enroll', 503, 'oidc_provider_unavailable', '/account?enroll_error=unavailable']
		];

		for (const [intent, status, code, expectedLocation] of cases) {
			engine.mockRejectedValueOnce(new EngineError('Failure', status, undefined, undefined, code));
			await expect(GET({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
				cookies: makeCookies(intent)
			} as never)).rejects.toMatchObject({ status: 303, location: expectedLocation });
		}
	});

	it('returns unsuccessful or ambiguous callbacks to originating /account context when authenticated or force_password_change is active', async () => {
		const makeCookies = (values: Record<string, string>) => ({
			get: vi.fn((key: string) => values[key]),
			set: vi.fn(),
			delete: vi.fn()
		});

		// Missing oidc_intent and oidc_state while authenticated returns to /account instead of /login?error=sso
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
			locals: { user: { id: 'alice', must_change_password: true } },
			cookies: makeCookies({})
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=expired&force_password_change=1'
		});

		// Mid-flow account switch where engine reports session_required while browser holds another session
		engine.mockRejectedValueOnce(
			new EngineError('Session required', 401, undefined, undefined, 'session_required')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
			locals: { user: { id: 'bob', must_change_password: false } },
			cookies: makeCookies({
				oidc_state: 'csrf-value',
				oidc_intent: 'link',
				oidc_account_ctx: 'force_password_change'
			})
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?stale_profile=1&force_password_change=1'
		});

		// Empty callback payload on link/enroll returns to /account?link_error=1 instead of /login?error=sso
		engine.mockResolvedValueOnce({});
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
			locals: { user: { id: 'alice', must_change_password: false } },
			cookies: makeCookies({
				oidc_state: 'csrf-value',
				oidc_intent: 'link',
				oidc_account_ctx: 'force_password_change'
			})
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=1&force_password_change=1'
		});

		// Expired session (session_required with no locals.user) on forced-password link and enroll callbacks preserves force_password_change in /login?next=...
		for (const intent of ['link', 'enroll'] as const) {
			engine.mockRejectedValueOnce(
				new EngineError('Session required', 401, undefined, undefined, 'session_required')
			);
			await expect(GET({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
				locals: {},
				cookies: makeCookies({
					oidc_state: 'csrf-value',
					oidc_intent: intent,
					oidc_account_ctx: 'force_password_change'
				})
			} as never)).rejects.toMatchObject({
				status: 303,
				location: '/login?next=%2Faccount%3Fforce_password_change%3D1'
			});
		}

		// Forced-password OIDC login callback redirects through forcedPasswordLocation while preserving next.
		engine.mockResolvedValueOnce({
			session_token: 'oidc-forced-session',
			max_age: 3600,
			account: { must_change_password: true }
		});
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
			locals: {},
			cookies: makeCookies({
				oidc_state: 'csrf-value',
				oidc_intent: 'login',
				oidc_next: '/admin'
			})
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?force_password_change=1&next=%2Fadmin'
		});

		// Login callback forwards specific OIDC misconfiguration and provider codes
		engine.mockRejectedValueOnce(
			new EngineError('The SSO callback URL must use HTTPS', 500, undefined, undefined, 'oidc_misconfigured')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
			locals: {},
			cookies: makeCookies({
				oidc_state: 'csrf-value',
				oidc_intent: 'login',
				oidc_next: '/account'
			})
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?error=callback_https&next=%2Faccount'
		});

		engine.mockRejectedValueOnce(
			new EngineError('The SSO provider token request failed', 502, undefined, undefined, 'oidc_provider_error')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/callback?code=c&state=s'),
			locals: {},
			cookies: makeCookies({
				oidc_state: 'csrf-value',
				oidc_intent: 'login',
				oidc_next: '/'
			})
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?error=provider_error'
		});
	});
});
