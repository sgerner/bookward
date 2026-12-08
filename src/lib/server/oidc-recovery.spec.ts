import { describe, expect, it, vi } from 'vitest';
import { EngineError } from '#lib/server/engine.js';
import {
	buildAccountOidcStartHref,
	parseEnrollError,
	parseLinkError,
	resolveEnrollAlert,
	resolveLinkAlert
} from '#lib/oidc-account-state.js';
import {
	OIDC_ACCOUNT_CONTEXT_COOKIE,
	OIDC_INTENT_COOKIE,
	OIDC_NEXT_COOKIE,
	OIDC_STATE_COOKIE,
	accountContextFromStartUrl,
	accountOidcCallbackErrorLocation,
	accountOidcCallbackExpiredLocation,
	accountOidcCallbackProviderErrorLocation,
	accountOidcCallbackSuccessLocation,
	accountOidcStartErrorLocation,
	authenticatedLoginRedirectTarget,
	consumeOidcCallbackCookies,
	hookOidcStartOriginErrorLocation,
	hookOidcStartProfileMismatchLocation,
	persistOidcStartCookies,
	resolveAccountReturnPath,
	resolveOidcCallbackIntent
} from '#lib/server/oidc-recovery.js';

describe('OIDC account state and recovery helpers', () => {
	it('builds account OIDC start links and resolves link/enroll alert states', () => {
		expect(buildAccountOidcStartHref('link', 'alice-profile')).toBe(
			'/auth/oidc/start?intent=link&profile_id=alice-profile'
		);
		expect(
			buildAccountOidcStartHref('link', 'alice-profile', { forcePasswordChange: true })
		).toBe('/auth/oidc/start?intent=link&profile_id=alice-profile&force_password_change=1');
		expect(
			buildAccountOidcStartHref('enroll', 'alice-profile', { forcePasswordChange: false })
		).toBe('/auth/oidc/start?intent=enroll&profile_id=alice-profile');
		expect(buildAccountOidcStartHref('enroll', 'admin-profile', { next: '/admin' })).toBe(
			'/auth/oidc/start?intent=enroll&profile_id=admin-profile&next=%2Fadmin'
		);

		expect(parseLinkError(null)).toBe(false);
		expect(parseLinkError('conflict')).toBe('conflict');
		expect(parseLinkError('unknown')).toBe('1');
		expect(parseEnrollError(null)).toBe(false);
		expect(parseEnrollError('stale_auth')).toBe('stale_auth');
		expect(parseEnrollError('unknown')).toBe('1');

		expect(resolveLinkAlert(false)).toBeNull();
		expect(resolveLinkAlert('rate_limited')?.tone).toBe('warning');
		expect(resolveLinkAlert('conflict')?.message).toContain('already linked');
		expect(resolveEnrollAlert(false)).toBeNull();
		expect(resolveEnrollAlert('mismatch')?.message).toContain('not linked');
	});

	it('resolves all 11 enroll alert branches with exact per-surface messages and tones', () => {
		expect(resolveEnrollAlert(false)).toBeNull();
		expect(resolveEnrollAlert(undefined)).toBeNull();
		expect(resolveEnrollAlert(false, 'admin')).toBeNull();
		expect(resolveEnrollAlert(undefined, 'admin')).toBeNull();

		const sharedCases = [
			{
				code: 'expired',
				tone: 'error',
				message:
					'The single sign-on confirmation expired or could not be verified. Select Confirm with SSO to try again.'
			},
			{
				code: 'rate_limited',
				tone: 'warning',
				message:
					'Too many single sign-on attempts are in progress. Wait a moment before confirming again.'
			},
			{
				code: 'callback_https',
				tone: 'error',
				message:
					'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL or set OIDC_REDIRECT_URI to an https:// URL before confirming with SSO.'
			},
			{
				code: 'issuer_https',
				tone: 'error',
				message:
					'The configured SSO issuer must use HTTPS. Update OIDC_ISSUER to an https:// URL before confirming with SSO.'
			},
			{
				code: 'misconfigured',
				tone: 'error',
				message:
					'Single sign-on is misconfigured on this server. Check your OIDC_* settings before confirming with SSO.'
			},
			{
				code: 'provider_error',
				tone: 'error',
				message:
					'The SSO provider returned an invalid discovery, token, or key response. Verify your OIDC_ISSUER and client credentials before confirming again.'
			},
			{
				code: '1',
				tone: 'error',
				message:
					'Single sign-on could not be confirmed. Complete a fresh sign-in with your connected SSO account and try again.'
			}
		] as const;

		for (const { code, tone, message } of sharedCases) {
			expect(resolveEnrollAlert(code)).toEqual({ tone, message });
			expect(resolveEnrollAlert(code, 'account')).toEqual({ tone, message });
			expect(resolveEnrollAlert(code, 'admin')).toEqual({ tone, message });
		}

		expect(resolveEnrollAlert(true)).toEqual({
			tone: 'error',
			message:
				'Single sign-on could not be confirmed. Complete a fresh sign-in with your connected SSO account and try again.'
		});
		expect(resolveEnrollAlert(true, 'admin')).toEqual({
			tone: 'error',
			message:
				'Single sign-on could not be confirmed. Complete a fresh sign-in with your connected SSO account and try again.'
		});

		const surfaceSpecificCases = [
			{
				code: 'mismatch',
				tone: 'error',
				account:
					'That single sign-on identity is not linked to this account. Confirm using an SSO identity already connected below.',
				admin:
					'That single sign-on identity is not linked to this account. Confirm using your connected SSO account.'
			},
			{
				code: 'no_identity',
				tone: 'error',
				account:
					'Link a single sign-on identity to this account before confirming enrollment with SSO.',
				admin: 'Link a single sign-on identity in Account settings before confirming with SSO.'
			},
			{
				code: 'stale_auth',
				tone: 'error',
				account:
					'The SSO provider did not confirm a fresh sign-in (missing or older authentication time). Sign in again at your provider when prompted.',
				admin:
					'The SSO provider did not confirm a fresh sign-in. Sign in again at your provider when prompted.'
			},
			{
				code: 'unavailable',
				tone: 'error',
				account:
					'Single sign-on confirmation is temporarily unavailable because the provider could not be reached or returned an invalid response. Try again shortly.',
				admin: 'Single sign-on confirmation is temporarily unavailable. Try again shortly.'
			}
		] as const;

		for (const { code, tone, account, admin } of surfaceSpecificCases) {
			expect(resolveEnrollAlert(code)).toEqual({ tone, message: account });
			expect(resolveEnrollAlert(code, 'account')).toEqual({ tone, message: account });
			expect(resolveEnrollAlert(code, 'admin')).toEqual({ tone, message: admin });
		}
	});

	it('resolves safe authenticated /login redirects while preventing /login self-redirect loops', () => {
		expect(authenticatedLoginRedirectTarget(new URL('https://bookward.test/login'))).toBe('/');
		expect(
			authenticatedLoginRedirectTarget(new URL('https://bookward.test/login?next=%2Faccount'))
		).toBe('/account');
		expect(
			authenticatedLoginRedirectTarget(
				new URL('https://bookward.test/login?next=%2Faccount%3Fforce_password_change%3D1')
			)
		).toBe('/account?force_password_change=1');
		expect(
			authenticatedLoginRedirectTarget(new URL('https://bookward.test/login?next=%2Flogin'))
		).toBe('/');
		expect(
			authenticatedLoginRedirectTarget(
				new URL('https://bookward.test/login?next=https%3A%2F%2Fevil.example')
			)
		).toBe('/');
	});

	it('round-trips force_password_change account context across OIDC start and callback cookies', () => {
		const jar = new Map<string, string>();
		const cookies = {
			get: vi.fn((name: string) => jar.get(name)),
			set: vi.fn((name: string, val: string) => {
				jar.set(name, val);
			}),
			delete: vi.fn((name: string) => {
				jar.delete(name);
			})
		};
		const url = new URL('https://bookward.test/auth/oidc/start');

		persistOidcStartCookies({
			cookies,
			url,
			csrf: 'csrf-token',
			intent: 'link',
			next: '/',
			context: { forcePasswordChange: true }
		});
		expect(jar.get(OIDC_STATE_COOKIE)).toBe('csrf-token');
		expect(jar.get(OIDC_INTENT_COOKIE)).toBe('link');
		expect(jar.get(OIDC_ACCOUNT_CONTEXT_COOKIE)).toBe('force_password_change');
		expect(jar.has(OIDC_NEXT_COOKIE)).toBe(false);

		const consumed = consumeOidcCallbackCookies({
			cookies,
			url: new URL('https://bookward.test/auth/oidc/callback')
		});
		expect(consumed).toEqual({
			stateCookie: 'csrf-token',
			rawIntent: 'link',
			rawNext: undefined,
			context: { forcePasswordChange: true }
		});
		expect(jar.size).toBe(0);
	});

	it('recovers authenticated callbacks with missing oidc_intent to link and routes mid-flow account switches to /account?stale_profile=1', () => {
		expect(resolveOidcCallbackIntent(undefined, true)).toBe('link');
		expect(resolveOidcCallbackIntent(undefined, false)).toBe('login');
		expect(resolveOidcCallbackIntent('enroll', true)).toBe('enroll');

		const sessionRequired = new EngineError(
			'Authentication required',
			401,
			undefined,
			undefined,
			'session_required'
		);
		expect(
			accountOidcCallbackErrorLocation('link', sessionRequired, {
				hasAuthenticatedSession: true,
				context: { forcePasswordChange: true }
			})
		).toBe('/account?stale_profile=1&force_password_change=1');

		expect(
			accountOidcCallbackErrorLocation('link', sessionRequired, {
				hasAuthenticatedSession: false,
				context: { forcePasswordChange: true }
			})
		).toBe('/login?next=%2Faccount%3Fforce_password_change%3D1');

		const serviceAuthMismatch = new EngineError(
			'Service token mismatch',
			503,
			undefined,
			true,
			'service_auth_mismatch'
		);
		expect(
			accountOidcCallbackErrorLocation('link', serviceAuthMismatch, {
				hasAuthenticatedSession: true,
				context: { forcePasswordChange: true }
			})
		).toBe('/account?link_error=unavailable&force_password_change=1');

		expect(
			accountOidcStartErrorLocation('link', sessionRequired, { forcePasswordChange: true })
		).toBe('/login?next=%2Faccount%3Fforce_password_change%3D1');
		expect(
			accountOidcCallbackProviderErrorLocation('link', { forcePasswordChange: true })
		).toBe('/account?link_error=1&force_password_change=1');
		expect(accountOidcCallbackExpiredLocation('enroll', { forcePasswordChange: true })).toBe(
			'/account?enroll_error=expired&force_password_change=1'
		);
		expect(accountOidcCallbackSuccessLocation('linked', { forcePasswordChange: true })).toBe(
			'/account?linked=1&force_password_change=1'
		);

		const forcedUrl = new URL(
			'https://bookward.test/auth/oidc/start?intent=link&profile_id=p1&force_password_change=1'
		);
		expect(hookOidcStartOriginErrorLocation(forcedUrl)).toBe(
			'/account?link_error=1&force_password_change=1'
		);
		expect(hookOidcStartProfileMismatchLocation(forcedUrl)).toBe(
			'/account?stale_profile=1&force_password_change=1'
		);

		expect(
			resolveAccountReturnPath('/account?link_error=old&tab=security#account-sso', true)
		).toBe('/account?tab=security&force_password_change=1#account-sso');
		expect(resolveAccountReturnPath('https://evil.example/phish', false)).toBe('/account');
		expect(resolveAccountReturnPath('/admin', false)).toBe('/account');

		const startWithAnchor = new URL(
			'https://bookward.test/auth/oidc/start?intent=link&profile_id=p1&next=%2Faccount%3Flink_error%3Dexpired%23account-sso'
		);
		const anchorCtx = accountContextFromStartUrl(startWithAnchor, true);
		expect(
			accountOidcCallbackErrorLocation(
				'link',
				new EngineError('Already linked', 409, undefined, undefined, 'identity_conflict'),
				{ hasAuthenticatedSession: true, context: anchorCtx }
			)
		).toBe('/account?link_error=conflict&force_password_change=1#account-sso');
	});

	it('preserves /admin enroll return paths while converting mid-flow or active forced-password sessions to /account with next=/admin', async () => {
		const { forcedPasswordLocation, safePostPasswordChangeTarget } = await import(
			'#lib/server/safe-next.js'
		);
		const { accountReturnPathFromUrl } = await import('#lib/server/oidc-recovery.js');

		expect(forcedPasswordLocation('/account?link_error=expired')).toBe(
			'/account?link_error=expired&force_password_change=1'
		);
		expect(forcedPasswordLocation('/account?enroll_error=expired&next=%2Fadmin')).toBe(
			'/account?enroll_error=expired&next=%2Fadmin&force_password_change=1'
		);
		expect(forcedPasswordLocation('/login?next=%2Fadmin')).toBe('/account?force_password_change=1');
		expect(safePostPasswordChangeTarget('/api/recommendations')).toBe('/');
		expect(safePostPasswordChangeTarget('/auth/oidc/start?intent=link')).toBe('/');
		expect(safePostPasswordChangeTarget('/admin')).toBe('/admin');

		const adminEnrollUrl = new URL(
			'https://bookward.test/auth/oidc/start?intent=enroll&profile_id=admin-p&next=%2Fadmin'
		);
		expect(accountReturnPathFromUrl(adminEnrollUrl, false)).toBe('/admin');
		expect(accountReturnPathFromUrl(adminEnrollUrl, true)).toBe(
			'/account?force_password_change=1&next=%2Fadmin'
		);

		const jar = new Map<string, string>();
		const cookies = {
			get: vi.fn((name: string) => jar.get(name)),
			set: vi.fn((name: string, val: string) => {
				jar.set(name, val);
			}),
			delete: vi.fn((name: string) => {
				jar.delete(name);
			})
		};

		persistOidcStartCookies({
			cookies,
			url: adminEnrollUrl,
			csrf: 'admin-csrf',
			intent: 'enroll',
			next: '/',
			context: accountContextFromStartUrl(adminEnrollUrl, false)
		});
		expect(jar.get(OIDC_NEXT_COOKIE)).toBe('/admin');
		expect(jar.has(OIDC_ACCOUNT_CONTEXT_COOKIE)).toBe(false);

		// If the session expired before callback, session_required routes to /login?next=%2Fadmin.
		const expiredAdminConsumed = consumeOidcCallbackCookies({
			cookies: {
				get: (name: string) => jar.get(name),
				delete: vi.fn()
			},
			url: new URL('https://bookward.test/auth/oidc/callback'),
			mustChangePassword: undefined
		});
		expect(expiredAdminConsumed.context).toEqual({
			forcePasswordChange: false,
			enrollTarget: '/admin'
		});
		expect(
			accountOidcCallbackErrorLocation(
				'enroll',
				new EngineError('Authentication required', 401, undefined, undefined, 'session_required'),
				{ hasAuthenticatedSession: false, context: expiredAdminConsumed.context }
			)
		).toBe('/login?next=%2Fadmin');

		// If must_change_password became true mid-flow, callback routes directly to /account with force_password_change=1&next=%2Fadmin.
		const forcedAdminConsumed = consumeOidcCallbackCookies({
			cookies,
			url: new URL('https://bookward.test/auth/oidc/callback'),
			mustChangePassword: true
		});
		expect(forcedAdminConsumed.context).toEqual({
			forcePasswordChange: true,
			returnPath: '/account?force_password_change=1&next=%2Fadmin'
		});
		expect(accountOidcCallbackExpiredLocation('enroll', forcedAdminConsumed.context)).toBe(
			'/account?enroll_error=expired&force_password_change=1&next=%2Fadmin'
		);
		expect(
			accountOidcCallbackSuccessLocation('enroll_verified', forcedAdminConsumed.context)
		).toBe('/account?enroll=1&force_password_change=1&next=%2Fadmin');
	});

	it('maps oidc_misconfigured, oidc_provider_error, and oidc_provider_unavailable to safe recovery codes without leaking raw detail strings', async () => {
		const {
			loginOidcCallbackErrorLocation,
			loginOidcStartErrorLocation,
			parseLoginOidcError,
			resolveLoginOidcAlert
		} = await import('#lib/server/oidc-recovery.js');

		const callbackHttpsErr = new EngineError(
			'The SSO callback URL must use HTTPS',
			500,
			undefined,
			undefined,
			'oidc_misconfigured'
		);
		const issuerHttpsErr = new EngineError(
			'The configured SSO issuer must use HTTPS',
			500,
			undefined,
			undefined,
			'oidc_misconfigured'
		);
		const maxBytesErr = new EngineError(
			'Invalid OIDC maximum response size configuration',
			500,
			undefined,
			undefined,
			'oidc_misconfigured'
		);
		const providerErr = new EngineError(
			'The SSO provider discovery metadata did not match the configured issuer',
			502,
			undefined,
			undefined,
			'oidc_provider_error'
		);
		const unavailErr = new EngineError(
			'The SSO provider could not be reached',
			503,
			undefined,
			undefined,
			'oidc_provider_unavailable'
		);

		expect(loginOidcStartErrorLocation(callbackHttpsErr, '/account')).toBe(
			'/login?error=callback_https&next=%2Faccount'
		);
		expect(loginOidcStartErrorLocation(issuerHttpsErr, '/')).toBe('/login?error=issuer_https');
		expect(loginOidcStartErrorLocation(maxBytesErr, '/')).toBe('/login?error=misconfigured');
		expect(loginOidcStartErrorLocation(providerErr, '/')).toBe('/login?error=provider_error');
		expect(loginOidcStartErrorLocation(unavailErr, '/')).toBe('/login?error=unavailable');

		expect(loginOidcCallbackErrorLocation(callbackHttpsErr, '/')).toBe(
			'/login?error=callback_https'
		);
		expect(loginOidcCallbackErrorLocation(providerErr, '/account')).toBe(
			'/login?error=provider_error&next=%2Faccount'
		);
		expect(loginOidcCallbackErrorLocation(unavailErr, '/')).toBe('/login?error=unavailable');

		expect(accountOidcStartErrorLocation('link', callbackHttpsErr)).toBe(
			'/account?link_error=callback_https'
		);
		expect(accountOidcStartErrorLocation('enroll', issuerHttpsErr, { enrollTarget: '/admin' })).toBe(
			'/admin?enroll_error=issuer_https'
		);
		expect(accountOidcCallbackErrorLocation('link', providerErr)).toBe(
			'/account?link_error=provider_error'
		);
		expect(accountOidcCallbackErrorLocation('enroll', maxBytesErr)).toBe(
			'/account?enroll_error=misconfigured'
		);

		expect(parseLoginOidcError('callback_https')).toBe('callback_https');
		expect(parseLoginOidcError('https://internal-idp.local/error')).toBe('sso');
		expect(resolveLoginOidcAlert('callback_https')?.message).toBe(
			'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL or set OIDC_REDIRECT_URI to an https:// URL, or sign in below with your local password.'
		);
		expect(resolveLinkAlert('callback_https')?.message).toContain('AFTERWORD_PUBLIC_URL');
		expect(resolveEnrollAlert('provider_error')?.message).toContain('OIDC_ISSUER');
	});
});
