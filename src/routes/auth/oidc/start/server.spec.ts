import { beforeEach, describe, expect, it, vi } from 'vitest';

const { engine } = vi.hoisted(() => ({ engine: vi.fn() }));

vi.mock('#lib/server/engine.js', () => ({
	EngineError: class EngineError extends Error {
		constructor(
			message = 'Engine error',
			readonly status = 500,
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

describe('OIDC login start route', () => {
	beforeEach(() => engine.mockReset());

	it('stores a safe return target in a short-lived callback-only cookie', async () => {
		engine.mockResolvedValue({ authorization_url: 'https://auth.example/authorize', csrf: 'csrf-value' });
		const cookies = { set: vi.fn(), delete: vi.fn() };

		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=login&next=%2Faccount%3Ftab%3Dsecurity'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 302, location: 'https://auth.example/authorize' });

		expect(cookies.set).toHaveBeenCalledWith('oidc_next', '/account?tab=security', expect.objectContaining({
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/auth/oidc',
			maxAge: 600,
		}));
	});

	it('omits Secure on OIDC cookies over plain HTTP and matches delete flags on link intent', async () => {
		engine.mockResolvedValue({ authorization_url: 'https://auth.example/authorize', csrf: 'csrf-value' });
		const cookies = { set: vi.fn(), delete: vi.fn() };

		await expect(GET({
			url: new URL('http://192.168.1.50:3000/auth/oidc/start?intent=login&next=%2F'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 302, location: 'https://auth.example/authorize' });

		for (const name of ['oidc_state', 'oidc_intent', 'oidc_next']) {
			expect(cookies.set).toHaveBeenCalledWith(name, expect.any(String), {
				httpOnly: true,
				secure: false,
				sameSite: 'lax',
				path: '/auth/oidc',
				maxAge: 600,
			});
		}

		const linkCookies = { set: vi.fn(), delete: vi.fn() };
		await expect(GET({
			url: new URL('http://192.168.1.50:3000/auth/oidc/start?intent=link'),
			cookies: linkCookies,
		} as never)).rejects.toMatchObject({ status: 302, location: 'https://auth.example/authorize' });
		expect(linkCookies.delete).toHaveBeenCalledWith('oidc_next', {
			httpOnly: true,
			secure: false,
			sameSite: 'lax',
			path: '/auth/oidc',
		});
	});

	it('returns to the login form when the provider returns an unsafe URL', async () => {
		engine.mockResolvedValue({ authorization_url: 'http://auth.example/authorize', csrf: 'csrf-value' });

		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=login&next=%2Faccount'),
			cookies: { set: vi.fn(), delete: vi.fn() },
		} as never)).rejects.toMatchObject({ status: 303, location: '/login?error=sso&next=%2Faccount' });
	});

	it('allows loopback HTTP authorization URLs including IPv6 [::1] with blank OIDC_ALLOWED_HOSTS', async () => {
		const previous = process.env.OIDC_ALLOWED_HOSTS;
		delete process.env.OIDC_ALLOWED_HOSTS;
		try {
			for (const authorizationUrl of [
				'http://localhost:18080/authorize',
				'http://127.0.0.1:18080/authorize',
				'http://[::1]:18080/authorize'
			]) {
				engine.mockResolvedValueOnce({ authorization_url: authorizationUrl, csrf: 'csrf-value' });
				const cookies = { set: vi.fn(), delete: vi.fn() };

				await expect(GET({
					url: new URL('https://bookward.test/auth/oidc/start?intent=login&next=%2Faccount'),
					cookies,
				} as never)).rejects.toMatchObject({ status: 302, location: authorizationUrl });
				expect(cookies.set).toHaveBeenCalledWith('oidc_state', 'csrf-value', expect.any(Object));
			}
		} finally {
			if (previous === undefined) delete process.env.OIDC_ALLOWED_HOSTS;
			else process.env.OIDC_ALLOWED_HOSTS = previous;
		}
	});

	it('allows non-loopback HTTP authorization URLs listed in OIDC_ALLOWED_HOSTS and rejects unallowlisted or malformed URLs', async () => {
		const previous = process.env.OIDC_ALLOWED_HOSTS;
		process.env.OIDC_ALLOWED_HOSTS = '  KEYCLOAK. , [fd00::1] ';
		try {
			const allowlistedUrl = 'http://keycloak:8080/realms/main/protocol/openid-connect/auth';
			engine.mockResolvedValueOnce({ authorization_url: allowlistedUrl, csrf: 'csrf-value' });
			const okCookies = { set: vi.fn(), delete: vi.fn() };

			await expect(GET({
				url: new URL('https://bookward.test/auth/oidc/start?intent=login&next=%2Faccount'),
				cookies: okCookies,
			} as never)).rejects.toMatchObject({ status: 302, location: allowlistedUrl });
			expect(okCookies.set).toHaveBeenCalledWith('oidc_state', 'csrf-value', expect.any(Object));

			const blockedUrls = [
				'http://auth.example/authorize',
				'ftp://localhost/authorize',
				'javascript:alert(1)',
				'https://user:pass@auth.example/authorize',
				'https://auth.example/authorize#frag'
			];
			for (const blockedUrl of blockedUrls) {
				engine.mockResolvedValueOnce({ authorization_url: blockedUrl, csrf: 'csrf-value' });
				const blockedCookies = { set: vi.fn(), delete: vi.fn() };
				await expect(GET({
					url: new URL('https://bookward.test/auth/oidc/start?intent=login&next=%2Faccount'),
					cookies: blockedCookies,
				} as never)).rejects.toMatchObject({ status: 303, location: '/login?error=sso&next=%2Faccount' });
				expect(blockedCookies.set).not.toHaveBeenCalled();
			}
		} finally {
			if (previous === undefined) delete process.env.OIDC_ALLOWED_HOSTS;
			else process.env.OIDC_ALLOWED_HOSTS = previous;
		}
	});

	it('falls back to AFTERWORD_OIDC_ALLOWED_HOSTS when OIDC_ALLOWED_HOSTS is unset', async () => {
		const previous = process.env.OIDC_ALLOWED_HOSTS;
		const previousFallback = process.env.AFTERWORD_OIDC_ALLOWED_HOSTS;
		delete process.env.OIDC_ALLOWED_HOSTS;
		process.env.AFTERWORD_OIDC_ALLOWED_HOSTS = 'keycloak';
		try {
			const allowlistedUrl = 'http://keycloak:8080/realms/main/protocol/openid-connect/auth';
			engine.mockResolvedValueOnce({ authorization_url: allowlistedUrl, csrf: 'csrf-value' });
			await expect(GET({
				url: new URL('https://bookward.test/auth/oidc/start?intent=login&next=%2Faccount'),
				cookies: { set: vi.fn(), delete: vi.fn() },
			} as never)).rejects.toMatchObject({ status: 302, location: allowlistedUrl });
		} finally {
			if (previous === undefined) delete process.env.OIDC_ALLOWED_HOSTS;
			else process.env.OIDC_ALLOWED_HOSTS = previous;
			if (previousFallback === undefined) delete process.env.AFTERWORD_OIDC_ALLOWED_HOSTS;
			else process.env.AFTERWORD_OIDC_ALLOWED_HOSTS = previousFallback;
		}
	});

	it('redirects link and enroll start failures and unsafe URLs to /account via HTTP 303 instead of HTTP 500', async () => {
		const cookies = { set: vi.fn(), delete: vi.fn() };

		engine.mockRejectedValueOnce(new EngineError('The SSO provider could not be reached', 502, undefined, undefined, 'oidc_provider_unavailable'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?link_error=unavailable' });

		engine.mockRejectedValueOnce(new EngineError('Engine unavailable', 503));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?link_error=unavailable' });

		engine.mockRejectedValueOnce(new Error('Unexpected failure'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?link_error=unavailable' });

		engine.mockRejectedValueOnce(new EngineError('Single sign-on is not configured', 404, undefined, undefined, 'oidc_not_configured'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=enroll'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?enroll_error=unavailable' });

		engine.mockRejectedValueOnce(new EngineError('Too many pending SSO sign-ins.', 429, undefined, undefined, 'rate_limited'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?link_error=rate_limited' });

		engine.mockRejectedValueOnce(new EngineError('Sign in again before linking', 401, undefined, undefined, 'reauth_required'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?reauth=1' });

		engine.mockRejectedValueOnce(new EngineError('Authentication required', 401, undefined, undefined, 'session_required'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/login?next=%2Faccount' });

		engine.mockRejectedValueOnce(new EngineError('Link an SSO identity first', 400, undefined, undefined, 'no_linked_identity'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=enroll'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?enroll_error=no_identity' });

		engine.mockResolvedValueOnce({ authorization_url: 'http://auth.example/authorize', csrf: 'csrf-value' });
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?link_error=unavailable' });

		engine.mockResolvedValueOnce({ authorization_url: 'not-a-valid-url', csrf: 'csrf-value' });
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?link_error=unavailable' });

		engine.mockResolvedValueOnce({ authorization_url: 'not-a-valid-url', csrf: 'csrf-value' });
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=enroll'),
			cookies,
		} as never)).rejects.toMatchObject({ status: 303, location: '/account?enroll_error=unavailable' });

		expect(cookies.set).not.toHaveBeenCalled();
	});

	it('persists force_password_change account context in oidc_account_ctx and preserves it across link error redirects', async () => {
		engine.mockResolvedValueOnce({ authorization_url: 'https://auth.example/authorize', csrf: 'csrf-value' });
		const cookies = { get: vi.fn(), set: vi.fn(), delete: vi.fn() };

		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link&profile_id=p1&force_password_change=1'),
			locals: { user: { must_change_password: true } },
			cookies
		} as never)).rejects.toMatchObject({ status: 302, location: 'https://auth.example/authorize' });

		expect(cookies.set).toHaveBeenCalledWith(
			'oidc_account_ctx',
			'force_password_change',
			expect.objectContaining({
				httpOnly: true,
				secure: true,
				sameSite: 'lax',
				path: '/auth/oidc',
				maxAge: 600
			})
		);

		engine.mockRejectedValueOnce(new EngineError('Sign in again before linking', 401, undefined, undefined, 'reauth_required'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link&profile_id=p1&force_password_change=1'),
			locals: { user: { must_change_password: true } },
			cookies: { set: vi.fn(), delete: vi.fn() }
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?reauth=1&force_password_change=1'
		});

		engine.mockRejectedValueOnce(new EngineError('Authentication required', 401, undefined, undefined, 'session_required'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link&profile_id=p1'),
			locals: { user: { must_change_password: true } },
			cookies: { set: vi.fn(), delete: vi.fn() }
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?next=%2Faccount%3Fforce_password_change%3D1'
		});

		engine.mockRejectedValueOnce(new EngineError('Authentication required', 401, undefined, undefined, 'session_required'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=enroll&profile_id=p1&force_password_change=1'),
			locals: {},
			cookies: { set: vi.fn(), delete: vi.fn() }
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?next=%2Faccount%3Fforce_password_change%3D1'
		});

		engine.mockRejectedValueOnce(new EngineError('No linked SSO identity', 400, undefined, undefined, 'no_linked_identity'));
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=enroll&profile_id=p1&force_password_change=1'),
			locals: { user: { must_change_password: true } },
			cookies: { set: vi.fn(), delete: vi.fn() }
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?enroll_error=no_identity&force_password_change=1'
		});
	});

	it('forwards specific OIDC misconfiguration and provider codes on login, link, and enroll start redirects', async () => {
		const cookies = { set: vi.fn(), delete: vi.fn() };

		engine.mockRejectedValueOnce(
			new EngineError('The SSO callback URL must use HTTPS', 500, undefined, undefined, 'oidc_misconfigured')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=login&next=%2Faccount'),
			cookies
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?error=callback_https&next=%2Faccount'
		});

		engine.mockRejectedValueOnce(
			new EngineError('The configured SSO issuer must use HTTPS', 500, undefined, undefined, 'oidc_misconfigured')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=login'),
			cookies
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?error=issuer_https'
		});

		engine.mockRejectedValueOnce(
			new EngineError('The SSO provider returned an invalid discovery document', 502, undefined, undefined, 'oidc_provider_error')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=login'),
			cookies
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?error=provider_error'
		});

		engine.mockRejectedValueOnce(
			new EngineError('The SSO provider could not be reached', 503, undefined, undefined, 'oidc_provider_unavailable')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=login'),
			cookies
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/login?error=unavailable'
		});

		engine.mockRejectedValueOnce(
			new EngineError('The SSO callback URL must use HTTPS', 500, undefined, undefined, 'oidc_misconfigured')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=link'),
			cookies
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?link_error=callback_https'
		});

		engine.mockRejectedValueOnce(
			new EngineError('The SSO provider returned an invalid discovery document', 502, undefined, undefined, 'oidc_provider_error')
		);
		await expect(GET({
			url: new URL('https://bookward.test/auth/oidc/start?intent=enroll'),
			cookies
		} as never)).rejects.toMatchObject({
			status: 303,
			location: '/account?enroll_error=provider_error'
		});
	});
});
