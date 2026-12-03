import { redirect } from '@sveltejs/kit';
import type { RequestHandler } from './$types';
import { oidcCookieDeleteOptions, oidcCookieOptions } from '#lib/server/cookies.js';
import { EngineError, engine } from '#lib/server/engine.js';
import { safeNext } from '#lib/server/safe-next.js';

function loginErrorLocation(next: string) {
	const query = new URLSearchParams({ error: 'sso' });
	if (next !== '/') query.set('next', next);
	return `/login?${query}`;
}

function enrollReturnLocation(rawNext: string | null): '/account' | '/admin' {
	if (!rawNext) return '/account';
	return safeNext(rawNext) === '/admin' ? '/admin' : '/account';
}

function accountStartErrorLocation(
	intent: 'link' | 'enroll',
	error: unknown,
	returnPath: '/account' | '/admin' = '/account'
): string {
	const basePath = intent === 'enroll' ? returnPath : '/account';
	const param = intent === 'enroll' ? 'enroll_error' : 'link_error';
	if (error instanceof EngineError) {
		if (error.status === 401) {
			if (intent === 'link' && error.code !== 'session_required') {
				return '/account?reauth=1';
			}
			return `/login?next=${encodeURIComponent(basePath)}`;
		}
		if (error.code === 'rate_limited' || error.status === 429) {
			return `${basePath}?${param}=rate_limited`;
		}
		if (intent === 'enroll' && error.code === 'no_linked_identity') {
			return `${basePath}?enroll_error=no_identity`;
		}
		if (intent === 'enroll' && error.status === 400 && !error.code) {
			return `${basePath}?enroll_error=1`;
		}
	}
	return `${basePath}?${param}=unavailable`;
}

export const GET: RequestHandler = async ({ url, cookies }) => {
	const rawIntent = url.searchParams.get('intent');
	const intent = rawIntent === 'link' || rawIntent === 'enroll' ? rawIntent : 'login';
	const rawNext = url.searchParams.get('next');
	const next = intent === 'login' ? safeNext(rawNext) : '/';
	const enrollReturnPath = intent === 'enroll' ? enrollReturnLocation(rawNext) : '/account';
	let result: { authorization_url: string; csrf: string };
	try {
		result = await engine<{ authorization_url: string; csrf: string }>(`/auth/oidc/start?intent=${intent}`);
	} catch (error) {
		if (intent === 'login') throw redirect(303, loginErrorLocation(next));
		throw redirect(303, accountStartErrorLocation(intent, error, enrollReturnPath));
	}
	let destination: URL;
	try {
		destination = new URL(result.authorization_url);
		if (destination.protocol !== 'https:' && destination.hostname !== 'localhost' && destination.hostname !== '127.0.0.1') {
			throw new Error('The SSO provider returned an insecure authorization URL.');
		}
	} catch {
		if (intent === 'login') throw redirect(303, loginErrorLocation(next));
		throw redirect(
			303,
			intent === 'enroll'
				? `${enrollReturnPath}?enroll_error=unavailable`
				: '/account?link_error=unavailable'
		);
	}
	const cookieOptions = oidcCookieOptions(url);
	cookies.set('oidc_state', result.csrf, cookieOptions);
	cookies.set('oidc_intent', intent, cookieOptions);
	if (intent === 'login') {
		cookies.set('oidc_next', next, cookieOptions);
	} else if (intent === 'enroll' && enrollReturnPath === '/admin') {
		cookies.set('oidc_next', '/admin', cookieOptions);
	} else {
		cookies.delete('oidc_next', oidcCookieDeleteOptions(url));
	}
	throw redirect(302, destination.toString(), { external: true });
};
