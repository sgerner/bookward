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

	it('returns a failed OIDC link round-trip back to the originating account form with recovery banner and retry link intact', async () => {
		const layoutThemeData = {
			theme: DEFAULT_THEME,
			mode: DEFAULT_MODE,
			themeCss: null,
			themeColor: getThemeColor(DEFAULT_THEME, 'dark')
		} as const;
		const user = {
			id: 'alice-1',
			profile_id: 'alice-profile',
			username: 'alice',
			has_local_username: true,
			display_name: 'Alice',
			role: 'user' as const,
			must_change_password: true
		};

		// 1. Load and render originating /account?force_password_change=1 page
		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const initialData = (await accountLoad({
			locals: { user },
			url: new URL('https://bookward.test/account?force_password_change=1')
		} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
		const initialHtml = render(AccountPage, {
			props: { data: { ...layoutThemeData, ...initialData }, form: null }
		}).body;
		const hrefMatch = initialHtml.match(/href="(\/auth\/oidc\/start\?intent=link[^"]+)"/);
		expect(hrefMatch).not.toBeNull();
		const startPath = hrefMatch![1]!.replaceAll('&amp;', '&');
		expect(startPath).toBe(
			'/auth/oidc/start?intent=link&profile_id=alice-profile&force_password_change=1'
		);

		// 2. Follow Link SSO identity into /auth/oidc/start, persisting callback cookies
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
				url: new URL(`https://bookward.test${startPath}`),
				locals: { user },
				cookies
			} as never)
		).rejects.toMatchObject({
			status: 302,
			location: 'https://idp.example/authorize?state=s-link'
		});

		// 3. Simulate failed OIDC link callback (identity already linked elsewhere)
		engine.mockRejectedValueOnce(
			new MockEngineError(
				'Already linked',
				409,
				undefined,
				undefined,
				'identity_conflict'
			)
		);
		let callbackRedirect = '';
		try {
			await callbackGet({
				url: new URL('https://bookward.test/auth/oidc/callback?code=c-link&state=s-link'),
				locals: { user },
				cookies
			} as never);
		} catch (redirectErr) {
			callbackRedirect = (redirectErr as { location: string }).location;
		}
		expect(callbackRedirect).toBe('/account?link_error=conflict&force_password_change=1');
		expect(jar.size).toBe(0);

		// 4. Follow redirect back to /account and verify originating form + recovery alert render
		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const returnedData = (await accountLoad({
			locals: { user },
			url: new URL(`https://bookward.test${callbackRedirect}`)
		} as never)) as Omit<AccountRouteData, keyof typeof layoutThemeData>;
		const returnedHtml = render(AccountPage, {
			props: { data: { ...layoutThemeData, ...returnedData }, form: null }
		}).body;

		expect(returnedHtml).toContain('Set a personal password before continuing.');
		expect(returnedHtml).toContain('already linked to another Bookward account');
		expect(returnedHtml).toContain('action="?/changePassword"');
		expect(returnedHtml).toContain(
			'href="/auth/oidc/start?intent=link&amp;profile_id=alice-profile&amp;force_password_change=1"'
		);
	});
});
