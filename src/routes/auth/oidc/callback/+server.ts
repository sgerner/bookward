import { redirect } from '@sveltejs/kit';
import type { RequestHandler } from './$types';
import {
	SESSION_COOKIE,
	oidcCookieDeleteOptions,
	sessionCookieOptions
} from '#lib/server/cookies.js';
import { EngineError, engine } from '#lib/server/engine.js';
import {
	currentClientIp,
	currentClientLabel,
	resolveClientAddress,
	resolveClientLabel,
	withRequestContext
} from '#lib/server/request-context.js';
import { safeNext } from '#lib/server/safe-next.js';

type CallbackResult = { linked?: boolean; enroll_verified?: boolean; session_token?: string; max_age?: number };

function accountCallbackErrorLocation(
	intent: 'link' | 'enroll',
	error: unknown,
	returnPath: '/account' | '/admin' = '/account'
): string {
	const basePath = intent === 'enroll' ? returnPath : '/account';
	const param = intent === 'enroll' ? 'enroll_error' : 'link_error';
	if (error instanceof EngineError) {
		if (error.code === 'session_required') {
			return `/login?next=${encodeURIComponent(basePath)}`;
		}
		if (error.code === 'reauth_required') {
			return '/account?reauth=1';
		}
		if (error.code === 'invalid_state') {
			return `${basePath}?${param}=expired`;
		}
		if (error.code === 'rate_limited' || error.status === 429) {
			return `${basePath}?${param}=rate_limited`;
		}
		if (intent === 'link' && (error.code === 'identity_conflict' || error.status === 409)) {
			return '/account?link_error=conflict';
		}
		if (intent === 'enroll' && error.code === 'identity_mismatch') {
			return `${basePath}?enroll_error=mismatch`;
		}
		if (intent === 'enroll' && error.code === 'stale_auth_time') {
			return `${basePath}?enroll_error=stale_auth`;
		}
		if (intent === 'enroll' && error.code === 'no_linked_identity') {
			return `${basePath}?enroll_error=no_identity`;
		}
		if (
			error.code === 'oidc_provider_unavailable' ||
			error.code === 'oidc_provider_error' ||
			error.code === 'oidc_not_configured' ||
			error.code === 'oidc_misconfigured' ||
			error.code === 'profile_unavailable' ||
			error.status >= 500
		) {
			return `${basePath}?${param}=unavailable`;
		}
		return `${basePath}?${param}=1`;
	}
	return `${basePath}?${param}=unavailable`;
}

export const GET: RequestHandler = async (event) => {
	const { url, cookies } = event;
	const stateCookie = cookies.get('oidc_state');
	const rawIntent = cookies.get('oidc_intent');
	const rawNext = cookies.get('oidc_next');
	const intent = rawIntent === 'link' || rawIntent === 'enroll' ? rawIntent : 'login';
	const next = intent === 'login' ? safeNext(rawNext) : '/';
	const enrollReturnPath: '/account' | '/admin' =
		intent === 'enroll' && rawNext && safeNext(rawNext) === '/admin' ? '/admin' : '/account';
	const oidcDeleteOptions = oidcCookieDeleteOptions(url);
	cookies.delete('oidc_state', oidcDeleteOptions);
	cookies.delete('oidc_intent', oidcDeleteOptions);
	cookies.delete('oidc_next', oidcDeleteOptions);
	const loginLocation = (error: 'sso' | 'unlinked' | 'disabled') => {
		const query = new URLSearchParams({ error });
		if (next !== '/') query.set('next', next);
		return `/login?${query}`;
	};
	const accountGenericErrorLocation =
		intent === 'enroll' ? `${enrollReturnPath}?enroll_error=1` : '/account?link_error=1';
	const accountExpiredLocation =
		intent === 'enroll'
			? `${enrollReturnPath}?enroll_error=expired`
			: '/account?link_error=expired';
	const providerError = url.searchParams.get('error');
	if (providerError) {
		throw redirect(303, intent === 'login' ? loginLocation('sso') : accountGenericErrorLocation);
	}
	const code = url.searchParams.get('code');
	const state = url.searchParams.get('state');
	if (!stateCookie || !code || !state) {
		throw redirect(303, intent === 'login' ? loginLocation('sso') : accountExpiredLocation);
	}
	const clientIp = currentClientIp() ?? resolveClientAddress(event);
	const clientLabel = currentClientLabel() ?? resolveClientLabel(event);
	try {
		const query = new URLSearchParams({ code, state });
		const result = await withRequestContext(
			{
				...(clientIp !== undefined ? { clientIp } : {}),
				...(clientLabel !== undefined ? { clientLabel } : {})
			},
			() =>
				engine<CallbackResult>(`/auth/oidc/callback?${query}`, {
					headers: { 'x-oidc-state': stateCookie }
				})
		);
		if (result.session_token) {
			cookies.set(SESSION_COOKIE, result.session_token, sessionCookieOptions(url, result.max_age));
			throw redirect(303, next);
		}
		if (result.linked) throw redirect(303, '/account?linked=1');
		if (result.enroll_verified) throw redirect(303, `${enrollReturnPath}?enroll=1`);
		throw redirect(303, loginLocation('sso'));
	} catch (error) {
		if (error && typeof error === 'object' && 'status' in error && 'location' in error) throw error;
		if (intent !== 'login') {
			throw redirect(303, accountCallbackErrorLocation(intent, error, enrollReturnPath));
		}
		if (error instanceof EngineError && error.code === 'account_disabled') {
			throw redirect(303, loginLocation('disabled'));
		}
		if (
			error instanceof EngineError &&
			(error.code === 'identity_unlinked' || error.status === 403)
		) {
			throw redirect(303, loginLocation('unlinked'));
		}
		throw redirect(303, loginLocation('sso'));
	}
};
