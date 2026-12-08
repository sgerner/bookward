import { fail, redirect } from '@sveltejs/kit';
import type { Actions, PageServerLoad } from './$types';
import { formatWaitDuration } from '#lib/lockout-ui.js';
import { SESSION_COOKIE, sessionCookieOptions } from '#lib/server/cookies.js';
import {
	EngineError,
	SERVICE_AUTH_MISMATCH_CODE,
	engine,
	isServiceAuthMismatch,
	throwEngineUnavailable
} from '#lib/server/engine.js';
import {
	currentClientIp,
	currentClientLabel,
	resolveClientAddress,
	resolveClientLabel,
	withRequestContext
} from '#lib/server/request-context.js';

type SetupLinkInspectResult = {
	valid: true;
	username: string;
	display_name: string;
	purpose: 'invite' | 'reset';
	expires_at: string;
};

type SetupLinkSessionResult = {
	session_token: string;
	max_age: number;
	account?: {
		username?: string;
		must_change_password?: boolean;
	};
};

export type SetupLinkErrorStatus = 'invalid' | 'expired' | 'used' | 'revoked' | 'rate_limited';

const SETUP_LINK_HEADERS = {
	'cache-control': 'no-store',
	'referrer-policy': 'no-referrer'
} as const;

function parseSetupTokenStatus(code: string | undefined, httpStatus: number): SetupLinkErrorStatus {
	if (code === 'expired' || code === 'used' || code === 'revoked' || code === 'invalid') {
		return code;
	}
	return httpStatus === 410 ? 'expired' : 'invalid';
}

export const load: PageServerLoad = async (event) => {
	const { params, setHeaders } = event;
	setHeaders(SETUP_LINK_HEADERS);
	const token = params.token?.trim() || '';
	if (!token) {
		return {
			status: 'invalid' as const,
			message: 'This setup link is invalid or no longer exists.'
		};
	}
	const clientIp = currentClientIp() ?? resolveClientAddress(event);
	const clientLabel = currentClientLabel() ?? resolveClientLabel(event);
	try {
		const info = await withRequestContext({ clientIp, clientLabel }, () =>
			engine<SetupLinkInspectResult>(`/auth/setup-link/${encodeURIComponent(token)}`)
		);
		return {
			status: 'valid' as const,
			username: info.username,
			display_name: info.display_name,
			purpose: info.purpose,
			expires_at: info.expires_at
		};
	} catch (error) {
		if (error instanceof EngineError && error.status === 429) {
			const retryAfterSeconds = error.retryAfterSeconds ?? 900;
			setHeaders({ ...SETUP_LINK_HEADERS, 'retry-after': String(retryAfterSeconds) });
			return {
				status: 'rate_limited' as const,
				retryAfterSeconds,
				message: `Too many setup link attempts from this address. Wait ${formatWaitDuration(retryAfterSeconds)} before trying again.`
			};
		}
		if (error instanceof EngineError && (error.status === 404 || error.status === 410)) {
			const status = parseSetupTokenStatus(error.code, error.status);
			return {
				status,
				message: error.message || 'This setup link is no longer valid.'
			};
		}
		throwEngineUnavailable(error);
	}
};

export const actions: Actions = {
	default: async (event) => {
		const { request, params, cookies, url, setHeaders } = event;
		setHeaders(SETUP_LINK_HEADERS);
		const token = params.token?.trim() || '';
		const form = await request.formData();
		const password = String(form.get('password') || '');
		const confirm_password = String(form.get('confirm_password') || '');
		const fieldErrors: Record<string, string> = {};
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
			return fail(400, {
				formId: 'setupPassword' as const,
				error: true as const,
				message: fieldErrors.password ?? fieldErrors.confirm_password!,
				fieldErrors
			});
		}
		const clientIp = currentClientIp() ?? resolveClientAddress(event);
		const clientLabel = currentClientLabel() ?? resolveClientLabel(event);
		let result: SetupLinkSessionResult;
		try {
			result = await withRequestContext({ clientIp, clientLabel }, () =>
				engine<SetupLinkSessionResult>(`/auth/setup-link/${encodeURIComponent(token)}`, {
					method: 'POST',
					body: JSON.stringify({ password })
				})
			);
		} catch (error) {
			if (error instanceof EngineError && error.status === 429) {
				const retryAfterSeconds = error.retryAfterSeconds ?? 900;
				setHeaders({ ...SETUP_LINK_HEADERS, 'retry-after': String(retryAfterSeconds) });
				return fail(429, {
					formId: 'setupPassword' as const,
					error: true as const,
					rateLimited: true as const,
					retryAfterSeconds,
					message: `Too many setup link attempts from this address. Wait ${formatWaitDuration(retryAfterSeconds)} before trying again.`,
					fieldErrors: {} as Record<string, string>
				});
			}
			if (error instanceof EngineError && (error.status === 404 || error.status === 410)) {
				const tokenStatus = parseSetupTokenStatus(error.code, error.status);
				return fail(error.status, {
					formId: 'setupPassword' as const,
					error: true as const,
					tokenStatus,
					message: error.message || 'This setup link is no longer valid.',
					fieldErrors: {} as Record<string, string>
				});
			}
			if (error instanceof EngineError && error.retryAfterSeconds !== undefined) {
				setHeaders({ ...SETUP_LINK_HEADERS, 'retry-after': String(error.retryAfterSeconds) });
			}
			const status = error instanceof EngineError ? error.status : 503;
			const msg = error instanceof Error ? error.message : 'Password setup is unavailable.';
			return fail(status, {
				formId: 'setupPassword' as const,
				error: true as const,
				message: msg,
				fieldErrors:
					status === 400 && /password/i.test(msg)
						? ({ password: msg } as Record<string, string>)
						: ({} as Record<string, string>),
				...(isServiceAuthMismatch(error) ? { code: SERVICE_AUTH_MISMATCH_CODE } : {})
			});
		}
		cookies.set(SESSION_COOKIE, result.session_token, sessionCookieOptions(url, result.max_age));
		throw redirect(303, '/');
	}
};
