import { redirect } from '@sveltejs/kit';
import type { RequestHandler } from './$types';
import { SESSION_COOKIE, sessionCookieOptions } from '#lib/server/cookies.js';
import { engine } from '#lib/server/engine.js';
import {
	accountOidcCallbackErrorLocation,
	accountOidcCallbackExpiredLocation,
	accountOidcCallbackProviderErrorLocation,
	accountOidcCallbackSuccessLocation,
	consumeOidcCallbackCookies,
	loginOidcCallbackErrorLocation,
	loginOidcErrorLocation,
	resolveOidcCallbackIntent
} from '#lib/server/oidc-recovery.js';
import {
	currentClientIp,
	currentClientLabel,
	resolveClientAddress,
	resolveClientLabel,
	withRequestContext
} from '#lib/server/request-context.js';
import { forcedPasswordLocation, safeNext } from '#lib/server/safe-next.js';

type CallbackResult = {
	linked?: boolean;
	enroll_verified?: boolean;
	session_token?: string;
	max_age?: number;
	account?: { must_change_password?: boolean };
};

export const GET: RequestHandler = async (event) => {
	const { url, cookies, locals } = event;
	const hasAuthenticatedSession = Boolean(locals?.user);
	const { stateCookie, rawIntent, rawNext, context } = consumeOidcCallbackCookies({
		cookies,
		url,
		mustChangePassword: locals?.user?.must_change_password
	});
	const intent = resolveOidcCallbackIntent(rawIntent, hasAuthenticatedSession);
	const next = intent === 'login' ? safeNext(rawNext) : '/';

	const providerError = url.searchParams.get('error');
	if (providerError) {
		throw redirect(
			303,
			intent === 'login'
				? loginOidcErrorLocation('sso', next)
				: accountOidcCallbackProviderErrorLocation(intent, context)
		);
	}
	const code = url.searchParams.get('code');
	const state = url.searchParams.get('state');
	if (!stateCookie || !code || !state) {
		throw redirect(
			303,
			intent === 'login'
				? loginOidcErrorLocation('sso', next)
				: accountOidcCallbackExpiredLocation(intent, context)
		);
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
			if (result.account?.must_change_password) {
				throw redirect(303, forcedPasswordLocation(next));
			}
			throw redirect(303, next);
		}
		if (result.linked) {
			throw redirect(303, accountOidcCallbackSuccessLocation('linked', context));
		}
		if (result.enroll_verified) {
			throw redirect(303, accountOidcCallbackSuccessLocation('enroll_verified', context));
		}
		throw redirect(
			303,
			intent === 'login'
				? loginOidcErrorLocation('sso', next)
				: accountOidcCallbackProviderErrorLocation(intent, context)
		);
	} catch (error) {
		if (error && typeof error === 'object' && 'status' in error && 'location' in error) throw error;
		if (intent !== 'login') {
			throw redirect(
				303,
				accountOidcCallbackErrorLocation(intent, error, {
					hasAuthenticatedSession,
					context
				})
			);
		}
		throw redirect(303, loginOidcCallbackErrorLocation(error, next));
	}
};
