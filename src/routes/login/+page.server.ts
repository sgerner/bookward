const env = process.env;
import { fail, redirect } from '@sveltejs/kit';
import type { Actions, PageServerLoad } from './$types';
import { SESSION_COOKIE, sessionCookieOptions } from '#lib/server/cookies.js';
import {
	EngineError,
	SELF_DELETE_DEFERRED_MESSAGE,
	SERVICE_AUTH_MISMATCH_CODE,
	engine,
	isServiceAuthMismatch,
	throwEngineUnavailable
} from '#lib/server/engine.js';
import { formatWaitDuration } from '#lib/lockout-ui.js';
import {
	authenticatedLoginRedirectTarget,
	parseLoginOidcError,
	resolveLoginOidcAlert
} from '#lib/server/oidc-recovery.js';
import {
	currentClientIp,
	currentClientLabel,
	resolveClientAddress,
	resolveClientLabel,
	withRequestContext
} from '#lib/server/request-context.js';
import { forcedPasswordLocation, safeNext } from '#lib/server/safe-next.js';

type AuthConfig = { setup_required: boolean; local_login_enabled: boolean; oidc_enabled: boolean };
type SessionResult = {
	session_token: string;
	max_age: number;
	account?: { must_change_password?: boolean };
};

export const load: PageServerLoad = async ({ url, locals }) => {
	if (locals?.engineUnavailable) {
		throwEngineUnavailable(locals.engineUnavailableReason);
	}
	let config: AuthConfig;
	try {
		config = await engine<AuthConfig>('/auth/config');
	} catch (error) {
		throwEngineUnavailable(error);
	}
	const next = authenticatedLoginRedirectTarget(url);
	const errorCode = parseLoginOidcError(url.searchParams.get('error'));
	const errorAlert = resolveLoginOidcAlert(errorCode);
	const error = errorAlert?.message ?? '';
	const error_tone = errorAlert?.tone ?? 'error';
	const deletedCode = url.searchParams.get('deleted');
	const notice =
		deletedCode === 'cleanup'
			? SELF_DELETE_DEFERRED_MESSAGE
			: deletedCode === '1'
				? 'Your account was deleted.'
				: '';
	const autoSso = env.OIDC_AUTO_LOGIN?.trim().toLowerCase() === 'true' && config.oidc_enabled;
	const manualLogin = url.searchParams.get('manual') === '1';
	const loginAction = url.searchParams.has('/login');
	const ssoFailed = Boolean(errorCode);
	if (autoSso && !config.setup_required && !manualLogin && !loginAction && !ssoFailed && !notice) {
		throw redirect(303, `/auth/oidc/start?intent=login&next=${encodeURIComponent(next)}`);
	}
	return {
		...config,
		next,
		auto_sso: autoSso,
		manual_login: manualLogin,
		error,
		error_tone,
		notice
	};
};

const formFail = (
	status: number,
	formId: 'login' | 'setup',
	message: string,
	fieldErrors: Record<string, string> = {},
	values?: Record<string, string>,
	code?: typeof SERVICE_AUTH_MISMATCH_CODE
) =>
	fail(status, {
		formId,
		error: true as const,
		message,
		fieldErrors,
		...(values ? { values } : {}),
		...(code ? { code } : {})
	});

const hasControlCharacters = (value: string) =>
	[...value].some((character) => character.charCodeAt(0) < 32);

export const actions: Actions = {
	login: async (event) => {
		const { request, cookies, url, setHeaders } = event;
		const form = await request.formData();
		const username = String(form.get('username') || '');
		const cleanUsername = username.trim();
		const password = String(form.get('password') || '');
		const fieldErrors: Record<string, string> = {};
		if (!cleanUsername) fieldErrors.username = 'Enter your username.';
		if (!password) fieldErrors.password = 'Enter your password.';
		if (Object.keys(fieldErrors).length > 0) {
			const summary =
				!cleanUsername && !password
					? 'Enter your username and password.'
					: (fieldErrors.username ?? fieldErrors.password!);
			return formFail(400, 'login', summary, fieldErrors, { username: cleanUsername });
		}
		const clientIp = currentClientIp() ?? resolveClientAddress(event);
		const clientLabel = currentClientLabel() ?? resolveClientLabel(event);
		let result: SessionResult;
		try {
			result = await withRequestContext({ clientIp, clientLabel }, () =>
				engine<SessionResult>('/auth/login', {
					method: 'POST',
					body: JSON.stringify({ username, password })
				})
			);
		} catch (error) {
			if (error instanceof EngineError && error.status === 401) {
				return fail(401, {
					formId: 'login' as const,
					error: true as const,
					credentialError: true as const,
					message: 'Username or password is incorrect.',
					fieldErrors: {} as Record<string, string>,
					values: { username: cleanUsername }
				});
			}
			if (error instanceof EngineError && error.status === 429) {
				const retryAfterSeconds = error.retryAfterSeconds ?? 900;
				setHeaders?.({ 'retry-after': String(retryAfterSeconds) });
				return fail(429, {
					formId: 'login' as const,
					error: true as const,
					rateLimited: true as const,
					retryAfterSeconds,
					message: `Too many sign-in attempts from this address. Wait ${formatWaitDuration(retryAfterSeconds)} before trying again.`,
					fieldErrors: {} as Record<string, string>,
					values: { username: cleanUsername }
				});
			}
			if (error instanceof EngineError && error.retryAfterSeconds !== undefined) {
				setHeaders?.({ 'retry-after': String(error.retryAfterSeconds) });
			}
			return formFail(
				error instanceof EngineError ? error.status : 503,
				'login',
				error instanceof Error ? error.message : 'Sign-in is unavailable.',
				{},
				{ username: cleanUsername },
				isServiceAuthMismatch(error) ? SERVICE_AUTH_MISMATCH_CODE : undefined
			);
		}
		cookies.set(SESSION_COOKIE, result.session_token, sessionCookieOptions(url, result.max_age));
		const rawNext = safeNext(form.get('next'));
		const next =
			rawNext === '/login' || rawNext.startsWith('/login?') || rawNext.startsWith('/login/')
				? '/'
				: rawNext;
		if (result.account?.must_change_password) {
			throw redirect(303, forcedPasswordLocation(next));
		}
		throw redirect(303, next);
	},
	setup: async (event) => {
		const { request, cookies, url, setHeaders } = event;
		const form = await request.formData();
		const username = String(form.get('username') || '');
		const cleanUsername = username.trim();
		const hasDisplayNameField = form.has('display_name');
		const display_name = String(form.get('display_name') || '').trim();
		const password = String(form.get('password') || '');
		const confirm_password = String(form.get('confirm_password') || '');
		const values: Record<string, string> = hasDisplayNameField
			? { username: cleanUsername, display_name }
			: { username: cleanUsername };
		const fieldErrors: Record<string, string> = {};
		if (!cleanUsername) {
			fieldErrors.username = 'Enter a username.';
		} else if (cleanUsername.length > 160 || hasControlCharacters(cleanUsername) || cleanUsername.includes('\x7f')) {
			fieldErrors.username = 'Enter a valid username.';
		}
		if (display_name.length > 160) {
			fieldErrors.display_name = 'Use 160 characters or fewer.';
		} else if (hasControlCharacters(display_name) || display_name.includes('\x7f')) {
			fieldErrors.display_name = 'Enter a valid display name.';
		}
		if (!password) {
			fieldErrors.password = 'Enter a password.';
		} else if (password.length < 12 || password.length > 1024) {
			fieldErrors.password = 'Use a password between 12 and 1024 characters.';
		}
		if (!confirm_password) {
			fieldErrors.confirm_password = 'Confirm your password.';
		} else if (password && confirm_password !== password) {
			fieldErrors.confirm_password = 'Passwords do not match.';
		}
		if (Object.keys(fieldErrors).length > 0) {
			const summary =
				!cleanUsername && !password && !fieldErrors.display_name
					? 'Enter a username and password.'
					: (fieldErrors.username ??
						fieldErrors.display_name ??
						fieldErrors.password ??
						fieldErrors.confirm_password!);
			return formFail(400, 'setup', summary, fieldErrors, values);
		}
		const clientIp = currentClientIp() ?? resolveClientAddress(event);
		const clientLabel = currentClientLabel() ?? resolveClientLabel(event);
		let result: SessionResult;
		try {
			result = await withRequestContext({ clientIp, clientLabel }, () =>
				engine<SessionResult>('/auth/setup', {
					method: 'POST',
					body: JSON.stringify(
						display_name
							? { username: cleanUsername, display_name, password }
							: { username: cleanUsername, password }
					)
				})
			);
		} catch (error) {
			if (error instanceof EngineError && error.retryAfterSeconds !== undefined) {
				setHeaders?.({ 'retry-after': String(error.retryAfterSeconds) });
			}
			const status = error instanceof EngineError ? error.status : 503;
			const msg = error instanceof Error ? error.message : 'Account setup is unavailable.';
			const mappedFieldErrors: Record<string, string> =
				status === 400
					? /username/i.test(msg)
						? { username: msg }
						: /display name|160 characters/i.test(msg)
							? { display_name: msg }
							: /password/i.test(msg)
								? { password: msg }
								: {}
					: {};
			return formFail(
				status,
				'setup',
				msg,
				mappedFieldErrors,
				values,
				isServiceAuthMismatch(error) ? SERVICE_AUTH_MISMATCH_CODE : undefined
			);
		}
		cookies.set(SESSION_COOKIE, result.session_token, sessionCookieOptions(url, result.max_age));
		throw redirect(303, '/');
	}
};
