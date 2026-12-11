import { fail, redirect } from '@sveltejs/kit';
import type { Actions, PageServerLoad } from './$types';
import { SESSION_COOKIE, sessionCookieOptions } from '#lib/server/cookies.js';
import { parseEnrollError } from '#lib/oidc-account-state.js';
import { EngineError, engine, throwEngineUnavailable } from '#lib/server/engine.js';
import { runPasswordConfirmedAction } from '#lib/server/password-reauth.js';
import { buildSetupLinkUrl } from '#lib/server/public-url.js';
import { setCurrentSessionToken } from '#lib/server/request-context.js';

type PendingSetupLink = {
	purpose: 'invite' | 'reset';
	expires_at: string;
	created_at: string;
};

type SetupLinkPayload = {
	token: string;
	expires_at: string;
	purpose: 'invite' | 'reset';
};

type Account = {
	id: string;
	profile_id: string;
	username: string;
	has_local_username?: boolean;
	has_password?: boolean;
	display_name: string;
	role: 'admin' | 'user';
	status: 'active' | 'disabled';
	recent_failed_attempts?: number;
	locked_bucket_count?: number;
	lockout_retry_after_seconds?: number;
	has_restore_journal?: boolean;
	has_recovery_hold?: boolean;
	pending_setup_link?: PendingSetupLink | null;
	active_session_count?: number;
	last_active_at?: string | null;
};
type UnattachedFencedProfile = {
	profile_id: string;
	profile_display_name?: string;
	profile_status?: string;
	has_restore_journal: boolean;
	has_recovery_hold?: boolean;
};
type UnattachedHeldProfile = {
	profile_id: string;
	profile_display_name?: string;
	profile_status?: string;
	has_restore_journal?: boolean;
	has_recovery_hold: boolean;
};
type IdentityBackupStatus = {
	enabled: boolean;
	interval_hours: number;
	retention_count?: number;
	recovery_hold: boolean;
	recovery_hold_at?: string | null;
	retention_paused?: boolean;
	last_success_at: string | null;
	last_attempt_at: string | null;
	last_error: string | null;
	last_restore_at: string | null;
	backups: Array<{ id: string; created_at: string; size_bytes: number }>;
};
const hasControlCharacters = (value: string) =>
	[...value].some((character) => {
		const code = character.charCodeAt(0);
		return code < 32 || code === 127;
	});

const failure = (
	formId: string,
	error: unknown,
	setHeaders?: (headers: Record<string, string>) => void,
	fieldErrors: Record<string, string> = {},
	values?: Record<string, string>
) => {
	if (error instanceof EngineError && error.retryAfterSeconds !== undefined) {
		setHeaders?.({ 'retry-after': String(error.retryAfterSeconds) });
	}
	return fail(error instanceof EngineError ? error.status : 503, {
		formId,
		message: error instanceof Error ? error.message : 'Account operation failed.',
		error: true as const,
		fieldErrors,
		...(values ? { values } : {}),
		...(error instanceof EngineError && error.code ? { code: error.code } : {})
	});
};

export const load: PageServerLoad = async ({ locals, url }) => {
	if (locals?.engineUnavailable) {
		throwEngineUnavailable(locals.engineUnavailableReason);
	}
	if (!locals.user) throw redirect(303, '/login');
	if (locals.user.role !== 'admin') throw redirect(303, '/');
	let result: {
		accounts: Account[];
		unattached_fenced_profiles?: UnattachedFencedProfile[];
		unattached_held_profiles?: UnattachedHeldProfile[];
	};
	let rawIdentityBackup: IdentityBackupStatus | null;
	let methods: {
		password_enabled: boolean;
		oidc_identities?: Array<{ id: number }>;
		enrollment_verified?: boolean;
		recent_auth_verified?: boolean;
	};
	try {
		[result, rawIdentityBackup, methods] = await Promise.all([
			engine<{
				accounts: Account[];
				unattached_fenced_profiles?: UnattachedFencedProfile[];
				unattached_held_profiles?: UnattachedHeldProfile[];
			}>('/admin/accounts'),
			engine<IdentityBackupStatus>('/admin/auth-backups').catch(() => null),
			engine<{
				password_enabled: boolean;
				oidc_identities?: Array<{ id: number }>;
				enrollment_verified?: boolean;
				recent_auth_verified?: boolean;
			}>('/auth/identities').catch(() => ({
				password_enabled: true
			}))
		]);
	} catch (error) {
		if (error instanceof EngineError && error.status === 401) throw redirect(303, '/login');
		if (error instanceof EngineError && error.status === 403) throw redirect(303, '/');
		throwEngineUnavailable(error);
	}
	const identityBackup: IdentityBackupStatus | null = rawIdentityBackup
		? {
				...rawIdentityBackup,
				recovery_hold: Boolean(rawIdentityBackup.recovery_hold),
				retention_paused: Boolean(
					rawIdentityBackup.retention_paused ?? rawIdentityBackup.recovery_hold
				)
			}
		: null;
	const accounts = result.accounts.map((account) => {
		const hasLocal =
			typeof account.has_local_username === 'boolean'
				? account.has_local_username
				: Boolean(account.username.trim()) && !account.username.trim().toLowerCase().startsWith('oidc:');
		return {
			...account,
			username: hasLocal ? account.username : '',
			has_local_username: hasLocal,
			active_session_count:
				typeof account.active_session_count === 'number' &&
				Number.isFinite(account.active_session_count)
					? Math.max(0, Math.trunc(account.active_session_count))
					: 0,
			last_active_at:
				typeof account.last_active_at === 'string' && account.last_active_at.trim()
					? account.last_active_at
					: null,
			...(typeof account.has_recovery_hold === 'boolean'
				? { has_recovery_hold: Boolean(account.has_recovery_hold) }
				: {})
		};
	});
	const unattached_fenced_profiles = Array.isArray(result.unattached_fenced_profiles)
		? result.unattached_fenced_profiles.filter((item) =>
				Boolean(item?.profile_id && item.has_restore_journal)
			)
		: [];
	const unattached_held_profiles = Array.isArray(result.unattached_held_profiles)
		? result.unattached_held_profiles.filter((item) =>
				Boolean(item?.profile_id && item.has_recovery_hold)
			)
		: [];
	const enrollmentVerified = Boolean(methods.enrollment_verified);
	const recentAuthVerified = Boolean(methods.recent_auth_verified ?? enrollmentVerified);
	const hasOidcIdentity =
		Array.isArray(methods.oidc_identities) && methods.oidc_identities.length > 0;
	return {
		accounts,
		...(unattached_fenced_profiles.length > 0 ? { unattached_fenced_profiles } : {}),
		...(unattached_held_profiles.length > 0 ? { unattached_held_profiles } : {}),
		current_user_id: locals.user.id,
		identityBackup,
		password_enabled: methods.password_enabled,
		has_oidc_identity: hasOidcIdentity,
		enrollment_verified: enrollmentVerified,
		recent_auth_verified: recentAuthVerified,
		enrollConfirmed: url?.searchParams.get('enroll') === '1',
		enrollError: parseEnrollError(url?.searchParams.get('enroll_error') ?? null)
	};
};

export const actions: Actions = {
	create: async ({ request, setHeaders, url }) => {
		const form = await request.formData();
		const username = String(form.get('username') || '').trim();
		const display_name = String(form.get('display_name') || '').trim();
		const hasPasswordField = form.has('password');
		const password = String(form.get('password') || '');
		const rawRole = String(form.get('role') || 'user');
		const role = rawRole === 'admin' ? 'admin' : 'user';
		const values = { username, display_name, role };
		const fieldErrors: Record<string, string> = {};
		if (!username || username.length > 160 || hasControlCharacters(username)) {
			fieldErrors.username = 'Enter a valid username.';
		} else if (username.toLowerCase().startsWith('oidc:')) {
			fieldErrors.username = "Usernames cannot start with 'oidc:'.";
		}
		if (display_name.length > 160) {
			fieldErrors.display_name = 'Use 160 characters or fewer.';
		}
		if (hasPasswordField && password.length > 0 && (password.length < 12 || password.length > 1024)) {
			fieldErrors.password = 'Use a password between 12 and 1024 characters.';
		}
		if (rawRole !== 'user' && rawRole !== 'admin') {
			fieldErrors.role = 'Choose a valid account role.';
		}
		if (Object.keys(fieldErrors).length > 0) {
			return fail(400, {
				formId: 'create',
				message: Object.values(fieldErrors)[0]!,
				error: true as const,
				fieldErrors,
				values
			});
		}
		try {
			const payload =
				hasPasswordField && password.length > 0
					? { username, display_name, password, role }
					: { username, display_name, role };
			const created = await engine<{
				id?: string;
				username?: string;
				setup_link?: SetupLinkPayload;
			}>('/admin/accounts', { method: 'POST', body: JSON.stringify(payload) });
			if (created?.setup_link?.token) {
				const built = buildSetupLinkUrl(created.setup_link.token, url);
				return {
					formId: 'create',
					message: `Profile for ${username} created. Copy the single-use setup link below.`,
					setupLink: {
						url: built.url,
						expiresAt: created.setup_link.expires_at,
						purpose: created.setup_link.purpose,
						accountId: created.id ?? '',
						username: created.username ?? username,
						isLocalhost: built.isLocalhost
					}
				};
			}
			return { formId: 'create', message: `Profile for ${username} created.` };
		} catch (error) {
			const status = error instanceof EngineError ? error.status : 503;
			const msg = error instanceof Error ? error.message : 'Account operation failed.';
			const mappedFieldErrors: Record<string, string> =
				status === 409 || (status === 400 && /username/i.test(msg))
					? { username: msg }
					: status === 400 && /password/i.test(msg)
						? { password: msg }
						: status === 400 && /role/i.test(msg)
							? { role: msg }
							: {};
			return failure('create', error, setHeaders, mappedFieldErrors, values);
		}
	},
	generateSetupLink: async (event) => {
		const { request, url } = event;
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const formId = account_id ? `generateSetupLink-${account_id}` : 'generateSetupLink';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId,
			requireCurrentPassword: true,
			fallbackMessage: 'Account operation failed.',
			execute: (current_password) =>
				engine<{
					account_id: string;
					username: string;
					display_name: string;
					purpose: 'invite' | 'reset';
					token: string;
					expires_at: string;
				}>(`/admin/accounts/${encodeURIComponent(account_id)}/setup-link`, {
					method: 'POST',
					body: JSON.stringify(current_password ? { current_password } : {})
				})
		});
		if (!outcome.ok) return outcome.failure;
		const result = outcome.data;
		const built = buildSetupLinkUrl(result.token, url);
		return {
			formId,
			message:
				result.purpose === 'invite'
					? 'Invite link generated; any prior unused link was revoked.'
					: 'Reset link generated; active sessions and prior unused links were revoked.',
			setupLink: {
				url: built.url,
				expiresAt: result.expires_at,
				purpose: result.purpose,
				accountId: result.account_id,
				username: result.username,
				isLocalhost: built.isLocalhost
			}
		};
	},
	revokeSetupLink: async ({ request, setHeaders }) => {
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const formId = account_id ? `revokeSetupLink-${account_id}` : 'revokeSetupLink';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		try {
			await engine(`/admin/accounts/${encodeURIComponent(account_id)}/setup-link`, {
				method: 'DELETE'
			});
			return { formId, message: 'Pending setup link revoked.' };
		} catch (error) {
			return failure(formId, error, setHeaders);
		}
	},
	setStatus: async ({ request, setHeaders }) => {
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const status = form.get('status') === 'active' ? 'active' : 'disabled';
		const formId = account_id ? `setStatus-${account_id}` : 'setStatus';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		try {
			await engine(`/admin/accounts/${encodeURIComponent(account_id)}/status`, { method: 'PUT', body: JSON.stringify({ status }) });
			return { formId, message: status === 'active' ? 'Account enabled.' : 'Account disabled.' };
		} catch (error) { return failure(formId, error, setHeaders); }
	},
	resetPassword: async ({ request, setHeaders }) => {
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const password = String(form.get('password') || '');
		const formId = account_id ? `resetPassword-${account_id}` : 'resetPassword';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		if (password.length < 12 || password.length > 1024) {
			return fail(400, {
				formId,
				message: 'Use a password between 12 and 1024 characters.',
				error: true as const,
				fieldErrors: { password: 'Use a password between 12 and 1024 characters.' }
			});
		}
		try {
			await engine(`/admin/accounts/${encodeURIComponent(account_id)}/password`, { method: 'POST', body: JSON.stringify({ password }) });
			return { formId, message: 'Password reset; previous sessions were signed out.' };
		} catch (error) {
			const msg = error instanceof Error ? error.message : 'Account operation failed.';
			const mappedFieldErrors: Record<string, string> =
				error instanceof EngineError && error.status === 400 && /password/i.test(msg)
					? { password: msg }
					: {};
			return failure(formId, error, setHeaders, mappedFieldErrors);
		}
	},
	unlock: async ({ request, setHeaders }) => {
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const formId = account_id ? `unlock-${account_id}` : 'unlock';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		try {
			const result = await engine<{
				unlocked: boolean;
				username: string;
				has_local_username?: boolean;
				display_name?: string;
				cleared_attempts: number;
			}>(`/admin/accounts/${encodeURIComponent(account_id)}/unlock`, {
				method: 'POST',
				body: '{}'
			});
			const hasLocal =
				typeof result.has_local_username === 'boolean'
					? result.has_local_username
					: Boolean(result.username.trim()) &&
						!result.username.trim().toLowerCase().startsWith('oidc:');
			const label = hasLocal ? result.username : result.display_name?.trim() || 'SSO-only account';
			return {
				formId,
				message:
					result.cleared_attempts > 0
						? `Unlocked ${label} (${result.cleared_attempts} failed sign-in attempt${result.cleared_attempts === 1 ? '' : 's'} cleared).`
						: `Sign-in lockouts cleared for ${label}.`
			};
		} catch (error) {
			return failure(formId, error, setHeaders);
		}
	},
	deleteAccount: async (event) => {
		const { request, locals } = event;
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const confirm_username = String(form.get('confirm_username') || '').trim();
		const formId = account_id ? `deleteAccount-${account_id}` : 'deleteAccount';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		const isOtherAccount = account_id !== locals?.user?.id;
		const fieldErrors: Record<string, string> = {};
		if (isOtherAccount && !confirm_username) {
			fieldErrors.confirm_username = 'Type the username to confirm deleting this account.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId,
			requireCurrentPassword: isOtherAccount,
			fieldErrors,
			validationMessage: (errors) => errors.confirm_username ?? errors.current_password!,
			fallbackMessage: 'Account operation failed.',
			errorMatchers: [
				{ status: 400, pattern: /confirm deleting this account/i, field: 'confirm_username' }
			],
			execute: (current_password) =>
				engine<{
					username?: string;
					has_local_username?: boolean;
					display_name?: string;
				}>(
					`/admin/accounts/${encodeURIComponent(account_id)}`,
					{
						method: 'DELETE',
						body: JSON.stringify({
							confirm_username: confirm_username || undefined,
							current_password
						})
					},
					10 * 60_000
				)
		});
		if (!outcome.ok) return outcome.failure;
		const deleted = outcome.data;
		const deletedHasLocal =
			typeof deleted.has_local_username === 'boolean'
				? deleted.has_local_username
				: Boolean(deleted.username?.trim()) &&
					!deleted.username!.trim().toLowerCase().startsWith('oidc:');
		const deletedLabel = deletedHasLocal
			? deleted.username || confirm_username
			: deleted.display_name?.trim() || 'SSO-only account';
		return {
			formId: 'deleteAccount',
			message: `Account ${deletedLabel} deleted.`
		};
	},
	setRole: async (event) => {
		const { request, cookies, locals, url } = event;
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const role = String(form.get('role') || '').trim();
		const confirm_username = String(form.get('confirm_username') || '').trim();
		const formId = account_id ? `setRole-${account_id}` : 'setRole';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		if (role !== 'user' && role !== 'admin') {
			return fail(400, {
				formId,
				message: 'Choose a valid account role.',
				error: true as const,
				fieldErrors: { role: 'Choose a valid account role.' }
			});
		}
		const fieldErrors: Record<string, string> = {};
		if (role === 'user' && !confirm_username) {
			fieldErrors.confirm_username =
				'Type the account identifier to confirm demoting this administrator.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId,
			requireCurrentPassword: true,
			fieldErrors,
			validationMessage: (errors) =>
				errors.confirm_username ?? errors.current_password ?? 'Account role could not be updated.',
			fallbackMessage: 'Account role could not be updated.',
			errorMatchers: [
				{
					status: 400,
					pattern: /confirm demoting this administrator/i,
					field: 'confirm_username'
				}
			],
			execute: (current_password) =>
				engine<{
					updated: boolean;
					account_id: string;
					username: string;
					has_local_username?: boolean;
					display_name?: string;
					role: 'user' | 'admin';
					previous_role?: 'user' | 'admin';
					revoked_sessions?: number;
					session_token?: string;
					max_age?: number;
				}>(`/admin/accounts/${encodeURIComponent(account_id)}/role`, {
					method: 'PUT',
					body: JSON.stringify({
						role,
						current_password,
						...(confirm_username ? { confirm_username } : {})
					})
				})
		});
		if (!outcome.ok) return outcome.failure;
		const updated = outcome.data;
		if (updated.session_token && typeof updated.max_age === 'number') {
			cookies.set(
				SESSION_COOKIE,
				updated.session_token,
				sessionCookieOptions(url, updated.max_age)
			);
			setCurrentSessionToken(updated.session_token);
			if (locals?.user && locals.user.id === account_id) {
				locals.user = { ...locals.user, role: updated.role };
				if (updated.role !== 'admin') {
					throw redirect(303, '/account');
				}
			}
		}
		const hasLocal =
			typeof updated.has_local_username === 'boolean'
				? updated.has_local_username
				: Boolean(updated.username.trim()) &&
					!updated.username.trim().toLowerCase().startsWith('oidc:');
		const label = hasLocal
			? updated.username
			: updated.display_name?.trim() || 'SSO-only account';
		return {
			formId,
			message:
				updated.role === 'admin'
					? `${label} is now an administrator.`
					: `${label} is now a reader.`
		};
	},
	confirmReauth: async (event) => {
		const form = await event.request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const formId = account_id ? `confirmReauth-${account_id}` : 'confirmReauth';
		const rawPassword = form.get('current_password');
		const fieldErrors: Record<string, string> = {};
		if (typeof rawPassword !== 'string' || !rawPassword) {
			fieldErrors.current_password = 'Enter your current password.';
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId,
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
			formId,
			...(account_id ? { accountId: account_id } : {}),
			recentAuthVerified: true as const,
			message: 'Password confirmed for the next 10 minutes.'
		};
	},
	revokeUserSession: async (event) => {
		const { request, locals } = event;
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const session_id = String(form.get('session_id') || '').trim();
		const formId = account_id ? `revokeUserSession-${account_id}` : 'revokeUserSession';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		if (account_id === locals?.user?.id) {
			return fail(400, {
				formId,
				message: 'Use Account settings to manage your own sessions.',
				error: true as const,
				fieldErrors: {}
			});
		}
		if (!session_id || session_id.length > 128 || !/^[A-Za-z0-9_-]+$/.test(session_id)) {
			return fail(400, {
				formId,
				message: 'Choose a valid active session.',
				error: true as const,
				fieldErrors: {}
			});
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId,
			requireCurrentPassword: true,
			fallbackMessage: 'Session could not be signed out.',
			execute: (current_password) =>
				engine<{
					revoked?: boolean;
					account_id?: string;
					session_id?: string;
					client_label?: string;
				}>(
					`/admin/accounts/${encodeURIComponent(account_id)}/sessions/${encodeURIComponent(session_id)}`,
					{
						method: 'DELETE',
						body: JSON.stringify(current_password ? { current_password } : {})
					}
				)
		});
		if (!outcome.ok) return outcome.failure;
		const clientLabel = outcome.data?.client_label?.trim();
		return {
			formId,
			accountId: account_id,
			revokedSessionId: session_id,
			message: clientLabel ? `Signed out ${clientLabel}.` : 'Session signed out.'
		};
	},
	revokeAllUserSessions: async (event) => {
		const { request, locals } = event;
		const form = await request.formData();
		const account_id = String(form.get('account_id') || '').trim();
		const formId = account_id
			? `revokeAllUserSessions-${account_id}`
			: 'revokeAllUserSessions';
		if (!account_id) {
			return fail(400, {
				formId,
				message: 'Choose a valid account.',
				error: true as const,
				fieldErrors: {}
			});
		}
		if (account_id === locals?.user?.id) {
			return fail(400, {
				formId,
				message: 'Use Account settings to manage your own sessions.',
				error: true as const,
				fieldErrors: {}
			});
		}
		const outcome = await runPasswordConfirmedAction({
			event,
			form,
			formId,
			requireCurrentPassword: true,
			fallbackMessage: 'Active sessions could not be signed out.',
			execute: (current_password) =>
				engine<{
					revoked?: boolean;
					account_id?: string;
					revoked_count?: number;
				}>(`/admin/accounts/${encodeURIComponent(account_id)}/sessions/revoke-all`, {
					method: 'POST',
					body: JSON.stringify(current_password ? { current_password } : {})
				})
		});
		if (!outcome.ok) return outcome.failure;
		const count = typeof outcome.data?.revoked_count === 'number' ? outcome.data.revoked_count : 0;
		const message =
			count === 1
				? 'Signed out 1 active session.'
				: count > 1
					? `Signed out ${count} active sessions.`
					: 'All active sessions signed out.';
		return {
			formId,
			accountId: account_id,
			revokedAll: true as const,
			revokedCount: count,
			message
		};
	},
	createAuthBackup: async ({ setHeaders }) => {
		try {
			const result = await engine<{
				backup: { id: string; created_at: string; size_bytes: number };
			}>(
				'/admin/auth-backups/create',
				{ method: 'POST', body: '{}' },
				10 * 60_000
			);
			return {
				formId: 'createAuthBackup',
				backupId: result.backup.id,
				message: `Account registry snapshot ${result.backup.id} created.`
			};
		} catch (error) {
			return failure('createAuthBackup', error, setHeaders);
		}
	}
};
