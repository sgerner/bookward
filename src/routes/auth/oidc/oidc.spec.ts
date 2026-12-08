import { beforeEach, describe, expect, it, vi } from 'vitest';

const { engine, MockEngineError } = vi.hoisted(() => {
	class HoistedEngineError extends Error {
		constructor(
			message: string,
			readonly status: number,
			readonly retryAfterSeconds?: number | boolean,
			readonly unavailable?: boolean,
			readonly code?: string
		) {
			super(message);
		}
	}
	return {
		engine: vi.fn(),
		MockEngineError: HoistedEngineError
	};
});

vi.mock('#lib/server/engine.js', () => ({
	EngineError: MockEngineError,
	engine
}));

import { GET as startGet } from './start/+server';
import { GET as callbackGet } from './callback/+server';
import { load as accountLoad } from '../../account/+page.server';
import type { PageData as AccountRouteData } from '../../account/$types';
import { render } from 'svelte/server';
import { DEFAULT_MODE, DEFAULT_THEME, getThemeColor } from '#lib/theme.js';
import AccountPage from '../../account/+page.svelte';

describe('OIDC enrollment verification routes', () => {
	beforeEach(() => engine.mockReset());

	it('starts intent=enroll transactions and routes unauthenticated or unlinked errors cleanly', async () => {
		const cookies = {
			set: vi.fn(),
			delete: vi.fn()
		};
		engine.mockResolvedValueOnce({
			authorization_url: 'https://idp.example/authorize?state=s1&prompt=login&max_age=600',
			csrf: 'csrf-token'
		});

		await expect(
			startGet({
				url: new URL('https://bookward.test/auth/oidc/start?intent=enroll&profile_id=sso-profile'),
				cookies
			} as never)
		).rejects.toMatchObject({
			status: 302,
			location: 'https://idp.example/authorize?state=s1&prompt=login&max_age=600'
		});

		expect(engine).toHaveBeenCalledWith('/auth/oidc/start?intent=enroll');
		expect(cookies.set).toHaveBeenCalledWith(
			'oidc_intent',
			'enroll',
			expect.objectContaining({ httpOnly: true, secure: true, sameSite: 'lax', path: '/auth/oidc' })
		);
		expect(cookies.delete).toHaveBeenCalledWith('oidc_next', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/auth/oidc'
		});

		engine.mockRejectedValueOnce(new MockEngineError('Authentication required', 401));
		await expect(
			startGet({
				url: new URL('https://bookward.test/auth/oidc/start?intent=enroll'),
				cookies
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/login?next=%2Faccount' });

		engine.mockRejectedValueOnce(new MockEngineError('No linked SSO identity', 400));
		await expect(
			startGet({
				url: new URL('https://bookward.test/auth/oidc/start?intent=enroll'),
				cookies
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/account?enroll_error=1' });
	});

	it('forwards allowlisted prompt=select_account on login starts, drops other prompts, and routes upstream prompt errors to /login?error=sso', async () => {
		const cookies = {
			get: vi.fn(),
			set: vi.fn(),
			delete: vi.fn()
		};
		engine.mockResolvedValueOnce({
			authorization_url: 'https://idp.example/authorize?state=s-select&prompt=select_account',
			csrf: 'csrf-select'
		});

		await expect(
			startGet({
				url: new URL(
					'https://bookward.test/auth/oidc/start?intent=login&next=%2F&prompt=select_account'
				),
				cookies
			} as never)
		).rejects.toMatchObject({
			status: 302,
			location: 'https://idp.example/authorize?state=s-select&prompt=select_account'
		});
		expect(engine).toHaveBeenLastCalledWith('/auth/oidc/start?intent=login&prompt=select_account');

		for (const rejectedUrl of [
			'https://bookward.test/auth/oidc/start?intent=login&prompt=none',
			'https://bookward.test/auth/oidc/start?intent=login&prompt=consent',
			'https://bookward.test/auth/oidc/start?intent=link&prompt=select_account',
			'https://bookward.test/auth/oidc/start?intent=enroll&prompt=select_account'
		]) {
			const parsed = new URL(rejectedUrl);
			const expectedIntent = parsed.searchParams.get('intent') ?? 'login';
			engine.mockResolvedValueOnce({
				authorization_url: 'https://idp.example/authorize?state=s-filtered',
				csrf: 'csrf-filtered'
			});
			await expect(
				startGet({
					url: parsed,
					cookies
				} as never)
			).rejects.toMatchObject({ status: 302 });
			expect(engine).toHaveBeenLastCalledWith(`/auth/oidc/start?intent=${expectedIntent}`);
		}

		await expect(
			callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?error=account_selection_required'),
				cookies: {
					get: (name: string) =>
						({ oidc_state: 'csrf-select', oidc_intent: 'login', oidc_next: '/account' })[name],
					set: vi.fn(),
					delete: vi.fn()
				}
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/login?error=sso&next=%2Faccount' });
	});

	it('redirects verified enrollment callbacks to /account?enroll=1 and errors to /account?enroll_error=1', async () => {
		const cookieJar = (values: Record<string, string>) => ({
			get: (name: string) => values[name],
			set: vi.fn(),
			delete: vi.fn()
		});

		engine.mockResolvedValueOnce({ enroll_verified: true });
		await expect(
			callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c1&state=s1'),
				cookies: cookieJar({ oidc_state: 'csrf-token', oidc_intent: 'enroll' })
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/account?enroll=1' });

		engine.mockRejectedValueOnce(new MockEngineError('Wrong subject', 403));
		await expect(
			callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c2&state=s2'),
				cookies: cookieJar({ oidc_state: 'csrf-token', oidc_intent: 'enroll' })
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/account?enroll_error=1' });

		await expect(
			callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?error=access_denied'),
				cookies: cookieJar({ oidc_state: 'csrf-token', oidc_intent: 'enroll' })
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/account?enroll_error=1' });
	});

	it('preserves /admin return paths for intent=enroll while rejecting non-admin next targets', async () => {
		const cookies = {
			set: vi.fn(),
			delete: vi.fn()
		};
		engine.mockResolvedValueOnce({
			authorization_url: 'https://idp.example/authorize?state=s-admin&prompt=login&max_age=600',
			csrf: 'csrf-admin'
		});

		await expect(
			startGet({
				url: new URL(
					'https://bookward.test/auth/oidc/start?intent=enroll&profile_id=admin-profile&next=%2Fadmin'
				),
				cookies
			} as never)
		).rejects.toMatchObject({
			status: 302,
			location: 'https://idp.example/authorize?state=s-admin&prompt=login&max_age=600'
		});
		expect(cookies.set).toHaveBeenCalledWith(
			'oidc_next',
			'/admin',
			expect.objectContaining({ httpOnly: true, secure: true, sameSite: 'lax', path: '/auth/oidc' })
		);

		engine.mockRejectedValueOnce(new MockEngineError('Authentication required', 401));
		await expect(
			startGet({
				url: new URL('https://bookward.test/auth/oidc/start?intent=enroll&next=%2Fadmin'),
				cookies
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/login?next=%2Fadmin' });

		engine.mockRejectedValueOnce(new MockEngineError('No linked SSO identity', 400));
		await expect(
			startGet({
				url: new URL('https://bookward.test/auth/oidc/start?intent=enroll&next=%2Fadmin'),
				cookies
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/admin?enroll_error=1' });

		// Unsafe next falls back to /account and deletes oidc_next
		cookies.delete.mockClear();
		engine.mockResolvedValueOnce({
			authorization_url: 'https://idp.example/authorize?state=s-safe&prompt=login&max_age=600',
			csrf: 'csrf-safe'
		});
		await expect(
			startGet({
				url: new URL(
					'https://bookward.test/auth/oidc/start?intent=enroll&next=%2F%2Fevil.example'
				),
				cookies
			} as never)
		).rejects.toMatchObject({ status: 302 });
		expect(cookies.delete).toHaveBeenCalledWith('oidc_next', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/auth/oidc'
		});

		const cookieJar = (values: Record<string, string>) => ({
			get: (name: string) => values[name],
			set: vi.fn(),
			delete: vi.fn()
		});

		engine.mockResolvedValueOnce({ enroll_verified: true });
		await expect(
			callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c-admin&state=s-admin'),
				cookies: cookieJar({
					oidc_state: 'csrf-admin',
					oidc_intent: 'enroll',
					oidc_next: '/admin'
				})
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/admin?enroll=1' });

		engine.mockRejectedValueOnce(new MockEngineError('Wrong subject', 403));
		await expect(
			callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c-bad&state=s-bad'),
				cookies: cookieJar({
					oidc_state: 'csrf-admin',
					oidc_intent: 'enroll',
					oidc_next: '/admin'
				})
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/admin?enroll_error=1' });
	});

	it('returns failed and succeeded OIDC link and enroll round-trips to the isolated forced-password /account form with recovery alerts and next target intact', async () => {
		const { buildAccountOidcStartHref } = await import('#lib/oidc-account-state.js');
		const layoutThemeData = {
			theme: DEFAULT_THEME,
			mode: DEFAULT_MODE,
			themeCss: null,
			themeColor: getThemeColor(DEFAULT_THEME, 'dark')
		} as const;
		const forcedLocalAdmin = {
			id: 'alice-1',
			profile_id: 'alice-profile',
			username: 'alice',
			has_local_username: true,
			display_name: 'Alice',
			role: 'admin' as const,
			must_change_password: true
		};

		// 1. Forced-password link round-trip (preserving next=/admin) -> identity_conflict -> isolated /account with recovery banner + hidden next=/admin
		const linkStartPath = buildAccountOidcStartHref('link', forcedLocalAdmin.profile_id, {
			forcePasswordChange: true,
			next: '/account?next=%2Fadmin'
		});
		const jar = new Map<string, string>();
		const cookies = {
			get: (name: string) => jar.get(name),
			set: vi.fn((name: string, val: string) => {
				jar.set(name, val);
			}),
			delete: vi.fn((name: string) => {
				jar.delete(name);
			})
		};
		engine.mockResolvedValueOnce({
			authorization_url: 'https://idp.example/authorize?state=s-link',
			csrf: 'csrf-link'
		});
		await expect(
			startGet({
				url: new URL(`https://bookward.test${linkStartPath}`),
				locals: { user: forcedLocalAdmin },
				cookies
			} as never)
		).rejects.toMatchObject({
			status: 302,
			location: 'https://idp.example/authorize?state=s-link'
		});

		engine.mockRejectedValueOnce(
			new MockEngineError(
				'Already linked',
				409,
				undefined,
				undefined,
				'identity_conflict'
			)
		);
		let linkCallbackRedirect = '';
		try {
			await callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c-link&state=s-link'),
				locals: { user: forcedLocalAdmin },
				cookies
			} as never);
		} catch (redirectErr) {
			linkCallbackRedirect = (redirectErr as { location: string }).location;
		}
		expect(linkCallbackRedirect).toBe(
			'/account?link_error=conflict&next=%2Fadmin&force_password_change=1'
		);
		expect(jar.size).toBe(0);

		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				recent_auth_verified: true,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const returnedLinkData = (await accountLoad({
			locals: { user: forcedLocalAdmin },
			url: new URL(`https://bookward.test${linkCallbackRedirect}`)
		} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
		const returnedLinkHtml = render(AccountPage, {
			props: { data: { ...layoutThemeData, ...returnedLinkData }, form: null }
		}).body;

		expect(returnedLinkHtml).toContain('Set a personal password before continuing.');
		expect(returnedLinkHtml).toContain('already linked to another Bookward account');
		expect(returnedLinkHtml).toContain('action="?/changePassword"');
		expect(returnedLinkHtml).toContain('name="next" value="/admin"');
		expect(returnedLinkHtml).not.toContain('← Bookward');
		expect(returnedLinkHtml).not.toContain('Single sign-on');
		expect(returnedLinkHtml).not.toContain('Manage accounts');

		// 2. Forced-password enroll round-trip (SSO-backed forced account with next=/admin): failed stale_auth_time + succeeded enroll_verified
		const forcedSsoAdmin = {
			id: 'sso-admin-1',
			profile_id: 'sso-admin-profile',
			username: 'oidc:sso-admin',
			has_local_username: false,
			display_name: 'SSO Admin',
			role: 'admin' as const,
			must_change_password: true
		};
		engine
			.mockResolvedValueOnce({
				password_enabled: false,
				has_local_username: false,
				enrollment_verified: false,
				recent_auth_verified: false,
				oidc_identities: [
					{
						id: 1,
						issuer: 'https://idp.example',
						email: 'sso-admin@example.test',
						created_at: '2026-10-01T00:00:00Z'
					}
				]
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const initialEnrollData = (await accountLoad({
			locals: { user: forcedSsoAdmin },
			url: new URL('https://bookward.test/account?force_password_change=1&next=%2Fadmin')
		} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
		const initialEnrollHtml = render(AccountPage, {
			props: { data: { ...layoutThemeData, ...initialEnrollData }, form: null }
		}).body;
		const enrollHrefMatch = initialEnrollHtml.match(/href="(\/auth\/oidc\/start\?intent=enroll[^"]+)"/);
		expect(enrollHrefMatch).not.toBeNull();
		const enrollStartPath = enrollHrefMatch![1]!.replaceAll('&amp;', '&');
		expect(enrollStartPath).toBe(
			'/auth/oidc/start?intent=enroll&profile_id=sso-admin-profile&force_password_change=1&next=%2Faccount%3Fnext%3D%252Fadmin'
		);

		engine.mockResolvedValueOnce({
			authorization_url: 'https://idp.example/authorize?state=s-enroll-1',
			csrf: 'csrf-enroll-1'
		});
		await expect(
			startGet({
				url: new URL(`https://bookward.test${enrollStartPath}`),
				locals: { user: forcedSsoAdmin },
				cookies
			} as never)
		).rejects.toMatchObject({
			status: 302,
			location: 'https://idp.example/authorize?state=s-enroll-1'
		});

		engine.mockRejectedValueOnce(
			new MockEngineError(
				'Sign in again to confirm single sign-on',
				401,
				undefined,
				undefined,
				'stale_auth_time'
			)
		);
		let failedEnrollRedirect = '';
		try {
			await callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c-e1&state=s-enroll-1'),
				locals: { user: forcedSsoAdmin },
				cookies
			} as never);
		} catch (redirectErr) {
			failedEnrollRedirect = (redirectErr as { location: string }).location;
		}
		expect(failedEnrollRedirect).toBe(
			'/account?enroll_error=stale_auth&next=%2Fadmin&force_password_change=1'
		);

		engine
			.mockResolvedValueOnce({
				password_enabled: false,
				has_local_username: false,
				enrollment_verified: false,
				recent_auth_verified: false,
				oidc_identities: [
					{
						id: 1,
						issuer: 'https://idp.example',
						email: 'sso-admin@example.test',
						created_at: '2026-10-01T00:00:00Z'
					}
				]
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const failedEnrollData = (await accountLoad({
			locals: { user: forcedSsoAdmin },
			url: new URL(`https://bookward.test${failedEnrollRedirect}`)
		} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
		const failedEnrollHtml = render(AccountPage, {
			props: { data: { ...layoutThemeData, ...failedEnrollData }, form: null }
		}).body;
		expect(failedEnrollHtml).toContain('Set a personal password before continuing.');
		expect(failedEnrollHtml).toContain('The SSO provider did not confirm a fresh sign-in');
		expect(failedEnrollHtml).toContain(
			'href="/auth/oidc/start?intent=enroll&amp;profile_id=sso-admin-profile&amp;force_password_change=1&amp;next=%2Faccount%3Fnext%3D%252Fadmin"'
		);
		expect(failedEnrollHtml).not.toContain('← Bookward');

		// Retry enroll and succeed -> /account?enroll=1&next=%2Fadmin&force_password_change=1 with changePassword form unlocked + hidden next=/admin
		engine.mockResolvedValueOnce({
			authorization_url: 'https://idp.example/authorize?state=s-enroll-2',
			csrf: 'csrf-enroll-2'
		});
		await expect(
			startGet({
				url: new URL(`https://bookward.test${enrollStartPath}`),
				locals: { user: forcedSsoAdmin },
				cookies
			} as never)
		).rejects.toMatchObject({ status: 302 });

		engine.mockResolvedValueOnce({ enroll_verified: true });
		let okEnrollRedirect = '';
		try {
			await callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c-e2&state=s-enroll-2'),
				locals: { user: forcedSsoAdmin },
				cookies
			} as never);
		} catch (redirectErr) {
			okEnrollRedirect = (redirectErr as { location: string }).location;
		}
		expect(okEnrollRedirect).toBe('/account?enroll=1&next=%2Fadmin&force_password_change=1');

		engine
			.mockResolvedValueOnce({
				password_enabled: false,
				has_local_username: false,
				enrollment_verified: true,
				recent_auth_verified: true,
				oidc_identities: [
					{
						id: 1,
						issuer: 'https://idp.example',
						email: 'sso-admin@example.test',
						created_at: '2026-10-01T00:00:00Z'
					}
				]
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const okEnrollData = (await accountLoad({
			locals: { user: forcedSsoAdmin },
			url: new URL(`https://bookward.test${okEnrollRedirect}`)
		} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
		const okEnrollHtml = render(AccountPage, {
			props: { data: { ...layoutThemeData, ...okEnrollData }, form: null }
		}).body;
		expect(okEnrollHtml).toContain('Set a personal password before continuing.');
		expect(okEnrollHtml).toContain('Single sign-on confirmed.');
		expect(okEnrollHtml).toContain('action="?/changePassword"');
		expect(okEnrollHtml).toContain('name="next" value="/admin"');
		expect(okEnrollHtml).not.toContain('← Bookward');
	});

	it('recovers expired sessions into forced-password /account across both link and enroll returns (session_required and expired OIDC state)', async () => {
		const { randomUUID } = await import('node:crypto');
		const { actions: loginActions } = await import('../../login/+page.server');
		const { actions: accountActions } = await import('../../account/+page.server');
		const layoutThemeData = {
			theme: DEFAULT_THEME,
			mode: DEFAULT_MODE,
			themeCss: null,
			themeColor: getThemeColor(DEFAULT_THEME, 'dark')
		} as const;

		const makeCookieJar = () => {
			const jar = new Map<string, string>();
			return {
				jar,
				cookies: {
					get: (name: string) => jar.get(name),
					set: vi.fn((name: string, val: string) => {
						jar.set(name, val);
					}),
					delete: vi.fn((name: string) => {
						jar.delete(name);
					})
				}
			};
		};

		const signInWithForcedPassword = async (loginRedirectLocation: string) => {
			const loginUrl = new URL(`https://bookward.test${loginRedirectLocation}`);
			const nextParam = loginUrl.searchParams.get('next') ?? '/';
			const tempCred = randomUUID();
			engine.mockResolvedValueOnce({
				session_token: 'fresh-forced-session',
				max_age: 86400,
				account: { must_change_password: true }
			});
			const loginForm = new FormData();
			loginForm.set('username', 'alice');
			loginForm.set('password', tempCred);
			loginForm.set('next', nextParam);
			let postLoginLocation = '';
			try {
				await loginActions.login({
					request: new Request('https://bookward.test/login?/login', {
						method: 'POST',
						body: loginForm
					}),
					cookies: { set: vi.fn() },
					url: loginUrl,
					getClientAddress: () => '198.51.100.42'
				} as never);
			} catch (err) {
				postLoginLocation = (err as { location: string }).location;
			}
			return postLoginLocation;
		};

		// 1. Link return with expired session (session_required on callback) -> /login?next=... -> forced-password /account -> post-change /admin
		{
			const { jar, cookies } = makeCookieJar();
			engine.mockResolvedValueOnce({
				authorization_url: 'https://idp.example/authorize?state=s-exp-link',
				csrf: 'csrf-exp-link'
			});
			await expect(
				startGet({
					url: new URL(
						'https://bookward.test/auth/oidc/start?intent=link&profile_id=alice-p&force_password_change=1&next=%2Faccount%3Fnext%3D%252Fadmin'
					),
					locals: { user: { must_change_password: true } },
					cookies
				} as never)
			).rejects.toMatchObject({ status: 302 });

			engine.mockRejectedValueOnce(
				new MockEngineError('Authentication required', 401, undefined, undefined, 'session_required')
			);
			let callbackLocation = '';
			try {
				await callbackGet({
					url: new URL('https://bookward.test/auth/oidc/callback?code=c1&state=s-exp-link'),
					locals: {},
					cookies
				} as never);
			} catch (err) {
				callbackLocation = (err as { location: string }).location;
			}
			expect(callbackLocation).toBe(
				'/login?next=%2Faccount%3Fnext%3D%252Fadmin%26force_password_change%3D1'
			);
			expect(jar.size).toBe(0);

			const forcedAccountLocation = await signInWithForcedPassword(callbackLocation);
			expect(forcedAccountLocation).toBe('/account?next=%2Fadmin&force_password_change=1');

			// Complete forced password change and verify redirect to /admin
			engine.mockResolvedValueOnce({ session_token: 'rotated-session', max_age: 86400 });
			const nextPassword = randomUUID();
			const changeForm = new FormData();
			changeForm.set('current_password', randomUUID());
			changeForm.set('new_password', nextPassword);
			changeForm.set('confirm_password', nextPassword);
			changeForm.set('next', '/admin');
			await expect(
				accountActions.changePassword!({
					request: new Request('https://bookward.test/account?/changePassword', {
						method: 'POST',
						body: changeForm
					}),
					cookies: { set: vi.fn() },
					locals: {
						user: {
							id: 'alice-1',
							profile_id: 'alice-p',
							username: 'alice',
							has_local_username: true,
							role: 'admin',
							must_change_password: true
						}
					},
					url: new URL(`https://bookward.test${forcedAccountLocation}`),
					getClientAddress: () => '198.51.100.42'
				} as never)
			).rejects.toMatchObject({ status: 303, location: '/admin' });
		}

		// 2. Link return where BOTH OIDC state and session expired -> /account?link_error=expired -> /login?next=... -> forced-password /account with link_error=expired preserved!
		{
			const { cookies } = makeCookieJar();
			let callbackLocation = '';
			try {
				await callbackGet({
					url: new URL('https://bookward.test/auth/oidc/callback?code=c2&state=s-missing'),
					locals: {},
					cookies: {
						...cookies,
						get: (name: string) => (name === 'oidc_intent' ? 'link' : undefined)
					}
				} as never);
			} catch (err) {
				callbackLocation = (err as { location: string }).location;
			}
			expect(callbackLocation).toBe('/account?link_error=expired');

			const loginBounce = `/login?next=${encodeURIComponent(callbackLocation)}`;
			const forcedAccountLocation = await signInWithForcedPassword(loginBounce);
			expect(forcedAccountLocation).toBe('/account?link_error=expired&force_password_change=1');

			engine
				.mockResolvedValueOnce({
					password_enabled: true,
					has_local_username: true,
					enrollment_verified: false,
					recent_auth_verified: true,
					oidc_identities: []
				})
				.mockResolvedValueOnce({ oidc_enabled: true })
				.mockResolvedValueOnce({ sessions: [] });

			const loaded = (await accountLoad({
				locals: {
					user: {
						id: 'alice-1',
						profile_id: 'alice-p',
						username: 'alice',
						has_local_username: true,
						display_name: 'Alice',
						role: 'user',
						must_change_password: true
					}
				},
				url: new URL(`https://bookward.test${forcedAccountLocation}`)
			} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
			const html = render(AccountPage, {
				props: { data: { ...layoutThemeData, ...loaded }, form: null }
			}).body;
			expect(html).toContain('Set a personal password before continuing.');
			expect(html).toContain('The single sign-on link attempt expired or could not be verified.');
			expect(html).not.toContain('Single sign-on</h2>');
		}

		// 3. Enroll return from /admin with expired session (session_required on callback) -> /login?next=%2Fadmin -> forced-password /account?force_password_change=1&next=%2Fadmin
		{
			const { jar, cookies } = makeCookieJar();
			engine.mockResolvedValueOnce({
				authorization_url: 'https://idp.example/authorize?state=s-exp-admin-enroll',
				csrf: 'csrf-exp-admin-enroll'
			});
			await expect(
				startGet({
					url: new URL(
						'https://bookward.test/auth/oidc/start?intent=enroll&profile_id=admin-p&next=%2Fadmin'
					),
					locals: { user: { must_change_password: false } },
					cookies
				} as never)
			).rejects.toMatchObject({ status: 302 });

			engine.mockRejectedValueOnce(
				new MockEngineError('Authentication required', 401, undefined, undefined, 'session_required')
			);
			let callbackLocation = '';
			try {
				await callbackGet({
					url: new URL('https://bookward.test/auth/oidc/callback?code=c3&state=s-exp-admin-enroll'),
					locals: {},
					cookies
				} as never);
			} catch (err) {
				callbackLocation = (err as { location: string }).location;
			}
			expect(callbackLocation).toBe('/login?next=%2Fadmin');
			expect(jar.size).toBe(0);

			const forcedAccountLocation = await signInWithForcedPassword(callbackLocation);
			expect(forcedAccountLocation).toBe('/account?force_password_change=1&next=%2Fadmin');
		}

		// 4. Enroll return from /account where BOTH OIDC state and session expired -> /account?enroll_error=expired -> /login?next=... -> forced-password /account with enroll_error=expired preserved!
		{
			const { cookies } = makeCookieJar();
			let callbackLocation = '';
			try {
				await callbackGet({
					url: new URL('https://bookward.test/auth/oidc/callback?code=c4&state=s-missing-enroll'),
					locals: {},
					cookies: {
						...cookies,
						get: (name: string) => (name === 'oidc_intent' ? 'enroll' : undefined)
					}
				} as never);
			} catch (err) {
				callbackLocation = (err as { location: string }).location;
			}
			expect(callbackLocation).toBe('/account?enroll_error=expired');

			const loginBounce = `/login?next=${encodeURIComponent(callbackLocation)}`;
			const forcedAccountLocation = await signInWithForcedPassword(loginBounce);
			expect(forcedAccountLocation).toBe('/account?enroll_error=expired&force_password_change=1');

			engine
				.mockResolvedValueOnce({
					password_enabled: true,
					has_local_username: true,
					enrollment_verified: false,
					recent_auth_verified: true,
					oidc_identities: []
				})
				.mockResolvedValueOnce({ oidc_enabled: true })
				.mockResolvedValueOnce({ sessions: [] });

			const loaded = (await accountLoad({
				locals: {
					user: {
						id: 'alice-1',
						profile_id: 'alice-p',
						username: 'alice',
						has_local_username: true,
						display_name: 'Alice',
						role: 'user',
						must_change_password: true
					}
				},
				url: new URL(`https://bookward.test${forcedAccountLocation}`)
			} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
			const html = render(AccountPage, {
				props: { data: { ...layoutThemeData, ...loaded }, form: null }
			}).body;
			expect(html).toContain('Set a personal password before continuing.');
			expect(html).toContain(
				'The single sign-on confirmation expired or could not be verified.'
			);
			expect(html).not.toContain('← Bookward');
		}
	});
});
