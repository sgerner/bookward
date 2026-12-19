import { randomUUID } from 'node:crypto';
import { render } from 'svelte/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PageData } from './$types';

const { engine } = vi.hoisted(() => ({
	engine: vi.fn()
}));

vi.mock('#lib/server/engine.js', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/server/engine.js')>();
	return {
		...actual,
		engine
	};
});

import {
	ENGINE_UNAVAILABLE_MESSAGE,
	EngineError,
	IDENTITY_BACKUP_FAILED_MESSAGE
} from '#lib/server/engine.js';
import {
	currentClientIp,
	currentSessionToken,
	withSessionToken
} from '#lib/server/request-context.js';
import { actions, load } from './+page.server';
import AdminPage from './+page.svelte';

describe('admin page loader', () => {
	beforeEach(() => engine.mockReset());
	afterEach(() => engine.mockReset());

	it('throws HTTP 503 instead of redirecting when hooks report an engine outage', async () => {
		await expect(
			load({
				locals: { engineUnavailable: true }
			} as never)
		).rejects.toMatchObject({ status: 503 });
		expect(engine).not.toHaveBeenCalled();
	});

	it('converts upstream /admin/accounts failures to HTTP 503', async () => {
		engine.mockImplementation(async () => {
			throw new Error('upstream offline');
		});

		await expect(
			load({
				locals: {
					user: {
						id: 'admin-1',
						profile_id: 'admin-profile',
						username: 'admin',
						display_name: 'Admin',
						role: 'admin',
						must_change_password: false
					}
				}
			} as never)
		).rejects.toMatchObject({ status: 503 });
	});
});

const makeLongInput = () => randomUUID();
const makeShortInput = () => randomUUID().slice(0, 8);

function makeRequest(fields: Record<string, string>) {
	const body = new URLSearchParams(fields);
	return new Request('https://bookward.test/admin', {
		method: 'POST',
		headers: { 'content-type': 'application/x-www-form-urlencoded' },
		body
	});
}

function assertNoPasswordEcho(result: unknown, submitted: string) {
	const payload = (result as { data?: Record<string, unknown> })?.data ?? result;
	expect(payload).not.toHaveProperty('password');
	expect(payload).not.toHaveProperty('current_password');
	if (payload && typeof payload === 'object' && 'values' in payload && payload.values) {
		expect(payload.values).not.toHaveProperty('password');
		expect(payload.values).not.toHaveProperty('current_password');
	}
	expect(JSON.stringify(result)).not.toContain(submitted);
}

describe('admin identity backup recovery hold', () => {
	beforeEach(() => {
		engine.mockReset();
	});

	it('loads read-only identity recovery hold status with CLI release guidance and exposes no browser dismiss action', async () => {
		const accounts = {
			accounts: [
				{
					id: 'admin-1',
					profile_id: 'legacy',
					username: 'owner',
					display_name: 'Owner',
					role: 'admin',
					status: 'active'
				}
			]
		};
		const identityBackup = {
			enabled: true,
			interval_hours: 24,
			retention_count: 7,
			recovery_hold: true,
			recovery_hold_at: '2026-11-21T20:00:00+00:00',
			last_success_at: '2026-11-20T19:00:00+00:00',
			last_attempt_at: null,
			last_error: null,
			last_restore_at: null,
			backups: [
				{
					id: 'bookward-auth-20261120T190000Z-aaaa1111',
					created_at: '2026-11-20T19:00:00+00:00',
					size_bytes: 32768
				},
				{
					id: 'bookward-auth-20261119T190000Z-bbbb2222',
					created_at: '2026-11-19T19:00:00+00:00',
					size_bytes: 30720
				}
			]
		};

		engine.mockImplementation((path: string) =>
			Promise.resolve(
				path.includes('/admin/auth-backups')
					? identityBackup
					: path.includes('/auth/identities')
						? { password_enabled: true }
						: accounts
			)
		);

		const data = (await load({
			locals: {
				user: {
					id: 'admin-1',
					profile_id: 'legacy',
					username: 'owner',
					display_name: 'Owner',
					role: 'admin',
					must_change_password: false
				}
			}
		} as never)) as Omit<PageData, 'user'>;

		expect(data.identityBackup?.recovery_hold).toBe(true);
		expect(data.identityBackup?.backups[0].id).toBe(
			'bookward-auth-20261120T190000Z-aaaa1111'
		);
		expect('dismissIdentityHold' in actions).toBe(false);

		const rendered = render(AdminPage, {
			props: {
				data: {
					...data,
					user: {
						id: 'admin-1',
						profile_id: 'legacy',
						username: 'owner',
						display_name: 'Owner',
						role: 'admin',
						must_change_password: false
					}
				},
				form: null
			}
		});
		expect(rendered.body).toContain('Scheduled identity-registry snapshots and retention pruning are paused');
		expect(rendered.body).toContain(
			'Recovery hold active — scheduled identity backups are paused'
		);
		expect(rendered.body).toContain(
			'afterword_engine.auth_admin release-hold auth --confirm'
		);
		expect(rendered.body).not.toContain('?/dismissIdentityHold');
		expect(rendered.body).not.toContain('identityBackupId');

		const unreadableRendered = render(AdminPage, {
			props: {
				data: {
					...data,
					identityBackup: {
						...identityBackup,
						recovery_hold: true,
						recovery_hold_at: null,
						last_error: 'Identity backup status is temporarily unavailable.'
					},
					user: {
						id: 'admin-1',
						profile_id: 'legacy',
						username: 'owner',
						display_name: 'Owner',
						role: 'admin',
						must_change_password: false
					}
				},
				form: null
			}
		});
		expect(unreadableRendered.body).toContain('Scheduled identity-registry snapshots and retention pruning are paused');
		expect(unreadableRendered.body).toContain(
			'Scheduled identity backups paused — recovery hold status could not be read'
		);
		expect(unreadableRendered.body).toContain(
			'Bookward could not read recovery-hold status from the account registry'
		);
		expect(unreadableRendered.body).not.toContain(
			'Recovery hold active — scheduled identity backups are paused'
		);
		expect(unreadableRendered.body).not.toContain('?/dismissIdentityHold');
	});
});

describe('admin page load and actions', () => {
	beforeEach(() => {
		engine.mockReset();
	});

	it('loads accounts, identity backup status, and admin password_enabled flag', async () => {
		engine
			.mockResolvedValueOnce({ accounts: [{ id: 'admin-1', username: 'owner' }] })
			.mockResolvedValueOnce({ enabled: true, interval_hours: 24, backups: [] })
			.mockResolvedValueOnce({ password_enabled: true });

		const loaded = await load({
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(loaded).toMatchObject({
			current_user_id: 'admin-1',
			password_enabled: true,
			enrollConfirmed: false,
			enrollError: false
		});
	});

	it('parses enroll_error query parameters via the shared enrollment parser and detects enroll=1 confirmation', async () => {
		const validCodes = [
			'1',
			'no_identity',
			'mismatch',
			'stale_auth',
			'expired',
			'rate_limited',
			'callback_https',
			'issuer_https',
			'misconfigured',
			'provider_error',
			'unavailable'
		] as const;

		for (const code of validCodes) {
			engine
				.mockResolvedValueOnce({ accounts: [{ id: 'admin-1', username: 'owner' }] })
				.mockResolvedValueOnce(null)
				.mockResolvedValueOnce({ password_enabled: false });

			const loaded = await load({
				locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
				url: new URL(`https://bookward.test/admin?enroll_error=${encodeURIComponent(code)}`)
			} as never);
			expect(loaded).toMatchObject({
				enrollConfirmed: false,
				enrollError: code
			});
		}

		engine
			.mockResolvedValueOnce({ accounts: [{ id: 'admin-1', username: 'owner' }] })
			.mockResolvedValueOnce(null)
			.mockResolvedValueOnce({ password_enabled: false });
		const unknownError = await load({
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
			url: new URL('https://bookward.test/admin?enroll_error=unexpected_code')
		} as never);
		expect(unknownError).toMatchObject({
			enrollConfirmed: false,
			enrollError: '1'
		});

		engine
			.mockResolvedValueOnce({ accounts: [{ id: 'admin-1', username: 'owner' }] })
			.mockResolvedValueOnce(null)
			.mockResolvedValueOnce({ password_enabled: false });
		const blankError = await load({
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
			url: new URL('https://bookward.test/admin?enroll_error=%20%20')
		} as never);
		expect(blankError).toMatchObject({
			enrollConfirmed: false,
			enrollError: false
		});

		engine
			.mockResolvedValueOnce({ accounts: [{ id: 'admin-1', username: 'owner' }] })
			.mockResolvedValueOnce(null)
			.mockResolvedValueOnce({ password_enabled: false, recent_auth_verified: true });
		const confirmed = await load({
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
			url: new URL('https://bookward.test/admin?enroll=1')
		} as never);
		expect(confirmed).toMatchObject({
			enrollConfirmed: true,
			enrollError: false,
			recent_auth_verified: true
		});
	});

	it('returns fieldErrors, preserves non-secret values, and never echoes password when creating an account with invalid fields', async () => {
		const shortCandidate = makeShortInput();
		const body = new FormData();
		body.set('username', '');
		body.set('display_name', 'Reader One');
		body.set('password', shortCandidate);
		body.set('role', 'admin');
		const result = await actions.create!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body })
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'create',
				error: true,
				fieldErrors: {
					username: 'Enter a valid username.',
					password: 'Use a password between 12 and 1024 characters.'
				},
				values: {
					username: '',
					display_name: 'Reader One',
					role: 'admin'
				}
			}
		});
		assertNoPasswordEcho(result, shortCandidate);
		expect(engine).not.toHaveBeenCalled();
	});

	it('maps duplicate username 409 conflicts to create.username, preserves non-secret values, and never echoes password', async () => {
		engine.mockRejectedValueOnce(new EngineError('Username is already taken.', 409));
		const tempCandidate = makeLongInput();
		const body = new FormData();
		body.set('username', 'alice');
		body.set('display_name', 'Alice Reader');
		body.set('password', tempCandidate);
		body.set('role', 'user');
		const result = await actions.create!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body })
		} as never);

		expect(result).toMatchObject({
			status: 409,
			data: {
				formId: 'create',
				fieldErrors: { username: 'Username is already taken.' },
				values: { username: 'alice', display_name: 'Alice Reader', role: 'user' }
			}
		});
		assertNoPasswordEcho(result, tempCandidate);
	});

	it('rejects oidc:-prefixed usernames in create with structured fieldErrors without echoing password', async () => {
		const tempCandidate = makeLongInput();
		const body = new FormData();
		body.set('username', 'oidc:reserved');
		body.set('display_name', 'Reserved Reader');
		body.set('password', tempCandidate);
		body.set('role', 'user');
		const result = await actions.create!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body })
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'create',
				error: true,
				fieldErrors: { username: "Usernames cannot start with 'oidc:'." },
				values: { username: 'oidc:reserved', display_name: 'Reserved Reader', role: 'user' }
			}
		});
		assertNoPasswordEcho(result, tempCandidate);
		expect(engine).not.toHaveBeenCalled();
	});

	it('scopes resetPassword validation and engine errors to the submitted account row without echoing password', async () => {
		const shortCandidate = makeShortInput();
		const body = new FormData();
		body.set('account_id', 'acct-42');
		body.set('password', shortCandidate);
		const validationResult = await actions.resetPassword!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body })
		} as never);

		expect(validationResult).toMatchObject({
			status: 400,
			data: {
				formId: 'resetPassword-acct-42',
				error: true,
				fieldErrors: {
					password: 'Use a password between 12 and 1024 characters.'
				}
			}
		});
		assertNoPasswordEcho(validationResult, shortCandidate);
		expect(engine).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(new EngineError('Account does not have a local username.', 400));
		const fullCandidate = makeLongInput();
		const engineBody = new FormData();
		engineBody.set('account_id', 'acct-42');
		engineBody.set('password', fullCandidate);
		const engineCallResult = await actions.resetPassword!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body: engineBody })
		} as never);

		expect(engineCallResult).toMatchObject({
			status: 400,
			data: {
				formId: 'resetPassword-acct-42',
				error: true,
				fieldErrors: {}
			}
		});
		assertNoPasswordEcho(engineCallResult, fullCandidate);
	});

	it('scopes setStatus failures to the submitted account row and handles missing or blank account_id cleanly', async () => {
		const blankStatusBody = new FormData();
		blankStatusBody.set('account_id', '   ');
		blankStatusBody.set('status', 'disabled');
		const blankStatusResult = await actions.setStatus!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body: blankStatusBody })
		} as never);

		expect(blankStatusResult).toMatchObject({
			status: 400,
			data: {
				formId: 'setStatus',
				error: true,
				message: 'Choose a valid account.'
			}
		});
		expect(engine).not.toHaveBeenCalled();

		const blankResetCandidate = makeLongInput();
		const blankResetBody = new FormData();
		blankResetBody.set('account_id', '   ');
		blankResetBody.set('password', blankResetCandidate);
		const blankResetResult = await actions.resetPassword!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body: blankResetBody })
		} as never);

		expect(blankResetResult).toMatchObject({
			status: 400,
			data: {
				formId: 'resetPassword',
				error: true,
				message: 'Choose a valid account.'
			}
		});
		assertNoPasswordEcho(blankResetResult, blankResetCandidate);
		expect(engine).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(new EngineError('Cannot disable the last active administrator.', 400));
		const body = new FormData();
		body.set('account_id', 'acct-99');
		body.set('status', 'disabled');
		const result = await actions.setStatus!({
			request: new Request('https://bookward.test/admin', { method: 'POST', body })
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'setStatus-acct-99',
				error: true,
				message: 'Cannot disable the last active administrator.'
			}
		});

		engine.mockResolvedValueOnce({ updated: true, status: 'disabled' });
		const disabled = await actions.setStatus!({
			request: makeRequest({ account_id: 'reader-2', status: 'disabled' })
		} as never);
		expect(disabled).toEqual({ formId: 'setStatus-reader-2', message: 'Account disabled.' });
	});

	it('validates username confirmation, scopes errors to the target account row, and deletes target accounts without echoing passwords', async () => {
		const locals = { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } };
		const adminCandidate = makeLongInput();
		const wrongCandidate = makeLongInput();

		const missingUsername = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'reader-2',
				confirm_username: '',
				current_password: adminCandidate
			}),
			locals
		} as never);
		expect(missingUsername).toMatchObject({
			status: 400,
			data: {
				formId: 'deleteAccount-reader-2',
				error: true,
				message: expect.stringContaining('username'),
				fieldErrors: {
					confirm_username: 'Type the username to confirm deleting this account.'
				}
			}
		});
		assertNoPasswordEcho(missingUsername, adminCandidate);
		expect(engine).not.toHaveBeenCalled();

		const bothBlank = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'reader-2',
				confirm_username: '',
				current_password: ''
			}),
			locals
		} as never);
		expect(bothBlank).toMatchObject({
			status: 400,
			data: {
				formId: 'deleteAccount-reader-2',
				error: true,
				message: 'Type the username to confirm deleting this account.',
				fieldErrors: {
					confirm_username: 'Type the username to confirm deleting this account.',
					current_password: 'Enter your current password.'
				}
			}
		});
		expect(engine).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(new EngineError('Current password is incorrect', 401));
		const wrongPassword = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'reader-2',
				confirm_username: 'alice',
				current_password: wrongCandidate
			}),
			locals
		} as never);
		expect(wrongPassword).toMatchObject({
			status: 401,
			data: {
				formId: 'deleteAccount-reader-2',
				error: true,
				message: 'Current password is incorrect',
				fieldErrors: {
					current_password: 'Current password is incorrect'
				}
			}
		});
		assertNoPasswordEcho(wrongPassword, wrongCandidate);

		const lockoutHeaders = vi.fn();
		const lockoutCandidate = makeLongInput();
		engine.mockRejectedValueOnce(new EngineError('Too many failed attempts.', 429, 840));
		const lockedOut = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'reader-2',
				confirm_username: 'alice',
				current_password: lockoutCandidate
			}),
			locals,
			setHeaders: lockoutHeaders,
			getClientAddress: () => '198.51.100.91'
		} as never);
		expect(lockoutHeaders).toHaveBeenCalledWith({ 'retry-after': '840' });
		expect(lockedOut).toEqual({
			status: 429,
			data: {
				formId: 'deleteAccount-reader-2',
				error: true,
				rateLimited: true,
				retryAfterSeconds: 840,
				fieldErrors: {},
				message: 'Too many password attempts. Wait 14 minutes before trying again.'
			}
		});
		assertNoPasswordEcho(lockedOut, lockoutCandidate);

		let seenAdminIp: string | undefined;
		let seenAdminSession: string | undefined;
		engine.mockImplementationOnce(async () => {
			seenAdminIp = currentClientIp();
			seenAdminSession = currentSessionToken();
			return { deleted: true, username: 'alice' };
		});
		const deleted = await withSessionToken('admin-session-token', () =>
			actions.deleteAccount!({
				request: makeRequest({
					account_id: 'reader-2',
					confirm_username: 'alice',
					current_password: adminCandidate
				}),
				locals,
				getClientAddress: () => '198.51.100.91'
			} as never)
		);
		expect(seenAdminIp).toBe('198.51.100.91');
		expect(seenAdminSession).toBe('admin-session-token');
		expect(engine).toHaveBeenLastCalledWith(
			'/admin/accounts/reader-2',
			{
				method: 'DELETE',
				body: JSON.stringify({
					confirm_username: 'alice',
					current_password: adminCandidate
				})
			},
			600_000
		);
		expect(deleted).toEqual({
			formId: 'deleteAccount',
			message: 'Account alice deleted.'
		});

		engine.mockResolvedValueOnce({
			deleted: true,
			username: 'oidc:deadbeefcafebabe1234567890',
			has_local_username: false,
			display_name: 'SSO Reader'
		});
		const deletedSso = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'sso-2',
				confirm_username: 'SSO Reader',
				current_password: adminCandidate
			}),
			locals
		} as never);
		expect(deletedSso).toEqual({
			formId: 'deleteAccount',
			message: 'Account SSO Reader deleted.'
		});
	});

	it('surfaces engine errors when attempting to delete self or sole administrator', async () => {
		const locals = { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } };
		const adminCandidate = makeLongInput();
		engine.mockRejectedValueOnce(
			new EngineError('Use Account settings to delete your own account', 400)
		);

		const selfDelete = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'admin-1',
				confirm_username: 'owner',
				current_password: adminCandidate
			}),
			locals
		} as never);
		expect(selfDelete).toMatchObject({
			status: 400,
			data: {
				formId: 'deleteAccount-admin-1',
				error: true,
				message: 'Use Account settings to delete your own account',
				fieldErrors: {}
			}
		});
		assertNoPasswordEcho(selfDelete, adminCandidate);

		engine.mockRejectedValueOnce(
			new EngineError('Use Account settings to delete your own account', 400)
		);
		const blankSelfDelete = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'admin-1',
				confirm_username: '',
				current_password: ''
			}),
			locals
		} as never);
		expect(blankSelfDelete).toMatchObject({
			status: 400,
			data: {
				formId: 'deleteAccount-admin-1',
				error: true,
				message: 'Use Account settings to delete your own account',
				fieldErrors: {}
			}
		});

		engine.mockRejectedValueOnce(
			new EngineError(
				'Account access was revoked, but profile cleanup could not complete immediately. Retry deleting this account or wait for background cleanup.',
				503
			)
		);
		const deferredCleanup = await actions.deleteAccount!({
			request: makeRequest({
				account_id: 'reader-2',
				confirm_username: 'alice',
				current_password: adminCandidate
			}),
			locals
		} as never);
		expect(deferredCleanup).toMatchObject({
			status: 503,
			data: {
				formId: 'deleteAccount-reader-2',
				error: true,
				message:
					'Account access was revoked, but profile cleanup could not complete immediately. Retry deleting this account or wait for background cleanup.',
				fieldErrors: {}
			}
		});
		assertNoPasswordEcho(deferredCleanup, adminCandidate);
	});

	it('maps a 404 unlock target through failure() with per-row formId, error=true, and exact status', async () => {
		engine.mockRejectedValueOnce(new EngineError('Account not found.', 404));
		const form = new FormData();
		form.set('account_id', 'missing-account-id');

		const result = await actions.unlock({
			request: new Request('https://bookward.test/admin?/unlock', {
				method: 'POST',
				body: form
			})
		} as never);

		expect(engine).toHaveBeenCalledWith('/admin/accounts/missing-account-id/unlock', {
			method: 'POST',
			body: '{}'
		});
		expect(result).toEqual({
			status: 404,
			data: {
				formId: 'unlock-missing-account-id',
				message: 'Account not found.',
				error: true,
				fieldErrors: {}
			}
		});
	});

	it('rejects blank account_id with 400 and maps unexpected network errors to 503', async () => {
		const blankForm = new FormData();
		blankForm.set('account_id', '   ');
		const blankResult = await actions.unlock({
			request: new Request('https://bookward.test/admin?/unlock', {
				method: 'POST',
				body: blankForm
			})
		} as never);
		expect(blankResult).toEqual({
			status: 400,
			data: {
				formId: 'unlock',
				message: 'Choose a valid account.',
				error: true,
				fieldErrors: {}
			}
		});
		expect(engine).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(new TypeError('fetch failed'));
		const errorForm = new FormData();
		errorForm.set('account_id', 'acc-1');
		const networkResult = await actions.unlock({
			request: new Request('https://bookward.test/admin?/unlock', {
				method: 'POST',
				body: errorForm
			})
		} as never);
		expect(networkResult).toEqual({
			status: 503,
			data: {
				formId: 'unlock-acc-1',
				message: 'fetch failed',
				error: true,
				fieldErrors: {}
			}
		});
	});

	it('formats per-row unlock confirmation messages when attempts were cleared or already zero', async () => {
		engine.mockResolvedValueOnce({ unlocked: true, username: 'reader', cleared_attempts: 10 });
		const form = new FormData();
		form.set('account_id', 'acc-reader');
		const unlocked = await actions.unlock({
			request: new Request('https://bookward.test/admin?/unlock', {
				method: 'POST',
				body: form
			})
		} as never);
		expect(unlocked).toEqual({
			formId: 'unlock-acc-reader',
			message: 'Unlocked reader (10 failed sign-in attempts cleared).'
		});

		engine.mockResolvedValueOnce({ unlocked: true, username: 'reader', cleared_attempts: 0 });
		const zeroForm = new FormData();
		zeroForm.set('account_id', 'acc-reader');
		const zeroUnlocked = await actions.unlock({
			request: new Request('https://bookward.test/admin?/unlock', {
				method: 'POST',
				body: zeroForm
			})
		} as never);
		expect(zeroUnlocked).toEqual({
			formId: 'unlock-acc-reader',
			message: 'Sign-in lockouts cleared for reader.'
		});

		engine.mockResolvedValueOnce({
			unlocked: true,
			username: 'oidc:deadbeefcafebabe1234567890',
			has_local_username: false,
			display_name: 'SSO Reader',
			cleared_attempts: 3
		});
		const ssoForm = new FormData();
		ssoForm.set('account_id', 'acc-sso');
		const ssoUnlocked = await actions.unlock({
			request: new Request('https://bookward.test/admin?/unlock', {
				method: 'POST',
				body: ssoForm
			})
		} as never);
		expect(ssoUnlocked).toEqual({
			formId: 'unlock-acc-sso',
			message: 'Unlocked SSO Reader (3 failed sign-in attempts cleared).'
		});
	});

	it('forwards Retry-After headers when admin password routes return HTTP 503', async () => {
		const busyMessage = 'Password verification is busy. Try again shortly.';
		const candidate = makeLongInput();

		const createHeaders = vi.fn();
		const createForm = new FormData();
		createForm.set('username', 'newreader');
		createForm.set('display_name', 'New Reader');
		createForm.set('password', candidate);
		createForm.set('role', 'user');
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));
		const createBusy = await actions.create!({
			request: new Request('https://bookward.test/admin?/create', {
				method: 'POST',
				body: createForm
			}),
			setHeaders: createHeaders
		} as never);
		expect(createHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(createBusy).toMatchObject({
			status: 503,
			data: { formId: 'create', error: true, message: busyMessage }
		});
		assertNoPasswordEcho(createBusy, candidate);

		const resetHeaders = vi.fn();
		const resetForm = new FormData();
		resetForm.set('account_id', 'acc-1');
		resetForm.set('password', candidate);
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));
		const resetBusy = await actions.resetPassword!({
			request: new Request('https://bookward.test/admin?/resetPassword', {
				method: 'POST',
				body: resetForm
			}),
			setHeaders: resetHeaders
		} as never);
		expect(resetHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(resetBusy).toMatchObject({
			status: 503,
			data: { formId: 'resetPassword-acc-1', error: true, message: busyMessage }
		});
		assertNoPasswordEcho(resetBusy, candidate);

		const deleteHeaders = vi.fn();
		const deleteForm = new FormData();
		deleteForm.set('account_id', 'acc-1');
		deleteForm.set('confirm_username', 'reader');
		deleteForm.set('current_password', candidate);
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));
		const deleteBusy = await actions.deleteAccount!({
			request: new Request('https://bookward.test/admin?/deleteAccount', {
				method: 'POST',
				body: deleteForm
			}),
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
			setHeaders: deleteHeaders
		} as never);
		expect(deleteHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(deleteBusy).toMatchObject({
			status: 503,
			data: { formId: 'deleteAccount-acc-1', error: true, message: busyMessage }
		});
		assertNoPasswordEcho(deleteBusy, candidate);
	});

	it('creates manual account-registry backups and scopes failures to createAuthBackup', async () => {
		engine.mockResolvedValueOnce({
			backup: {
				id: 'bookward-auth-20261128T220000Z-a1b2c3d4',
				created_at: '2026-11-28T22:00:00+00:00',
				size_bytes: 32768
			},
			status: {
				enabled: true,
				interval_hours: 24,
				backups: []
			}
		});

		const created = await actions.createAuthBackup!({} as never);
		expect(engine).toHaveBeenCalledWith(
			'/admin/auth-backups/create',
			{ method: 'POST', body: '{}' },
			10 * 60_000
		);
		expect(created).toEqual({
			formId: 'createAuthBackup',
			backupId: 'bookward-auth-20261128T220000Z-a1b2c3d4',
			message: 'Account registry snapshot bookward-auth-20261128T220000Z-a1b2c3d4 created.'
		});

		engine.mockRejectedValueOnce(
			new EngineError('Account registry backup is waiting for a pending erasure scrub.', 400)
		);
		const failed = await actions.createAuthBackup!({} as never);
		expect(failed).toMatchObject({
			status: 400,
			data: {
				formId: 'createAuthBackup',
				error: true,
				message: 'Account registry backup is waiting for a pending erasure scrub.'
			}
		});

		engine.mockRejectedValueOnce(new EngineError(IDENTITY_BACKUP_FAILED_MESSAGE, 500));
		const backupFailed = await actions.createAuthBackup!({} as never);
		expect(backupFailed).toMatchObject({
			status: 500,
			data: {
				formId: 'createAuthBackup',
				error: true,
				message: IDENTITY_BACKUP_FAILED_MESSAGE
			}
		});

		engine.mockRejectedValueOnce(new EngineError(ENGINE_UNAVAILABLE_MESSAGE, 503, true));
		const unavailable = await actions.createAuthBackup!({} as never);
		expect(unavailable).toMatchObject({
			status: 503,
			data: {
				formId: 'createAuthBackup',
				error: true,
				message: ENGINE_UNAVAILABLE_MESSAGE
			}
		});
	});

	it('loads restore journal flags as read-only status without a clear action', async () => {
		engine
			.mockResolvedValueOnce({
				accounts: [
					{
						id: 'admin-1',
						profile_id: 'legacy',
						username: 'owner',
						has_restore_journal: false
					},
					{
						id: 'reader-2',
						profile_id: 'prof-2',
						username: 'reader',
						has_restore_journal: true
					}
				],
				unattached_fenced_profiles: [
					{
						profile_id: 'legacy',
						profile_status: 'disabled',
						has_restore_journal: true
					}
				]
			})
			.mockResolvedValueOnce(null)
			.mockResolvedValueOnce({ password_enabled: true });

		const loaded = await load({
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(loaded).toMatchObject({
			accounts: [
				{ id: 'admin-1', has_restore_journal: false },
				{ id: 'reader-2', has_restore_journal: true }
			],
			unattached_fenced_profiles: [
				{
					profile_id: 'legacy',
					profile_status: 'disabled',
					has_restore_journal: true
				}
			]
		});
		expect(actions).not.toHaveProperty('clearRestoreJournal');
	});

	it('loads account recovery holds, unattached held profiles, and paused pruning status without browser release actions', async () => {
		engine
			.mockResolvedValueOnce({
				accounts: [
					{
						id: 'admin-1',
						profile_id: 'legacy',
						username: 'owner',
						has_restore_journal: false,
						has_recovery_hold: false
					},
					{
						id: 'reader-2',
						profile_id: '7f4c91e2b0484d1aa3c95f8102e4b7d1',
						username: 'maya',
						display_name: 'Maya Lin',
						has_restore_journal: false,
						has_recovery_hold: true
					}
				],
				unattached_held_profiles: [
					{
						profile_id: '9b20d4a8e3174c058a6219f04c83e110',
						profile_status: 'unattached',
						has_restore_journal: false,
						has_recovery_hold: true
					}
				]
			})
			.mockResolvedValueOnce({
				enabled: true,
				interval_hours: 24,
				retention_count: 7,
				recovery_hold: false,
				recovery_hold_at: null,
				retention_paused: true,
				last_success_at: '2026-12-04T14:00:00+00:00',
				last_attempt_at: '2026-12-04T14:00:00+00:00',
				last_error: null,
				last_restore_at: null,
				backups: [
					{
						id: 'bookward-auth-20261204T140000Z-a4c91f20',
						created_at: '2026-12-04T14:00:00+00:00',
						size_bytes: 14540
					}
				]
			})
			.mockResolvedValueOnce({ password_enabled: true });

		const loaded = await load({
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);

		expect(loaded).toMatchObject({
			accounts: [
				{ id: 'admin-1', profile_id: 'legacy', has_recovery_hold: false },
				{
					id: 'reader-2',
					profile_id: '7f4c91e2b0484d1aa3c95f8102e4b7d1',
					has_recovery_hold: true
				}
			],
			unattached_held_profiles: [
				{
					profile_id: '9b20d4a8e3174c058a6219f04c83e110',
					profile_status: 'unattached',
					has_recovery_hold: true
				}
			],
			identityBackup: {
				recovery_hold: false,
				retention_paused: true
			}
		});
		expect(actions).not.toHaveProperty('releaseHold');
		expect(actions).not.toHaveProperty('dismissRecoveryHold');

	});

	it('enforces step-up auth and demotion confirmation in setRole, rotates self-demotion sessions to /account, and never echoes passwords', async () => {
		const adminCred = makeLongInput();

		// Demotion without confirm_username fails client/server validation before calling engine
		const missingConfirmForm = new FormData();
		missingConfirmForm.set('account_id', 'admin-2');
		missingConfirmForm.set('role', 'user');
		missingConfirmForm.set('current_password', adminCred);
		const missingConfirm = await actions.setRole!({
			request: new Request('https://bookward.test/admin?/setRole', {
				method: 'POST',
				body: missingConfirmForm
			}),
			cookies: { set: vi.fn() },
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
			url: new URL('https://bookward.test/admin')
		} as never);
		expect(missingConfirm).toMatchObject({
			status: 400,
			data: {
				formId: 'setRole-admin-2',
				error: true,
				fieldErrors: {
					confirm_username:
						'Type the account identifier to confirm demoting this administrator.'
				}
			}
		});
		assertNoPasswordEcho(missingConfirm, adminCred);
		expect(engine).not.toHaveBeenCalled();

		// Promoting a reader to admin succeeds without confirm_username
		engine.mockResolvedValueOnce({
			updated: true,
			account_id: 'reader-2',
			username: 'alice',
			has_local_username: true,
			display_name: 'Alice Reader',
			role: 'admin',
			previous_role: 'user',
			revoked_sessions: 0
		});
		const promoteForm = new FormData();
		promoteForm.set('account_id', 'reader-2');
		promoteForm.set('role', 'admin');
		promoteForm.set('current_password', adminCred);
		const promoted = await actions.setRole!({
			request: new Request('https://bookward.test/admin?/setRole', {
				method: 'POST',
				body: promoteForm
			}),
			cookies: { set: vi.fn() },
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
			url: new URL('https://bookward.test/admin'),
			getClientAddress: () => '198.51.100.55'
		} as never);
		expect(promoted).toEqual({
			formId: 'setRole-reader-2',
			message: 'alice is now an administrator.'
		});

		// Sole-active-administrator error scopes to setRole-${id} without echoing password
		engine.mockRejectedValueOnce(
			new EngineError('The installation must retain an active administrator', 400)
		);
		const soleForm = new FormData();
		soleForm.set('account_id', 'admin-1');
		soleForm.set('role', 'user');
		soleForm.set('confirm_username', 'owner');
		soleForm.set('current_password', adminCred);
		const soleFailed = await actions.setRole!({
			request: new Request('https://bookward.test/admin?/setRole', {
				method: 'POST',
				body: soleForm
			}),
			cookies: { set: vi.fn() },
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } },
			url: new URL('https://bookward.test/admin'),
			getClientAddress: () => '198.51.100.55'
		} as never);
		expect(soleFailed).toMatchObject({
			status: 400,
			data: {
				formId: 'setRole-admin-1',
				error: true,
				message: 'The installation must retain an active administrator'
			}
		});
		assertNoPasswordEcho(soleFailed, adminCred);

		// Self-demotion rotates bookward_session cookie and redirects 303 to /account
		engine.mockResolvedValueOnce({
			updated: true,
			account_id: 'admin-1',
			username: 'owner',
			has_local_username: true,
			display_name: 'Owner',
			role: 'user',
			previous_role: 'admin',
			revoked_sessions: 1,
			session_token: 'demoted-reader-session',
			max_age: 3600
		});
		const cookiesSet = vi.fn();
		const locals = {
			user: {
				id: 'admin-1',
				profile_id: 'legacy',
				username: 'owner',
				display_name: 'Owner',
				role: 'admin' as const,
				must_change_password: false
			}
		};
		const selfDemoteForm = new FormData();
		selfDemoteForm.set('account_id', 'admin-1');
		selfDemoteForm.set('role', 'user');
		selfDemoteForm.set('confirm_username', 'owner');
		selfDemoteForm.set('current_password', adminCred);
		await withSessionToken('admin-session', async () => {
			await expect(
				actions.setRole!({
					request: new Request('https://bookward.test/admin?/setRole', {
						method: 'POST',
						body: selfDemoteForm
					}),
					cookies: { set: cookiesSet },
					locals,
					url: new URL('https://bookward.test/admin'),
					getClientAddress: () => '198.51.100.55'
				} as never)
			).rejects.toMatchObject({ status: 303, location: '/account' });
			expect(currentSessionToken()).toBe('demoted-reader-session');
			expect(locals.user.role).toBe('user');
		});
		expect(cookiesSet).toHaveBeenCalledWith(
			'bookward_session',
			'demoted-reader-session',
			expect.objectContaining({ maxAge: 3600, path: '/' })
		);
	});

	it('creates passwordless accounts and builds copyable setup links using AFTERWORD_PUBLIC_URL or request origin', async () => {
		const prevPublicUrl = process.env.AFTERWORD_PUBLIC_URL;
		try {
			process.env.AFTERWORD_PUBLIC_URL = 'https://books.example.com/';
			engine.mockResolvedValueOnce({
				id: 'acct-new',
				username: 'alice',
				display_name: 'Alice',
				role: 'user',
				setup_link: {
					token: 'invite-token-abc',
					purpose: 'invite',
					expires_at: '2026-12-08T12:00:00+00:00',
					ttl_seconds: 86400
				}
			});

			const form = new FormData();
			form.set('username', 'alice');
			form.set('display_name', 'Alice');
			form.set('role', 'user');

			const created = await actions.create!({
				request: new Request('http://127.0.0.1:3000/admin?/create', { method: 'POST', body: form }),
				url: new URL('http://127.0.0.1:3000/admin?/create')
			} as never);

			expect(engine).toHaveBeenCalledWith('/admin/accounts', {
				method: 'POST',
				body: JSON.stringify({
					username: 'alice',
					display_name: 'Alice',
					role: 'user'
				})
			});
			expect(created).toEqual({
				formId: 'create',
				message: 'Profile for alice created. Copy the single-use setup link below.',
				setupLink: {
					url: 'https://books.example.com/setup-password/invite-token-abc',
					accountId: 'acct-new',
					username: 'alice',
					purpose: 'invite',
					expiresAt: '2026-12-08T12:00:00+00:00',
					isLocalhost: false
				}
			});

			delete process.env.AFTERWORD_PUBLIC_URL;
			engine.mockResolvedValueOnce({
				id: 'acct-local',
				username: 'bob',
				display_name: 'Bob',
				role: 'user',
				setup_link: {
					token: 'invite-token-local',
					purpose: 'invite',
					expires_at: '2026-12-08T12:00:00+00:00',
					ttl_seconds: 86400
				}
			});
			const localForm = new FormData();
			localForm.set('username', 'bob');
			localForm.set('display_name', 'Bob');
			localForm.set('role', 'user');

			const localCreated = await actions.create!({
				request: new Request('http://localhost:3000/admin?/create', { method: 'POST', body: localForm }),
				url: new URL('http://localhost:3000/admin?/create')
			} as never);

			expect(localCreated).toMatchObject({
				formId: 'create',
				setupLink: {
					url: 'http://localhost:3000/setup-password/invite-token-local',
					isLocalhost: true
				}
			});
		} finally {
			if (prevPublicUrl === undefined) {
				delete process.env.AFTERWORD_PUBLIC_URL;
			} else {
				process.env.AFTERWORD_PUBLIC_URL = prevPublicUrl;
			}
		}
	});

	it('generates and revokes single-use reset links with scoped error handling', async () => {
		const prevPublicUrl = process.env.AFTERWORD_PUBLIC_URL;
		try {
			delete process.env.AFTERWORD_PUBLIC_URL;
			const blankGen = await actions.generateSetupLink!({
				request: makeRequest({ account_id: '   ' }),
				url: new URL('https://bookward.test/admin')
			} as never);
			expect(blankGen).toMatchObject({
				status: 400,
				data: { formId: 'generateSetupLink', error: true, message: 'Choose a valid account.' }
			});

			engine.mockResolvedValueOnce({
				account_id: 'acct-2',
				username: 'reader',
				display_name: 'Reader',
				purpose: 'reset',
				token: 'reset-token-xyz',
				expires_at: '2026-12-08T15:00:00+00:00',
				ttl_seconds: 86400,
				revoked_sessions: 2
			});
			const generated = await actions.generateSetupLink!({
				request: makeRequest({ account_id: 'acct-2' }),
				url: new URL('https://bookward.test/admin')
			} as never);
			expect(engine).toHaveBeenLastCalledWith('/admin/accounts/acct-2/setup-link', {
				method: 'POST',
				body: '{}'
			});
			expect(generated).toEqual({
				formId: 'generateSetupLink-acct-2',
				message: 'Reset link generated; active sessions and prior unused links were revoked.',
				setupLink: {
					url: 'https://bookward.test/setup-password/reset-token-xyz',
					accountId: 'acct-2',
					username: 'reader',
					purpose: 'reset',
					expiresAt: '2026-12-08T15:00:00+00:00',
					isLocalhost: false
				}
			});

			engine.mockResolvedValueOnce({
				account_id: 'acct-2',
				revoked_count: 1
			});
			const revoked = await actions.revokeSetupLink!({
				request: makeRequest({ account_id: 'acct-2' })
			} as never);
			expect(engine).toHaveBeenLastCalledWith('/admin/accounts/acct-2/setup-link', {
				method: 'DELETE'
			});
			expect(revoked).toEqual({
				formId: 'revokeSetupLink-acct-2',
				message: 'Pending setup link revoked.'
			});

			engine.mockRejectedValueOnce(new EngineError('Use Account settings to change your own password', 400));
			const selfErr = await actions.generateSetupLink!({
				request: makeRequest({ account_id: 'admin-1' }),
				url: new URL('https://bookward.test/admin')
			} as never);
			expect(selfErr).toMatchObject({
				status: 400,
				data: {
					formId: 'generateSetupLink-admin-1',
					error: true,
					message: 'Use Account settings to change your own password'
				}
			});

			// Blank current_password on reset submission fails fast with 400 before calling engine.
			engine.mockClear();
			const blankPw = await actions.generateSetupLink!({
				request: makeRequest({ account_id: 'acct-2', current_password: '' }),
				url: new URL('https://bookward.test/admin')
			} as never);
			expect(blankPw).toMatchObject({
				status: 400,
				data: {
					formId: 'generateSetupLink-acct-2',
					error: true,
					fieldErrors: { current_password: 'Enter your current password.' }
				}
			});
			expect(engine).not.toHaveBeenCalled();

			// Reset link with current_password forwards current_password in JSON body.
			engine.mockResolvedValueOnce({
				account_id: 'acct-2',
				username: 'reader',
				display_name: 'Reader',
				purpose: 'reset',
				token: 'reset-token-pw',
				expires_at: '2026-12-08T15:00:00+00:00'
			});
			const withPw = await actions.generateSetupLink!({
				request: makeRequest({ account_id: 'acct-2', current_password: 'admin-secret-password' }),
				url: new URL('https://bookward.test/admin')
			} as never);
			expect(engine).toHaveBeenLastCalledWith('/admin/accounts/acct-2/setup-link', {
				method: 'POST',
				body: JSON.stringify({ current_password: 'admin-secret-password' })
			});
			expect(withPw).toMatchObject({
				formId: 'generateSetupLink-acct-2',
				message: 'Reset link generated; active sessions and prior unused links were revoked.',
				setupLink: { purpose: 'reset' }
			});

			// Reissuing invite link for uninitialized account returns invite copy.
			engine.mockResolvedValueOnce({
				account_id: 'acct-3',
				username: 'nora',
				display_name: 'Nora',
				purpose: 'invite',
				token: 'invite-token-reissued',
				expires_at: '2026-12-08T15:00:00+00:00'
			});
			const inviteReissue = await actions.generateSetupLink!({
				request: makeRequest({ account_id: 'acct-3' }),
				url: new URL('https://bookward.test/admin')
			} as never);
			expect(inviteReissue).toMatchObject({
				formId: 'generateSetupLink-acct-3',
				message: 'Invite link generated; any prior unused link was revoked.',
				setupLink: { purpose: 'invite' }
			});
		} finally {
			if (prevPublicUrl === undefined) {
				delete process.env.AFTERWORD_PUBLIC_URL;
			} else {
				process.env.AFTERWORD_PUBLIC_URL = prevPublicUrl;
			}
		}
	});

	it('passes active_session_count and last_active_at from /admin/accounts and handles session revocation and step-up actions', async () => {
		engine
			.mockResolvedValueOnce({
				accounts: [
					{
						id: 'admin-1',
						profile_id: 'legacy',
						username: 'owner',
						display_name: 'Owner',
						role: 'admin',
						status: 'active',
						active_session_count: 1,
						last_active_at: '2026-12-09T08:45:00+00:00'
					},
					{
						id: 'acct-maya',
						profile_id: 'prof-maya',
						username: 'maya',
						display_name: 'Maya Chen',
						role: 'user',
						status: 'active',
						active_session_count: 3,
						last_active_at: '2026-12-09T08:30:00+00:00'
					}
				]
			})
			.mockResolvedValueOnce({ enabled: true, interval_hours: 24, backups: [] })
			.mockResolvedValueOnce({
				password_enabled: true,
				oidc_identities: [{ id: 7 }],
				recent_auth_verified: false
			});

		const loaded = (await load({
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never)) as PageData;
		expect(loaded.accounts[0]).toMatchObject({
			active_session_count: 1,
			last_active_at: '2026-12-09T08:45:00+00:00'
		});
		expect(loaded.accounts[1]).toMatchObject({
			active_session_count: 3,
			last_active_at: '2026-12-09T08:30:00+00:00'
		});
		expect(loaded.has_oidc_identity).toBe(true);
		expect(loaded.recent_auth_verified).toBe(false);

		// Step-up reauth confirmation via POST /auth/reauth
		const adminCred = makeLongInput();
		engine.mockResolvedValueOnce({ verified: true, recent_auth_verified: true });
		const reauthRes = await actions.confirmReauth!({
			request: makeRequest({ account_id: 'acct-maya', current_password: adminCred }),
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(engine).toHaveBeenLastCalledWith('/auth/reauth', {
			method: 'POST',
			body: JSON.stringify({ current_password: adminCred })
		});
		expect(reauthRes).toEqual({
			formId: 'confirmReauth-acct-maya',
			accountId: 'acct-maya',
			recentAuthVerified: true,
			message: 'Password confirmed for the next 10 minutes.'
		});
		assertNoPasswordEcho(reauthRes, adminCred);

		// Self-lockout guard on revokeUserSession and revokeAllUserSessions
		const selfRevokeOne = await actions.revokeUserSession!({
			request: makeRequest({ account_id: 'admin-1', session_id: 'sess-self' }),
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(selfRevokeOne).toMatchObject({
			status: 400,
			data: {
				formId: 'revokeUserSession-admin-1',
				error: true,
				message: 'Use Account settings to manage your own sessions.'
			}
		});
		const selfRevokeAll = await actions.revokeAllUserSessions!({
			request: makeRequest({ account_id: 'admin-1' }),
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(selfRevokeAll).toMatchObject({
			status: 400,
			data: {
				formId: 'revokeAllUserSessions-admin-1',
				error: true,
				message: 'Use Account settings to manage your own sessions.'
			}
		});

		// Revoke single device session
		engine.mockResolvedValueOnce({
			revoked: true,
			account_id: 'acct-maya',
			session_id: 'sess-mac',
			client_label: 'Chrome on macOS'
		});
		const revokedOne = await actions.revokeUserSession!({
			request: makeRequest({ account_id: 'acct-maya', session_id: 'sess-mac' }),
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(engine).toHaveBeenLastCalledWith('/admin/accounts/acct-maya/sessions/sess-mac', {
			method: 'DELETE',
			body: '{}'
		});
		expect(revokedOne).toEqual({
			formId: 'revokeUserSession-acct-maya',
			accountId: 'acct-maya',
			revokedSessionId: 'sess-mac',
			message: 'Signed out Chrome on macOS.'
		});

		// Revoke all sessions
		engine.mockResolvedValueOnce({
			revoked: true,
			account_id: 'acct-maya',
			revoked_count: 2
		});
		const revokedAll = await actions.revokeAllUserSessions!({
			request: makeRequest({ account_id: 'acct-maya' }),
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(engine).toHaveBeenLastCalledWith('/admin/accounts/acct-maya/sessions/revoke-all', {
			method: 'POST',
			body: '{}'
		});
		expect(revokedAll).toEqual({
			formId: 'revokeAllUserSessions-acct-maya',
			accountId: 'acct-maya',
			revokedAll: true,
			revokedCount: 2,
			message: 'Signed out 2 active sessions.'
		});

		// Unconfirmed 401 propagates cleanly
		engine.mockRejectedValueOnce(
			new EngineError('Confirm your identity to sign out user sessions', 401)
		);
		const unconfirmed = await actions.revokeAllUserSessions!({
			request: makeRequest({ account_id: 'acct-maya' }),
			locals: { user: { id: 'admin-1', role: 'admin', profile_id: 'legacy' } }
		} as never);
		expect(unconfirmed).toMatchObject({
			status: 401,
			data: {
				formId: 'revokeAllUserSessions-acct-maya',
				error: true,
				message: 'Confirm your identity to sign out user sessions'
			}
		});
	});
});
