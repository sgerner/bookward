import type { Handle, ServerInit } from '@sveltejs/kit/hooks';
import { error as httpError, redirect } from '@sveltejs/kit';
import {
	ENGINE_UNAVAILABLE_MESSAGE,
	EngineError,
	type EngineUnavailableReason,
	GOODREADS_CSV_LIMIT_MESSAGE,
	OPML_LIMIT_MESSAGE,
	SERVICE_AUTH_MISMATCH_CODE,
	SERVICE_AUTH_MISMATCH_MESSAGE,
	engine,
	isPayloadTooLarge,
	isServiceAuthMismatch,
	validateClientIpConfig
} from '#lib/server/engine.js';
import {
	SESSION_COOKIE,
	sessionCookieDeleteOptions,
	sessionRefreshCookieOptions
} from '#lib/server/cookies.js';
import {
	type EngineVerificationTracker,
	requestFormData,
	resolveClientAddress,
	resolveClientLabel,
	withRequestContext,
	withSessionToken
} from '#lib/server/request-context.js';
import {
	accountReturnPathFromUrl,
	authenticatedLoginRedirectTarget,
	hookOidcStartOriginErrorLocation,
	hookOidcStartProfileMismatchLocation
} from '#lib/server/oidc-recovery.js';
import { forcedPasswordLocation } from '#lib/server/safe-next.js';

const ORIGIN_ERROR_DETAIL = 'Request origin could not be verified';
const AUTH_REQUIRED_DETAIL = 'Authentication required. Sign in again to continue.';
const STALE_PROFILE_DETAIL = 'This page belongs to a different profile. Reload before continuing.';

type SessionLookup =
	| { status: 'authenticated'; user: NonNullable<App.Locals['user']> }
	| { status: 'unauthenticated' }
	| { status: 'unavailable'; reason: EngineUnavailableReason };

function prefersHtmlError(request: Request, path: string): boolean {
	if (path.startsWith('/api/') || request.headers.get('x-sveltekit-action') === 'true') return false;
	const accept = (request.headers.get('accept') || '').toLowerCase();
	const htmlIndex = accept.indexOf('text/html');
	if (htmlIndex === -1) return false;
	const jsonIndex = accept.indexOf('application/json');
	return jsonIndex === -1 || htmlIndex < jsonIndex;
}

export function isPublicApiPath(pathname: string) {
	let decoded: string;
	try {
		decoded = decodeURIComponent(pathname).replaceAll('\\', '/');
	} catch {
		return false;
	}
	if (decoded.split('/').some((segment) => segment === '.' || segment === '..')) return false;
	return decoded === '/api/v1' || decoded.startsWith('/api/v1/');
}

export function isPublicFeedPath(pathname: string) {
	let decoded: string;
	try {
		decoded = decodeURIComponent(pathname).replaceAll('\\', '/');
	} catch {
		return false;
	}
	if (decoded.split('/').some((segment) => segment === '.' || segment === '..')) return false;
	return decoded.startsWith('/feeds/') && decoded.length > '/feeds/'.length;
}

export function isSetupPasswordPath(pathname: string) {
	let decoded: string;
	try {
		decoded = decodeURIComponent(pathname).replaceAll('\\', '/');
	} catch {
		return false;
	}
	if (decoded.split('/').some((segment) => segment === '.' || segment === '..')) return false;
	return decoded.startsWith('/setup-password/') && decoded.length > '/setup-password/'.length;
}

export function withSecurityHeaders(response: Response) {
	response.headers.set('x-content-type-options', 'nosniff');
	response.headers.set('x-frame-options', 'DENY');
	response.headers.set('referrer-policy', 'strict-origin-when-cross-origin');
	response.headers.set('permissions-policy', 'camera=(self), geolocation=(), microphone=()');
	return response;
}

function isAsset(pathname: string) {
	return pathname.startsWith('/_app/') || pathname === '/favicon.ico' || pathname === '/favicon.svg' ||
		pathname.startsWith('/favicon-') || pathname.startsWith('/apple-touch-icon') ||
		pathname.startsWith('/android-chrome-') || pathname === '/site.webmanifest' || pathname === '/robots.txt';
}

function escapeHtml(value: string) {
	return value
		.replaceAll('&', '&amp;')
		.replaceAll('<', '&lt;')
		.replaceAll('>', '&gt;')
		.replaceAll('"', '&quot;')
		.replaceAll("'", '&#39;');
}

function jsonError(status: number, detail: string, code?: string) {
	return withSecurityHeaders(
		new Response(JSON.stringify({ detail, message: detail, ...(code ? { code } : {}) }), {
			status,
			headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
		})
	);
}

function htmlError(status: number, heading: string, detail: string, actionLabel: string, actionHref: string) {
	const safeHeading = escapeHtml(heading);
	const safeDetail = escapeHtml(detail);
	const safeActionLabel = escapeHtml(actionLabel);
	const safeActionHref = escapeHtml(actionHref);
	const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${status} — Bookward</title>
<style>
body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #0f111a; color: #f4f5f8; }
main { max-width: 34rem; min-height: 100dvh; margin: 0 auto; padding: 3rem 1.5rem; box-sizing: border-box; display: grid; align-content: center; gap: 1rem; }
.card { border-radius: 1.25rem; border: 1px solid rgba(255,255,255,0.14); background: rgba(255,255,255,0.05); padding: 1.75rem; }
.badge { display: inline-block; padding: 0.2rem 0.6rem; border-radius: 999px; background: rgba(245,158,11,0.18); color: #fcd34d; font-size: 0.8rem; font-weight: 600; }
h1 { margin: 0.85rem 0 0.5rem; font-size: 1.5rem; }
p { margin: 0 0 1.25rem; line-height: 1.6; color: #cbd5e1; }
a.btn { display: inline-flex; align-items: center; justify-content: center; min-height: 2.75rem; padding: 0 1.1rem; border-radius: 0.75rem; background: #7169f5; color: #ffffff; font-weight: 600; text-decoration: none; }
</style>
</head>
<body>
<main id="main-content" tabindex="-1">
<div class="card" role="alert">
<span class="badge">${status}</span>
<h1>${safeHeading}</h1>
<p>${safeDetail}</p>
<a class="btn" href="${safeActionHref}">${safeActionLabel}</a>
</div>
</main>
</body>
</html>`;
	return withSecurityHeaders(
		new Response(html, {
			status,
			headers: { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' }
		})
	);
}

function isUnhydratedFormPost(request: Request, path: string) {
	if (path.startsWith('/api/')) return false;
	if (request.headers.get('x-sveltekit-action') === 'true') return false;
	const contentType = (request.headers.get('content-type') || '').toLowerCase();
	if (contentType.includes('application/json')) return false;
	const accept = (request.headers.get('accept') || '').toLowerCase();
	return accept.includes('text/html') && !accept.startsWith('application/json');
}

/**
 * Enhanced SvelteKit form actions (`x-sveltekit-action: true`) outside `/auth/*`
 * intentionally receive a JSON 401 (`{ detail, message }`) instead of an HTML
 * 303 redirect to `/login` when the session is missing or expired. That lets
 * `use:enhance` / `fetch` surface an explicit authentication error rather than
 * following a cross-route login HTML response, while native unhydrated form
 * posts and `/auth/logout` continue to redirect with HTTP 303.
 */
function wantsJsonAuthError(request: Request, path: string) {
	return path.startsWith('/api/') || (request.headers.get('x-sveltekit-action') === 'true' && !path.startsWith('/auth/'));
}

function unauthenticatedWithoutSessionResponse(
	event: Parameters<Handle>[0]['event'],
	path: string,
	sessionBoundOidcStart = false
): Response {
	// Enhanced SvelteKit actions outside `/auth/*` get JSON 401; native form posts redirect.
	if (wantsJsonAuthError(event.request, path)) return jsonError(401, AUTH_REQUIRED_DETAIL);
	if (path === '/auth/logout') throw redirect(303, '/login?manual=1');
	const next = sessionBoundOidcStart
		? accountReturnPathFromUrl(event.url)
		: `${event.url.pathname}${event.url.search}`;
	throw redirect(303, `/login?next=${encodeURIComponent(next)}`);
}

function unavailableDetail(reason?: EngineUnavailableReason): string {
	return reason === SERVICE_AUTH_MISMATCH_CODE
		? SERVICE_AUTH_MISMATCH_MESSAGE
		: ENGINE_UNAVAILABLE_MESSAGE;
}

function unavailableJsonError(reason?: EngineUnavailableReason): Response {
	return jsonError(
		503,
		unavailableDetail(reason),
		reason === SERVICE_AUTH_MISMATCH_CODE ? SERVICE_AUTH_MISMATCH_CODE : undefined
	);
}

async function sessionUser(token: string): Promise<SessionLookup> {
	return withRequestContext(
		{
			sessionToken: undefined,
			expectedProfileId: undefined,
			verification: undefined
		},
		async () => {
			try {
				const user = await engine<NonNullable<App.Locals['user']>>('/auth/me', {
					headers: { 'x-bookward-session': token }
				});
				return { status: 'authenticated', user };
			} catch (error) {
				if (error instanceof EngineError && error.status === 401) {
					return { status: 'unauthenticated' };
				}
				return {
					status: 'unavailable',
					reason: isServiceAuthMismatch(error) ? SERVICE_AUTH_MISMATCH_CODE : 'unreachable'
				};
			}
		}
	);
}

function shouldBypassSessionPreflight(path: string, mutation: boolean): boolean {
	if (path.startsWith('/api/') && !isPublicApiPath(path)) return true;
	if (path === '/' && mutation) return true;
	return false;
}

type CookieSetter = Parameters<Handle>[0]['event']['cookies']['set'];
type CookieDeleter = Parameters<Handle>[0]['event']['cookies']['delete'];

function applySessionCookieRefresh(
	event: Parameters<Handle>[0]['event'],
	session: string,
	initialSet: CookieSetter,
	response?: Response
): void {
	if (
		response?.headers
			.getSetCookie?.()
			.some((header) => header.startsWith(`${SESSION_COOKIE}=`))
	) {
		return;
	}
	const options = sessionRefreshCookieOptions(event.url);
	if (event.cookies.set === initialSet) {
		event.cookies.set(SESSION_COOKIE, session, options);
		return;
	}
	initialSet.call(event.cookies, SESSION_COOKIE, session, options);
	if (response && typeof event.cookies.serialize === 'function') {
		response.headers.append('set-cookie', event.cookies.serialize(SESSION_COOKIE, session, options));
	}
}

function unauthenticatedResponse(
	event: Parameters<Handle>[0]['event'],
	path: string,
	initialSet?: CookieSetter,
	initialDelete?: CookieDeleter
): Response {
	const deleteOptions = sessionCookieDeleteOptions(event.url);
	if (!initialSet || event.cookies.set === initialSet) {
		(initialDelete ?? event.cookies.delete).call(event.cookies, SESSION_COOKIE, deleteOptions);
	} else {
		initialSet.call(event.cookies, SESSION_COOKIE, '', { ...deleteOptions, maxAge: 0 });
	}
	// Enhanced SvelteKit actions outside `/auth/*` get JSON 401; native form posts redirect.
	if (wantsJsonAuthError(event.request, path)) {
		const res = jsonError(401, AUTH_REQUIRED_DETAIL);
		if (typeof event.cookies.serialize === 'function') {
			res.headers.append(
				'set-cookie',
				event.cookies.serialize(SESSION_COOKIE, '', { ...deleteOptions, maxAge: 0 })
			);
		}
		return res;
	}
	if (path === '/auth/logout') throw redirect(303, '/login?manual=1');
	throw redirect(303, `/login?next=${encodeURIComponent(`${event.url.pathname}${event.url.search}`)}`);
}

function profileMismatchResponse(request: Request, path: string, mutation: boolean): Response {
	if (mutation && isUnhydratedFormPost(request, path)) {
		return htmlError(409, 'Profile changed', STALE_PROFILE_DETAIL, 'Reload Bookward', '/');
	}
	return jsonError(409, STALE_PROFILE_DETAIL);
}

function payloadTooLargeResponse(
	event: Parameters<Handle>[0]['event'],
	path: string
): Response {
	const limitMessage = event.url.searchParams.has('/importOpml')
		? OPML_LIMIT_MESSAGE
		: GOODREADS_CSV_LIMIT_MESSAGE;
	if (prefersHtmlError(event.request, path)) {
		throw httpError(413, limitMessage);
	}
	return jsonError(413, limitMessage);
}

async function submittedProfile(request: Request): Promise<string> {
	const contentType = request.headers.get('content-type') || '';
	const isFormBody =
		contentType.includes('multipart/form-data') ||
		contentType.includes('application/x-www-form-urlencoded');
	const header = request.headers.get('x-bookward-profile');
	if (header) {
		if (isFormBody) {
			void requestFormData(request).catch(() => undefined);
		}
		return header;
	}
	const requestUrl = new URL(request.url);
	if (requestUrl.pathname === '/auth/oidc/start') return requestUrl.searchParams.get('profile_id') || '';
	try {
		if (isFormBody) {
			const form = await requestFormData(request);
			return String(form.get('__profile_id') || '');
		}
		if (contentType.includes('application/json')) {
			const body = await request.clone().json() as { expected_profile_id?: unknown };
			return typeof body.expected_profile_id === 'string' ? body.expected_profile_id : '';
		}
	} catch (cause) {
		if (isPayloadTooLarge(cause)) throw cause;
		return '';
	}
	return '';
}

export const init: ServerInit = () => {
	validateClientIpConfig(process.env, { warn: console.warn });
};

export const handle: Handle = async ({ event, resolve }) => {
	const path = event.url.pathname;
	if (isAsset(path)) return withSecurityHeaders(await resolve(event));

	const clientIp = resolveClientAddress(event);
	const clientLabel = resolveClientLabel(event);
	return withRequestContext({ clientIp, clientLabel }, async () => {
		const session = event.cookies.get(SESSION_COOKIE);

		if (isPublicApiPath(path)) return withSecurityHeaders(await resolve(event));
		if (isPublicFeedPath(path)) {
			const response = withSecurityHeaders(await resolve(event));
			response.headers.set('referrer-policy', 'no-referrer');
			return response;
		}
		const mutation = !['GET', 'HEAD', 'OPTIONS'].includes(event.request.method);
		if (mutation) {
			const origin = event.request.headers.get('origin');
			const referrer = event.request.headers.get('referer');
			const fetchSite = event.request.headers.get('sec-fetch-site');
			let sameOriginReferrer = false;
			try { sameOriginReferrer = Boolean(referrer) && new URL(referrer!).origin === event.url.origin; } catch { /* Reject malformed referrers. */ }
			if ((origin && origin !== event.url.origin) ||
				(!origin && !sameOriginReferrer && fetchSite !== 'same-origin')) {
				return jsonError(403, ORIGIN_ERROR_DETAIL);
			}
		}
		const oidcIntent = path === '/auth/oidc/start' ? event.url.searchParams.get('intent') : null;
		const sessionBoundOidcStart = oidcIntent === 'link' || oidcIntent === 'enroll';
		if (session && sessionBoundOidcStart) {
			const origin = event.request.headers.get('origin');
			const fetchSite = event.request.headers.get('sec-fetch-site');
			if ((origin && origin !== event.url.origin) || (!origin && fetchSite !== 'same-origin')) {
				if (oidcIntent === 'link') {
					throw redirect(303, hookOidcStartOriginErrorLocation(event.url));
				}
				return withSecurityHeaders(new Response(ORIGIN_ERROR_DETAIL, { status: 403 }));
			}
		}

		if (isSetupPasswordPath(path)) {
			if (session) {
				const lookup = await sessionUser(session);
				if (lookup.status === 'authenticated') {
					event.locals.user = lookup.user;
				}
			}
			const response = withSecurityHeaders(await resolve(event));
			response.headers.set('cache-control', 'no-store');
			response.headers.set('referrer-policy', 'no-referrer');
			return response;
		}

		if (path === '/auth/oidc/start' && oidcIntent === 'login') {
			return withSecurityHeaders(await resolve(event));
		}

		const callback = path === '/auth/oidc/callback';
		if (path === '/login' && session) {
			const lookup = await sessionUser(session);
			if (lookup.status === 'authenticated') {
				const loginNext = authenticatedLoginRedirectTarget(event.url);
				if (lookup.user.must_change_password) {
					throw redirect(303, forcedPasswordLocation(loginNext));
				}
				throw redirect(303, loginNext);
			}
			if (lookup.status === 'unauthenticated') {
				event.cookies.delete(SESSION_COOKIE, sessionCookieDeleteOptions(event.url));
			} else {
				event.locals.engineUnavailable = true;
				event.locals.engineUnavailableReason = lookup.reason;
			}
			const response = await resolve(event);
			if (event.locals.engineUnavailable) response.headers.set('cache-control', 'private, no-store');
			return withSecurityHeaders(response);
		}

		if (!session && path !== '/login' && !callback) {
			return unauthenticatedWithoutSessionResponse(event, path, sessionBoundOidcStart);
		}

		if (!session) return withSecurityHeaders(await resolve(event));

		if (shouldBypassSessionPreflight(path, mutation)) {
			const boundProfile = event.request.headers.has('x-bookward-profile') || mutation;
			let expected = '';
			if (boundProfile) {
				try {
					expected = await submittedProfile(event.request);
				} catch (cause) {
					if (isPayloadTooLarge(cause)) {
						const lookup = await sessionUser(session);
						if (lookup.status === 'unauthenticated') return unauthenticatedResponse(event, path);
						if (lookup.status === 'unavailable') return unavailableJsonError(lookup.reason);
						return payloadTooLargeResponse(event, path);
					}
					throw cause;
				}
				if (!expected) {
					const lookup = await sessionUser(session);
					if (lookup.status === 'unauthenticated') return unauthenticatedResponse(event, path);
					if (lookup.status === 'unavailable') return unavailableJsonError(lookup.reason);
					return profileMismatchResponse(event.request, path, mutation);
				}
			}

			const initialCookiesSet = event.cookies.set;
			const initialCookiesDelete = event.cookies.delete;
			const verification: EngineVerificationTracker = { outcome: 'not_called' };
			let response: Response | undefined;
			let thrown: unknown;
			let didThrow = false;
			await withRequestContext(
				{
					sessionToken: session,
					clientIp,
					clientLabel,
					expectedProfileId: boundProfile ? expected : undefined,
					verification
				},
				async () => {
					try {
						response = await resolve(event);
					} catch (error) {
						didThrow = true;
						thrown = error;
					}
				}
			);

			if (verification.outcome === 'unauthenticated') {
				return unauthenticatedResponse(event, path, initialCookiesSet, initialCookiesDelete);
			}
			if (verification.outcome === 'profile_mismatch') {
				return profileMismatchResponse(event.request, path, mutation);
			}
			if (verification.outcome === 'must_change_password') {
				throw redirect(303, '/account?force_password_change=1');
			}
			if (verification.outcome === 'unavailable') {
				return unavailableJsonError(verification.unavailableReason);
			}
			if (verification.outcome === 'not_called') {
				const lookup = await sessionUser(session);
				if (lookup.status === 'unauthenticated') {
					return unauthenticatedResponse(event, path, initialCookiesSet, initialCookiesDelete);
				}
				if (lookup.status === 'unavailable') return unavailableJsonError(lookup.reason);
				if (boundProfile && expected !== lookup.user.profile_id) {
					return profileMismatchResponse(event.request, path, mutation);
				}
				event.locals.user = lookup.user;
				if (lookup.user.must_change_password) {
					throw redirect(303, '/account?force_password_change=1');
				}
			}

			applySessionCookieRefresh(event, session, initialCookiesSet, didThrow ? undefined : response);
			if (didThrow) throw thrown;
			response!.headers.set('cache-control', 'private, no-store');
			return withSecurityHeaders(response!);
		}

		const lookup = await sessionUser(session);
		if (lookup.status === 'unauthenticated') {
			if (callback || sessionBoundOidcStart) {
				event.cookies.delete(SESSION_COOKIE, sessionCookieDeleteOptions(event.url));
				if (callback) return withSecurityHeaders(await resolve(event));
				return unauthenticatedWithoutSessionResponse(event, path, true);
			}
			return unauthenticatedResponse(event, path);
		}
		if (lookup.status === 'unavailable') {
			if (path.startsWith('/api/') || mutation) {
				if (path === '/auth/logout') {
					event.cookies.delete(SESSION_COOKIE, sessionCookieDeleteOptions(event.url));
					throw redirect(303, '/login?manual=1');
				}
				return unavailableJsonError(lookup.reason);
			}
			if (sessionBoundOidcStart) {
				return withSecurityHeaders(
					new Response(unavailableDetail(lookup.reason), {
						status: 503,
						headers: { 'cache-control': 'no-store' }
					})
				);
			}
			event.locals.engineUnavailable = true;
			event.locals.engineUnavailableReason = lookup.reason;
			const response = await withSessionToken(session, () => resolve(event), clientIp, clientLabel);
			response.headers.set('cache-control', 'private, no-store');
			return withSecurityHeaders(response);
		}
		const user = lookup.user;
		const boundProfile = event.request.headers.has('x-bookward-profile') || mutation || sessionBoundOidcStart;
		if (boundProfile) {
			let expected = '';
			try {
				expected = await submittedProfile(event.request);
			} catch (cause) {
				if (isPayloadTooLarge(cause)) {
					return payloadTooLargeResponse(event, path);
				}
				throw cause;
			}
			if (!expected || expected !== user.profile_id) {
				if (oidcIntent === 'link') {
					throw redirect(
						303,
						hookOidcStartProfileMismatchLocation(event.url, user.must_change_password)
					);
				}
				return profileMismatchResponse(event.request, path, mutation);
			}
		}
		event.locals.user = user;
		if (user.must_change_password && path !== '/account' && !path.startsWith('/auth/')) {
			throw redirect(
				303,
				forcedPasswordLocation(mutation ? path : `${event.url.pathname}${event.url.search}`)
			);
		}
		event.cookies.set(SESSION_COOKIE, session, sessionRefreshCookieOptions(event.url));
		const response = await withSessionToken(session, () => resolve(event), clientIp, clientLabel);
		response.headers.set('cache-control', 'private, no-store');
		return withSecurityHeaders(response);
	});
};
