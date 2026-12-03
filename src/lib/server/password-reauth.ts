import { fail, type ActionFailure } from '@sveltejs/kit';
import {
	DEFAULT_LOCKOUT_RETRY_AFTER_SECONDS,
	formatPasswordLockoutMessage
} from '#lib/lockout-ui.js';
import { EngineError } from '#lib/server/engine.js';
import {
	currentClientIp,
	currentClientLabel,
	currentSessionToken,
	resolveClientAddress,
	resolveClientLabel,
	withRequestContext
} from '#lib/server/request-context.js';

export const CURRENT_PASSWORD_REQUIRED_MESSAGE = 'Enter your current password.';
export { DEFAULT_LOCKOUT_RETRY_AFTER_SECONDS, formatPasswordLockoutMessage };

export const NON_FIELD_ACTION_ERROR_CODES = new Set([
	'profile_mismatch',
	'must_change_password',
	'service_auth_mismatch',
	'session_required',
	'reauth_required',
	'restore_fence',
	'rate_limited'
]);

export type PasswordReauthEvent = {
	request?: Request;
	getClientAddress?: () => string;
	platform?: unknown;
	setHeaders?: (headers: Record<string, string>) => void;
};

export type PasswordErrorFieldMatcher = {
	status: 400 | 409;
	field: string;
	pattern?: RegExp;
};

export type PasswordReauthFailureData = {
	formId: string;
	message: string;
	error: true;
	code?: string;
	fieldErrors: Record<string, string>;
	values?: Record<string, string>;
	rateLimited?: true;
	retryAfterSeconds?: number;
};

export type PasswordReauthResult<T> =
	| { ok: true; data: T }
	| { ok: false; failure: ActionFailure<PasswordReauthFailureData> };

export type PasswordReauthOptions<T> = {
	event: PasswordReauthEvent;
	form: FormData;
	formId: string;
	requireCurrentPassword?: boolean;
	fieldErrors?: Record<string, string>;
	validationMessage?: (fieldErrors: Record<string, string>) => string;
	values?: Record<string, string>;
	fallbackMessage: string;
	errorMatchers?: readonly PasswordErrorFieldMatcher[];
	onError?: (error: unknown) => void;
	execute: (currentPassword: string) => Promise<T>;
};

export function validateCurrentPassword(
	form: FormData,
	fieldErrors: Record<string, string>,
	enabled = true
): string {
	const raw = form.get('current_password');
	const currentPassword = typeof raw === 'string' ? raw : '';
	if (enabled && form.has('current_password') && !currentPassword) {
		fieldErrors.current_password = CURRENT_PASSWORD_REQUIRED_MESSAGE;
	}
	return currentPassword;
}

export function mapPasswordActionFieldErrors(
	status: number,
	message: string,
	errorMatchers: readonly PasswordErrorFieldMatcher[] = [],
	code?: string
): Record<string, string> {
	if (code && NON_FIELD_ACTION_ERROR_CODES.has(code)) {
		return {};
	}
	if (/current password/i.test(message)) {
		return { current_password: message };
	}
	for (const matcher of errorMatchers) {
		if (status === matcher.status && (!matcher.pattern || matcher.pattern.test(message))) {
			return { [matcher.field]: message };
		}
	}
	return {};
}

export async function runPasswordConfirmedAction<T>(
	options: PasswordReauthOptions<T>
): Promise<PasswordReauthResult<T>> {
	const {
		event,
		form,
		formId,
		requireCurrentPassword = true,
		values,
		fallbackMessage,
		errorMatchers = [],
		onError,
		execute
	} = options;

	const mergedFieldErrors: Record<string, string> = { ...options.fieldErrors };
	const currentPassword = validateCurrentPassword(form, mergedFieldErrors, requireCurrentPassword);

	if (Object.keys(mergedFieldErrors).length > 0) {
		const message = options.validationMessage
			? options.validationMessage(mergedFieldErrors)
			: Object.values(mergedFieldErrors)[0]!;
		return {
			ok: false,
			failure: fail(400, {
				formId,
				message,
				error: true as const,
				fieldErrors: mergedFieldErrors,
				...(values ? { values } : {})
			})
		};
	}

	const clientIp = currentClientIp() ?? resolveClientAddress(event);
	const clientLabel = currentClientLabel() ?? resolveClientLabel(event);
	try {
		const data = await withRequestContext(
			{ sessionToken: currentSessionToken(), clientIp, clientLabel },
			() => execute(currentPassword)
		);
		return { ok: true, data };
	} catch (error) {
		if (error instanceof EngineError && error.status === 429) {
			const retryAfterSeconds = error.retryAfterSeconds ?? DEFAULT_LOCKOUT_RETRY_AFTER_SECONDS;
			const code = error.code;
			event.setHeaders?.({ 'retry-after': String(retryAfterSeconds) });
			return {
				ok: false,
				failure: fail(429, {
					formId,
					message: formatPasswordLockoutMessage(retryAfterSeconds),
					error: true as const,
					...(code ? { code } : {}),
					fieldErrors: {},
					rateLimited: true as const,
					retryAfterSeconds,
					...(values ? { values } : {})
				})
			};
		}

		onError?.(error);
		if (error instanceof EngineError && error.retryAfterSeconds !== undefined) {
			event.setHeaders?.({ 'retry-after': String(error.retryAfterSeconds) });
		}
		const status = error instanceof EngineError ? error.status : 503;
		const code = error instanceof EngineError ? error.code : undefined;
		const message = error instanceof Error ? error.message : fallbackMessage;
		const mappedFieldErrors = mapPasswordActionFieldErrors(status, message, errorMatchers, code);
		return {
			ok: false,
			failure: fail(status, {
				formId,
				message,
				error: true as const,
				...(code ? { code } : {}),
				fieldErrors: mappedFieldErrors,
				...(values ? { values } : {})
			})
		};
	}
}
