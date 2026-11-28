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

export const GET: RequestHandler = async (event) => {
	const { url, cookies } = event;
	const stateCookie = cookies.get('oidc_state');
	const rawIntent = cookies.get('oidc_intent');
	const intent = rawIntent === 'link' || rawIntent === 'enroll' ? rawIntent : 'login';
	const next = intent === 'login' ? safeNext(cookies.get('oidc_next')) : '/';
	const oidcDeleteOptions = oidcCookieDeleteOptions(url);
	cookies.delete('oidc_state', oidcDeleteOptions);
	cookies.delete('oidc_intent', oidcDeleteOptions);
	cookies.delete('oidc_next', oidcDeleteOptions);
	const loginLocation = (error: 'sso' | 'unlinked') => {
		const query = new URLSearchParams({ error });
		if (next !== '/') query.set('next', next);
		return `/login?${query}`;
	};
	const accountErrorLocation = intent === 'enroll' ? '/account?enroll_error=1' : '/account?link_error=1';
	const providerError = url.searchParams.get('error');
	if (providerError) {
		throw redirect(303, intent === 'login' ? loginLocation('sso') : accountErrorLocation);
	}
	const code = url.searchParams.get('code');
	const state = url.searchParams.get('state');
	if (!stateCookie || !code || !state) {
		throw redirect(303, intent === 'login' ? loginLocation('sso') : accountErrorLocation);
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
		if (result.enroll_verified) throw redirect(303, '/account?enroll=1');
		throw redirect(303, loginLocation('sso'));
	} catch (error) {
		if (error && typeof error === 'object' && 'status' in error && 'location' in error) throw error;
		if (intent !== 'login') throw redirect(303, accountErrorLocation);
		if (error instanceof EngineError && error.status === 403) throw redirect(303, loginLocation('unlinked'));
		throw redirect(303, loginLocation('sso'));
	}
};
