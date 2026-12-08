import { fail as kitFail, redirect } from '@sveltejs/kit';
import type { Actions, PageServerLoad } from './$types';
import {
	SESSION_COOKIE,
	sessionCookieDeleteOptions,
	sessionCookieOptions
} from '#lib/server/cookies.js';
import {
	EngineError,
	SELF_DELETE_DEFERRED_MESSAGE,
	engine,
	throwEngineUnavailable
} from '#lib/server/engine.js';
import {
	parseEnrollError,
	parseLinkError,
	type EnrollErrorCode,
	type LinkErrorCode
} from '#lib/server/oidc-recovery.js';
import { runPasswordConfirmedAction } from '#lib/server/password-reauth.js';
import { setCurrentSessionToken } from '#lib/server/request-context.js';
import { safePostPasswordChangeTarget } from '#lib/server/safe-next.js';

export type { EnrollErrorCode, LinkErrorCode };

type IdentityInfo = { id: number; issuer: string; email: string; created_at: string };
export type ActiveSession = {
	session_id: string;
	client_label: string;
	auth_method: 'password' | 'oidc';
	ip_prefix: string;
	created_at: string;
	last_seen_at: string;
	expires_at: string;
	is_current: boolean;
};
type SessionsResponse = { sessions: ActiveSession[] };
type AuthMethods = {
	password_enabled: boolean;
	has_local_username?: boolean;
	enrollment_verified?: boolean;
	recent_auth_verified?: boolean;
	oidc_identities: IdentityInfo[];
};
type AuthConfig = { oidc_enabled: boolean };
const hasControlCharacters = (value: string) =>
	[...value].some((character) => {
		const code = character.charCodeAt(0);
		return code < 32 || code === 127;
	});

const fail = (
	status: number,
	data: {
		formId: string;
		message: string;
		fieldErrors?: Record<string, string>;
		values?: Record<string, string>;
		code?: string;
		rateLimited?: true;
		retryAfterSeconds?: number;
	}
) => kitFail(status, { fieldErrors: {}, ...data, error: true as const });

function ownsLocalUsername(username: string | undefined, explicitFlag?: boolean): boolean {
	if (typeof explicitFlag === 'boolean') return explicitFlag;
	const normalized = (username || '').trim().toLowerCase();
	return Boolean(normalized) && !normalized.startsWith('oidc:');
}

export const load: PageServerLoad = async ({ locals, url }) => {
	if (locals?.engineUnavailable) {
		throwEngineUnavailable(locals.engineUnavailableReason);
	}
	if (!locals.user) throw redirect(303, '/login');
	let methods: AuthMethods;
	let config: AuthConfig;
	let sessionsPayload: SessionsResponse | undefined;
	try {
		[methods, config, sessionsPayload] = await Promise.all([
			engine<AuthMethods>('/auth/identities'),
			engine<AuthConfig>('/auth/config'),
			engine<SessionsResponse>('/auth/sessions')
		]);
	} catch (error) {
		if (error instanceof EngineError && error.status === 401) throw redirect(303, '/login');
		throwEngineUnavailable(error);
	}
	const sessions = Array.isArray(sessionsPayload?.sessions) ? sessionsPayload.sessions : [];
	const hasLocalUsername = ownsLocalUsername(
		locals.user.username,
		methods.has_local_username ?? locals.user.has_local_username
	);
	const enrollmentVerified = Boolean(methods.enrollment_verified);
	const recentAuthVerified = Boolean(methods.recent_auth_verified ?? enrollmentVerified);
	const forcePasswordChange = Boolean(locals.user.must_change_password);
	const next = safePostPasswordChangeTarget(url.searchParams.get('next'));
	return {
		user: {
			...locals.user,
			username: hasLocalUsername ? locals.user.username : '',
			has_local_username: hasLocalUsername
		},
		methods: {
			...methods,
			has_local_username: hasLocalUsername,
			enrollment_verified: enrollmentVerified,
			recent_auth_verified: recentAuthVerified
		},
		sessions,
		oidcEnabled: config.oidc_enabled,
		enrollmentVerified,
		recentAuthVerified,
		forcePasswordChange,
		next,
		reauthenticationRequired: url.searchParams.get('reauth') === '1',
		identityLinked: url.searchParams.get('linked') === '1',
		linkError: parseLinkError(url.searchParams.get('link_error')),
		enrollConfirmed: url.searchParams.get('enroll') === '1',
		enrollError: parseEnrollError(url.searchParams.get('enroll_error')),
		staleProfile: url.searchParams.get('stale_profile') === '1'
	};
};

export const actions: Actions = {
	updateProfile: async ({ request, locals, setHeaders }) => {
		const form = await request.formData();
		const rawDisplayName = String(form.get('display_name') ?? '');
		const display_name = rawDisplayName.trim();
		const fieldErrors: Record<string, string> = {};
		if (display_name.length > 160) {
			fieldErrors.display_name = 'Use 160 characters or fewer.';
		} else if (hasControlCharacters(display_name)) {
			fieldErrors.display_name = 'Enter a valid display name.';
		}
		if (Object.keys(fieldErrors).length > 0) {
			return fail(400, {
				formId: 'updateProfile',
				message: fieldErrors.display_name!,
				fieldErrors,
				values: { display_name }
			});
		}
		try {
			const updated = await engine<{
				updated: boolean;
				display_name: string;
				profile_display_name?: string;
			}>('/auth/account/profile', {
				method: 'PATCH',
				body: JSON.stringify({ display_name })
			});
			if (locals?.user) {
				locals.user = {
					...locals.user,
					display_name: updated.display_name
				};
			}
			return {
				formId: 'updateProfile',
				message: updated.display_name ? 'Display name updated.' : 'Display name cleared.'
			};
		} catch (error) {
			if (error instanceof EngineError && error.retryAfterSeconds !== undefined) {
				setHeaders?.({ 'retry-after': String(error.retryAfterSeconds) });
			}
			const status = error instanceof EngineError ? error.status : 503;
			const message =
				error instanceof Error ? error.message : 'Display name could not be updated.';
			const mappedFieldErrors: Record<string, string> =
				status === 400 && /display name|160 characters/i.test(message)
					? { display_name: message }
					: {};
			return fail(status, {
				formId: 'updateProfile',
				message,
				fieldErrors: mappedFieldErrors,
				values: { display_name },
				...(error instanceof EngineError && error.code ? { code: error.code } : {})
			});
		}
	},
	changeUsername: async (event) => {
		const { request, cookies, locals, url } = event;
		const form = await request.formData();
		const username = String(form.get('username') || '').trim();
		const hasLocalUsername = locals?.user
			? ownsLocalUsername(locals.user.username, locals.user.has_local_username)
			: true;
		const fieldErrors: Record<string, string> = {};
		if (!hasLocalUsername) {
			fieldErrors.username =
				'Set a local username and password before renaming your username.';
		} else if (!username) {
			fieldErrors.username = 'Enter a new username.';
		} else if (username.length > 160 || hasControlCharacters(username)) {
			fieldErrors.username = 'Enter a valid username.';
		} else if (username.toLowerCase().startsWith('oidc:')) {
			fieldErrors.username = "Usernames cannot start with 'oidc:'.";
		} else if (locals?.user && username === locals.user.username) {
			fieldErrors.username = 'Enter a different username.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId: 'changeUsername',
			requireCurrentPassword: true,
			fieldErrors,
			validationMessage: (errors) =>
				errors.username ?? errors.current_password ?? 'Username could not be updated.',
			values: { username },
			fallbackMessage: 'Username could not be updated.',
			errorMatchers: [
				{ status: 409, field: 'username' },
				{ status: 400, pattern: /username/i, field: 'username' }
			],
			execute: (current_password) =>
				engine<{
					session_token: string;
					max_age: number;
					username: string;
					has_local_username?: boolean;
					display_name?: string;
				}>('/auth/account/username', {
					method: 'POST',
					body: JSON.stringify({ username, current_password })
				})
		});
		if (!outcome.ok) return outcome.failure;
		const result = outcome.data;
		cookies.set(SESSION_COOKIE, result.session_token, sessionCookieOptions(url, result.max_age));
		setCurrentSessionToken(result.session_token);
		if (locals?.user) {
			locals.user = {
				...locals.user,
				username: result.username,
				has_local_username: true,
				...(typeof result.display_name === 'string' ? { display_name: result.display_name } : {})
			};
		}
		return { formId: 'changeUsername', message: 'Username updated.' };
	},
	changePassword: async (event) => {
		const { request, cookies, locals, url } = event;
		const form = await request.formData();
		const hasUsernameField = form.has('username');
		const username = String(form.get('username') || '').trim();
		const new_password = String(form.get('new_password') || '');
		const confirm_password = String(form.get('confirm_password') || '');
		const hasLocalUsername = locals?.user
			? ownsLocalUsername(locals.user.username, locals.user.has_local_username)
			: !hasUsernameField;
		const fieldErrors: Record<string, string> = {};
		if (!hasLocalUsername) {
			if (!username) {
				fieldErrors.username = 'Choose a username for local sign-in.';
			} else if (username.length > 160 || hasControlCharacters(username)) {
				fieldErrors.username = 'Enter a valid username.';
			} else if (username.toLowerCase().startsWith('oidc:')) {
				fieldErrors.username = "Usernames cannot start with 'oidc:'.";
			}
		} else if (
			username &&
			username.toLowerCase() !== (locals?.user?.username || '').trim().toLowerCase()
		) {
			fieldErrors.username = 'Username cannot be changed once set.';
		}
		if (!new_password) {
			fieldErrors.new_password = 'Enter a new password.';
		} else if (new_password.length < 12 || new_password.length > 1024) {
			fieldErrors.new_password = 'Use a password between 12 and 1024 characters.';
		}
		if (!confirm_password) {
			fieldErrors.confirm_password = 'Confirm your new password.';
		} else if (new_password && confirm_password !== new_password) {
			fieldErrors.confirm_password = 'Passwords do not match.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId: 'changePassword',
			requireCurrentPassword: hasLocalUsername,
			fieldErrors,
			validationMessage: (errors) =>
				errors.username ??
				errors.current_password ??
				errors.new_password ??
				errors.confirm_password ??
				'Password could not be updated.',
			values: !hasLocalUsername ? { username } : undefined,
			fallbackMessage: 'Password could not be updated.',
			errorMatchers: [
				{ status: 409, field: 'username' },
				{ status: 400, pattern: /username/i, field: 'username' },
				{ status: 400, pattern: /password/i, field: 'new_password' }
			],
			execute: (current_password) =>
				engine<{
					session_token: string;
					max_age: number;
					username?: string;
					has_local_username?: boolean;
					display_name?: string;
				}>('/auth/password/change', {
					method: 'POST',
					body: JSON.stringify(
						!hasLocalUsername
							? { username, current_password, new_password }
							: { current_password, new_password }
					)
				})
		});
		if (!outcome.ok) return outcome.failure;
		const wasForced = Boolean(locals?.user?.must_change_password);
		const result = outcome.data;
		cookies.set(SESSION_COOKIE, result.session_token, sessionCookieOptions(url, result.max_age));
		setCurrentSessionToken(result.session_token);
		if (locals?.user) {
			locals.user = {
				...locals.user,
				must_change_password: false,
				...(typeof result.username === 'string' ? { username: result.username } : {}),
				...(typeof result.has_local_username === 'boolean'
					? { has_local_username: result.has_local_username }
					: {}),
				...(typeof result.display_name === 'string' ? { display_name: result.display_name } : {})
			};
		}
		if (wasForced) {
			throw redirect(
				303,
				safePostPasswordChangeTarget(form.get('next') ?? url.searchParams.get('next'))
			);
		}
		return { formId: 'changePassword', message: 'Password updated.' };
	},
	confirmReauth: async (event) => {
		const form = await event.request.formData();
		const rawPassword = form.get('current_password');
		const fieldErrors: Record<string, string> = {};
		if (typeof rawPassword !== 'string' || !rawPassword) {
			fieldErrors.current_password = 'Enter your current password.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId: 'confirmReauth',
			requireCurrentPassword: true,
			fieldErrors,
			validationMessage: (errors) =>
				errors.current_password ?? 'Identity could not be confirmed.',
			fallbackMessage: 'Identity could not be confirmed.',
			execute: (current_password) =>
				engine('/auth/reauth', {
					method: 'POST',
					body: JSON.stringify({ current_password })
				})
		});
		if (!outcome.ok) return outcome.failure;
		return {
			formId: 'confirmReauth',
			message: 'Password confirmed for the next 10 minutes.'
		};
	},
	unlink: async ({ request, setHeaders }) => {
		const form = await request.formData();
		const id = Number(form.get('id'));
		if (!Number.isSafeInteger(id) || id <= 0) {
			return fail(400, { formId: 'unlink', message: 'Choose a valid login method.' });
		}
		try {
			await engine(`/auth/identities/${id}`, { method: 'DELETE' });
			return { formId: 'unlink', message: 'SSO login disconnected.' };
		} catch (error) {
			if (error instanceof EngineError && error.retryAfterSeconds !== undefined) {
				setHeaders?.({ 'retry-after': String(error.retryAfterSeconds) });
			}
			return fail(error instanceof EngineError ? error.status : 503, {
				formId: 'unlink',
				message: error instanceof Error ? error.message : 'Login method could not be removed.',
				...(error instanceof EngineError && error.code ? { code: error.code } : {})
			});
		}
	},
	revokeSession: async ({ request }) => {
		const form = await request.formData();
		const sessionId = String(form.get('session_id') || '').trim();
		if (!sessionId || sessionId.length > 128 || !/^[A-Za-z0-9_-]+$/.test(sessionId)) {
			return fail(400, { formId: 'revokeSession', message: 'Choose a valid active session.' });
		}
		try {
			await engine(`/auth/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' });
			return { formId: 'revokeSession', message: 'Session signed out.' };
		} catch (error) {
			return fail(error instanceof EngineError ? error.status : 503, {
				formId: 'revokeSession',
				message: error instanceof Error ? error.message : 'Session could not be signed out.',
				...(error instanceof EngineError && error.code ? { code: error.code } : {})
			});
		}
	},
	revokeOtherSessions: async () => {
		try {
			const result = await engine<{ revoked_count?: number }>('/auth/sessions/revoke-others', {
				method: 'POST',
				body: '{}'
			});
			const count = typeof result?.revoked_count === 'number' ? result.revoked_count : 0;
			const message =
				count === 1
					? 'Signed out 1 other session.'
					: count > 1
						? `Signed out ${count} other sessions.`
						: 'Other sessions signed out.';
			return { formId: 'revokeOtherSessions', message };
		} catch (error) {
			return fail(error instanceof EngineError ? error.status : 503, {
				formId: 'revokeOtherSessions',
				message: error instanceof Error ? error.message : 'Other sessions could not be signed out.',
				...(error instanceof EngineError && error.code ? { code: error.code } : {})
			});
		}
	},
	resetHistory: async (event) => {
		const form = await event.request.formData();
		const confirm = String(form.get('confirm') || '').trim();
		const fieldErrors: Record<string, string> = {};
		if (confirm !== 'RESET') {
			fieldErrors.confirm = 'Type RESET to confirm resetting your reading history.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId: 'resetHistory',
			fieldErrors,
			validationMessage: (errors) => errors.confirm ?? errors.current_password!,
			fallbackMessage: 'Reading history could not be reset.',
			errorMatchers: [{ status: 400, pattern: /confirm resetting/i, field: 'confirm' }],
			execute: (current_password) =>
				engine(
					'/auth/account/reset-history',
					{ method: 'POST', body: JSON.stringify({ current_password, confirm }) },
					10 * 60_000
				)
		});
		if (!outcome.ok) return outcome.failure;
		return {
			formId: 'resetHistory',
			message: 'Reading history and recommendation evidence were reset.'
		};
	},
	deleteAccount: async (event) => {
		const { request, cookies, url } = event;
		const form = await request.formData();
		const confirm = String(form.get('confirm') || '').trim();
		const fieldErrors: Record<string, string> = {};
		if (confirm !== 'DELETE') {
			fieldErrors.confirm = 'Type DELETE to confirm deleting your account.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId: 'deleteAccount',
			fieldErrors,
			validationMessage: (errors) => errors.confirm ?? errors.current_password!,
			fallbackMessage: 'Account could not be deleted.',
			errorMatchers: [{ status: 400, pattern: /confirm deleting/i, field: 'confirm' }],
			onError: (error) => {
				if (
					error instanceof EngineError &&
					error.status === 503 &&
					error.message === SELF_DELETE_DEFERRED_MESSAGE
				) {
					cookies.delete(SESSION_COOKIE, sessionCookieDeleteOptions(url));
					throw redirect(303, '/login?manual=1&deleted=cleanup');
				}
			},
			execute: (current_password) =>
				engine(
					'/auth/account',
					{ method: 'DELETE', body: JSON.stringify({ current_password, confirm }) },
					10 * 60_000
				)
		});
		if (!outcome.ok) return outcome.failure;
		cookies.delete(SESSION_COOKIE, sessionCookieDeleteOptions(url));
		throw redirect(303, '/login?manual=1&deleted=1');
	}
};
