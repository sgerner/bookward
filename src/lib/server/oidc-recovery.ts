import type { Cookies } from '@sveltejs/kit';
import type { LoginOidcErrorCode, OidcInfrastructureErrorCode } from '#lib/oidc-account-state.js';
import { oidcCookieDeleteOptions, oidcCookieOptions } from '#lib/server/cookies.js';
import { EngineError } from '#lib/server/engine.js';
import { safeNext } from '#lib/server/safe-next.js';

export {
	parseEnrollError,
	parseLinkError,
	parseLoginOidcError,
	resolveLoginOidcAlert,
	type EnrollErrorCode,
	type LinkErrorCode,
	type LoginOidcErrorCode,
	type OidcInfrastructureErrorCode
} from '#lib/oidc-account-state.js';

export const OIDC_STATE_COOKIE = 'oidc_state';
export const OIDC_INTENT_COOKIE = 'oidc_intent';
export const OIDC_NEXT_COOKIE = 'oidc_next';
export const OIDC_ACCOUNT_CONTEXT_COOKIE = 'oidc_account_ctx';

const FORCE_PASSWORD_CHANGE_CONTEXT = 'force_password_change';
const TRANSIENT_ACCOUNT_OIDC_PARAMS = [
	'linked',
	'link_error',
	'enroll',
	'enroll_error',
	'reauth',
	'stale_profile'
] as const;

export type AccountOriginContext = {
	forcePasswordChange?: boolean;
	returnPath?: string;
	enrollTarget?: '/admin';
};

export type OidcIntent = 'login' | 'link' | 'enroll';
export type AccountOidcIntent = 'link' | 'enroll';

export function hasForcePasswordChangeContext(
	url: Pick<URL, 'searchParams'>,
	mustChangePassword?: boolean
): boolean {
	return url.searchParams.get('force_password_change') === '1' || Boolean(mustChangePassword);
}

export function resolveAccountReturnPath(
	rawReturnPath?: string | null,
	forcePasswordChange?: boolean
): string {
	const base = 'https://bookward.invalid';
	const candidate = rawReturnPath ? safeNext(rawReturnPath) : '/account';
	let target = new URL(candidate, base);
	if (target.origin !== base || target.pathname !== '/account') {
		target = new URL('/account', base);
	}
	for (const key of TRANSIENT_ACCOUNT_OIDC_PARAMS) {
		target.searchParams.delete(key);
	}
	if (forcePasswordChange) {
		target.searchParams.set('force_password_change', '1');
	}
	return `${target.pathname}${target.search}${target.hash}`;
}

export function accountContextFromStartUrl(
	url: Pick<URL, 'searchParams'>,
	mustChangePassword?: boolean
): AccountOriginContext {
	const forcePasswordChange = hasForcePasswordChangeContext(url, mustChangePassword);
	const rawNext = url.searchParams.get('next');
	const isAdminEnroll =
		url.searchParams.get('intent') === 'enroll' && Boolean(rawNext) && safeNext(rawNext) === '/admin';
	if (isAdminEnroll) {
		if (forcePasswordChange) {
			return {
				forcePasswordChange: true,
				returnPath: '/account?force_password_change=1&next=%2Fadmin'
			};
		}
		return {
			forcePasswordChange: false,
			enrollTarget: '/admin'
		};
	}
	const returnPath = rawNext ? resolveAccountReturnPath(rawNext, forcePasswordChange) : undefined;
	return {
		forcePasswordChange:
			forcePasswordChange ||
			(returnPath
				? new URL(returnPath, 'https://bookward.invalid').searchParams.get(
						'force_password_change'
					) === '1'
				: false),
		...(returnPath && returnPath !== '/account' && returnPath !== '/account?force_password_change=1'
			? { returnPath }
			: {})
	};
}

export function accountLocationWithContext(
	params: Record<string, string> = {},
	context: AccountOriginContext = {}
): string {
	const base = 'https://bookward.invalid';
	const target = new URL(
		resolveAccountReturnPath(context.returnPath, context.forcePasswordChange),
		base
	);
	const query = new URLSearchParams(params);
	for (const [key, value] of target.searchParams.entries()) {
		if (!query.has(key)) {
			query.set(key, value);
		}
	}
	const search = query.toString();
	return `${target.pathname}${search ? `?${search}` : ''}${target.hash}`;
}

function targetLocationWithContext(
	intent: AccountOidcIntent,
	params: Record<string, string> = {},
	context: AccountOriginContext = {}
): string {
	if (intent === 'enroll' && context.enrollTarget === '/admin' && !context.forcePasswordChange) {
		const query = new URLSearchParams(params);
		const search = query.toString();
		return `/admin${search ? `?${search}` : ''}`;
	}
	return accountLocationWithContext(params, context);
}

export function accountReturnPathFromUrl(
	url: Pick<URL, 'searchParams'>,
	mustChangePassword?: boolean
): string {
	const context = accountContextFromStartUrl(url, mustChangePassword);
	if (context.enrollTarget === '/admin' && !context.forcePasswordChange) {
		return '/admin';
	}
	return accountLocationWithContext({}, context);
}

export function loginLocationForAccountReturn(
	context: AccountOriginContext = {},
	intent: AccountOidcIntent = 'link'
): string {
	const next =
		intent === 'enroll' && context.enrollTarget === '/admin' && !context.forcePasswordChange
			? '/admin'
			: accountLocationWithContext({}, context);
	return `/login?next=${encodeURIComponent(next)}`;
}

export function authenticatedLoginRedirectTarget(url: Pick<URL, 'searchParams'>): string {
	const next = safeNext(url.searchParams.get('next'));
	if (next === '/login' || next.startsWith('/login?') || next.startsWith('/login/')) {
		return '/';
	}
	return next;
}

export function hookOidcStartOriginErrorLocation(url: Pick<URL, 'searchParams'>): string {
	return accountLocationWithContext({ link_error: '1' }, accountContextFromStartUrl(url));
}

export function hookOidcStartProfileMismatchLocation(
	url: Pick<URL, 'searchParams'>,
	mustChangePassword?: boolean
): string {
	return accountLocationWithContext(
		{ stale_profile: '1' },
		accountContextFromStartUrl(url, mustChangePassword)
	);
}

export function classifyOidcInfrastructureError(
	error: unknown
): OidcInfrastructureErrorCode | null {
	if (!(error instanceof EngineError)) {
		return 'unavailable';
	}
	if (error.code === 'oidc_misconfigured') {
		if (error.message === 'The SSO callback URL must use HTTPS') {
			return 'callback_https';
		}
		if (error.message === 'The configured SSO issuer must use HTTPS') {
			return 'issuer_https';
		}
		return 'misconfigured';
	}
	if (error.code === 'oidc_provider_error') {
		return 'provider_error';
	}
	if (
		error.code === 'oidc_provider_unavailable' ||
		error.code === 'profile_unavailable' ||
		error.code === 'service_auth_mismatch' ||
		error.unavailable ||
		error.status >= 500
	) {
		return 'unavailable';
	}
	return null;
}

export function loginOidcErrorLocation(error: LoginOidcErrorCode, next: string): string {
	const query = new URLSearchParams({ error });
	if (next !== '/') query.set('next', next);
	return `/login?${query}`;
}

export function loginOidcStartErrorLocation(error: unknown, next: string): string {
	if (error instanceof EngineError && (error.code === 'rate_limited' || error.status === 429)) {
		return loginOidcErrorLocation('rate_limited', next);
	}
	const infra = classifyOidcInfrastructureError(error);
	if (infra) {
		return loginOidcErrorLocation(infra, next);
	}
	return loginOidcErrorLocation('sso', next);
}

export function accountOidcStartErrorLocation(
	intent: AccountOidcIntent,
	error: unknown,
	context: AccountOriginContext = {}
): string {
	const param = intent === 'enroll' ? 'enroll_error' : 'link_error';
	if (error instanceof EngineError) {
		if (error.status === 401) {
			if (intent === 'link' && error.code !== 'session_required') {
				return accountLocationWithContext({ reauth: '1' }, context);
			}
			return loginLocationForAccountReturn(context, intent);
		}
		if (error.code === 'rate_limited' || error.status === 429) {
			return targetLocationWithContext(intent, { [param]: 'rate_limited' }, context);
		}
		if (intent === 'enroll' && error.code === 'no_linked_identity') {
			return targetLocationWithContext(intent, { enroll_error: 'no_identity' }, context);
		}
		if (intent === 'enroll' && error.status === 400 && !error.code) {
			return targetLocationWithContext(intent, { enroll_error: '1' }, context);
		}
		const infra = classifyOidcInfrastructureError(error);
		if (infra) {
			return targetLocationWithContext(intent, { [param]: infra }, context);
		}
	}
	return targetLocationWithContext(intent, { [param]: 'unavailable' }, context);
}

export function persistOidcStartCookies(params: {
	cookies: Pick<Cookies, 'set' | 'delete'> & Partial<Pick<Cookies, 'get'>>;
	url: Pick<URL, 'protocol'>;
	csrf: string;
	intent: OidcIntent;
	next: string;
	context?: AccountOriginContext;
}): void {
	const { cookies, url, csrf, intent, next, context } = params;
	const cookieOptions = oidcCookieOptions(url);
	const deleteOptions = oidcCookieDeleteOptions(url);
	const existingContext = cookies.get?.(OIDC_ACCOUNT_CONTEXT_COOKIE);
	cookies.set(OIDC_STATE_COOKIE, csrf, cookieOptions);
	cookies.set(OIDC_INTENT_COOKIE, intent, cookieOptions);
	if (intent === 'login') {
		cookies.set(OIDC_NEXT_COOKIE, next, cookieOptions);
		if (existingContext) {
			cookies.delete(OIDC_ACCOUNT_CONTEXT_COOKIE, deleteOptions);
		}
	} else if (intent === 'enroll' && context?.enrollTarget === '/admin' && !context.forcePasswordChange) {
		cookies.set(OIDC_NEXT_COOKIE, '/admin', cookieOptions);
		if (existingContext) {
			cookies.delete(OIDC_ACCOUNT_CONTEXT_COOKIE, deleteOptions);
		}
	} else {
		cookies.delete(OIDC_NEXT_COOKIE, deleteOptions);
		const normalizedReturnPath = context?.returnPath
			? resolveAccountReturnPath(context.returnPath, context.forcePasswordChange)
			: undefined;
		if (
			normalizedReturnPath &&
			normalizedReturnPath !== '/account' &&
			normalizedReturnPath !== '/account?force_password_change=1'
		) {
			cookies.set(OIDC_ACCOUNT_CONTEXT_COOKIE, normalizedReturnPath, cookieOptions);
		} else if (context?.forcePasswordChange) {
			cookies.set(OIDC_ACCOUNT_CONTEXT_COOKIE, FORCE_PASSWORD_CHANGE_CONTEXT, cookieOptions);
		} else if (existingContext) {
			cookies.delete(OIDC_ACCOUNT_CONTEXT_COOKIE, deleteOptions);
		}
	}
}

export function consumeOidcCallbackCookies(params: {
	cookies: Pick<Cookies, 'get' | 'delete'>;
	url: Pick<URL, 'protocol'>;
	mustChangePassword?: boolean;
}): {
	stateCookie: string | undefined;
	rawIntent: string | undefined;
	rawNext: string | undefined;
	context: AccountOriginContext;
} {
	const { cookies, url, mustChangePassword } = params;
	const stateCookie = cookies.get(OIDC_STATE_COOKIE);
	const rawIntent = cookies.get(OIDC_INTENT_COOKIE);
	const rawNext = cookies.get(OIDC_NEXT_COOKIE);
	const rawAccountContext = cookies.get(OIDC_ACCOUNT_CONTEXT_COOKIE);

	const deleteOptions = oidcCookieDeleteOptions(url);
	cookies.delete(OIDC_STATE_COOKIE, deleteOptions);
	cookies.delete(OIDC_INTENT_COOKIE, deleteOptions);
	cookies.delete(OIDC_NEXT_COOKIE, deleteOptions);
	if (rawAccountContext !== undefined) {
		cookies.delete(OIDC_ACCOUNT_CONTEXT_COOKIE, deleteOptions);
	}

	const isAdminEnroll =
		rawIntent === 'enroll' && Boolean(rawNext) && safeNext(rawNext) === '/admin';
	const customReturnPath =
		rawAccountContext && rawAccountContext !== FORCE_PASSWORD_CHANGE_CONTEXT
			? resolveAccountReturnPath(rawAccountContext, Boolean(mustChangePassword))
			: isAdminEnroll && mustChangePassword
				? '/account?force_password_change=1&next=%2Fadmin'
				: undefined;
	const forcePasswordChange =
		rawAccountContext === FORCE_PASSWORD_CHANGE_CONTEXT ||
		Boolean(mustChangePassword) ||
		(customReturnPath
			? new URL(customReturnPath, 'https://bookward.invalid').searchParams.get(
					'force_password_change'
				) === '1'
			: false);

	return {
		stateCookie,
		rawIntent,
		rawNext,
		context: {
			forcePasswordChange,
			...(customReturnPath &&
			customReturnPath !== '/account' &&
			customReturnPath !== '/account?force_password_change=1'
				? { returnPath: customReturnPath }
				: {}),
			...(isAdminEnroll && !forcePasswordChange ? { enrollTarget: '/admin' as const } : {})
		}
	};
}

export function resolveOidcCallbackIntent(
	rawIntent: string | undefined,
	hasAuthenticatedSession: boolean
): OidcIntent {
	if (rawIntent === 'link' || rawIntent === 'enroll') return rawIntent;
	if (rawIntent === 'login') return 'login';
	return hasAuthenticatedSession ? 'link' : 'login';
}

export function accountOidcCallbackProviderErrorLocation(
	intent: AccountOidcIntent,
	context: AccountOriginContext = {}
): string {
	const param = intent === 'enroll' ? 'enroll_error' : 'link_error';
	return targetLocationWithContext(intent, { [param]: '1' }, context);
}

export function accountOidcCallbackExpiredLocation(
	intent: AccountOidcIntent,
	context: AccountOriginContext = {}
): string {
	const param = intent === 'enroll' ? 'enroll_error' : 'link_error';
	return targetLocationWithContext(intent, { [param]: 'expired' }, context);
}

export function accountOidcCallbackSuccessLocation(
	kind: 'linked' | 'enroll_verified',
	context: AccountOriginContext = {}
): string {
	if (kind === 'enroll_verified' && context.enrollTarget === '/admin' && !context.forcePasswordChange) {
		return '/admin?enroll=1';
	}
	return accountLocationWithContext(
		kind === 'linked' ? { linked: '1' } : { enroll: '1' },
		context
	);
}

export function accountOidcCallbackErrorLocation(
	intent: AccountOidcIntent,
	error: unknown,
	options: {
		hasAuthenticatedSession?: boolean;
		context?: AccountOriginContext;
	} = {}
): string {
	const param = intent === 'enroll' ? 'enroll_error' : 'link_error';
	const context = options.context ?? {};
	if (error instanceof EngineError) {
		if (
			error.code === 'session_required' ||
			(error.status === 401 && !error.code && !options.hasAuthenticatedSession)
		) {
			if (options.hasAuthenticatedSession) {
				return accountLocationWithContext({ stale_profile: '1' }, context);
			}
			return loginLocationForAccountReturn(context, intent);
		}
		if (error.code === 'reauth_required') {
			return accountLocationWithContext({ reauth: '1' }, context);
		}
		if (error.code === 'invalid_state') {
			return targetLocationWithContext(intent, { [param]: 'expired' }, context);
		}
		if (error.code === 'rate_limited' || error.status === 429) {
			return targetLocationWithContext(intent, { [param]: 'rate_limited' }, context);
		}
		if (intent === 'link' && (error.code === 'identity_conflict' || error.status === 409)) {
			return accountLocationWithContext({ link_error: 'conflict' }, context);
		}
		if (intent === 'enroll' && error.code === 'identity_mismatch') {
			return targetLocationWithContext(intent, { enroll_error: 'mismatch' }, context);
		}
		if (intent === 'enroll' && error.code === 'stale_auth_time') {
			return targetLocationWithContext(intent, { enroll_error: 'stale_auth' }, context);
		}
		if (intent === 'enroll' && error.code === 'no_linked_identity') {
			return targetLocationWithContext(intent, { enroll_error: 'no_identity' }, context);
		}
		const infra = classifyOidcInfrastructureError(error);
		if (infra) {
			return targetLocationWithContext(intent, { [param]: infra }, context);
		}
		if (error.code === 'oidc_not_configured') {
			return targetLocationWithContext(intent, { [param]: 'unavailable' }, context);
		}
		return targetLocationWithContext(intent, { [param]: '1' }, context);
	}
	return targetLocationWithContext(intent, { [param]: 'unavailable' }, context);
}

export function loginOidcCallbackErrorLocation(error: unknown, next: string): string {
	if (error instanceof EngineError) {
		if (error.code === 'account_disabled') {
			return loginOidcErrorLocation('disabled', next);
		}
		if (error.code === 'identity_unlinked' || error.status === 403) {
			return loginOidcErrorLocation('unlinked', next);
		}
		if (error.code === 'invalid_state') {
			return loginOidcErrorLocation('expired', next);
		}
		if (error.code === 'rate_limited' || error.status === 429) {
			return loginOidcErrorLocation('rate_limited', next);
		}
		const infra = classifyOidcInfrastructureError(error);
		if (infra) {
			return loginOidcErrorLocation(infra, next);
		}
		return loginOidcErrorLocation('sso', next);
	}
	return loginOidcErrorLocation('unavailable', next);
}
