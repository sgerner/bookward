import { randomUUID } from 'node:crypto';
import { describe, expect, it, vi } from 'vitest';
import { EngineError } from '#lib/server/engine.js';
import {
	mapPasswordActionFieldErrors,
	runPasswordConfirmedAction,
	validateCurrentPassword
} from '#lib/server/password-reauth.js';
import {
	currentClientIp,
	currentSessionToken,
	withRequestContext,
	withSessionToken
} from '#lib/server/request-context.js';

const makeLongInput = () => randomUUID();

function assertNoCredentialEcho(result: unknown, ...submittedValues: string[]) {
	const payload = (result as { data?: Record<string, unknown> })?.data ?? result;
	expect(payload).not.toHaveProperty('password');
	expect(payload).not.toHaveProperty('current_password');
	expect(payload).not.toHaveProperty('new_password');
	if (payload && typeof payload === 'object' && 'values' in payload && payload.values) {
		expect(payload.values).not.toHaveProperty('password');
		expect(payload.values).not.toHaveProperty('current_password');
		expect(payload.values).not.toHaveProperty('new_password');
	}
	const serialized = JSON.stringify(result);
	for (const value of submittedValues) {
		if (value) expect(serialized).not.toContain(value);
	}
}

describe('password-reauth helper', () => {
	it('validates blank current_password only when enabled and present in FormData', () => {
		const presentBlank = new FormData();
		presentBlank.set('current_password', '');
		const enabledErrors: Record<string, string> = {};
		expect(validateCurrentPassword(presentBlank, enabledErrors, true)).toBe('');
		expect(enabledErrors).toEqual({ current_password: 'Enter your current password.' });

		const disabledErrors: Record<string, string> = {};
		expect(validateCurrentPassword(presentBlank, disabledErrors, false)).toBe('');
		expect(disabledErrors).toEqual({});

		const missingField = new FormData();
		const missingErrors: Record<string, string> = {};
		expect(validateCurrentPassword(missingField, missingErrors, true)).toBe('');
		expect(missingErrors).toEqual({});

		const paddedCandidate = `  ${makeLongInput()}  `;
		const paddedForm = new FormData();
		paddedForm.set('current_password', paddedCandidate);
		const paddedErrors: Record<string, string> = {};
		expect(validateCurrentPassword(paddedForm, paddedErrors, true)).toBe(paddedCandidate);
		expect(paddedErrors).toEqual({});
	});

	it('returns HTTP 400 validation failures with custom summary precedence and optional values without calling execute', async () => {
		const execute = vi.fn();
		const form = new FormData();
		form.set('current_password', '');
		const outcome = await runPasswordConfirmedAction({
			event: {},
			form,
			formId: 'resetHistory',
			fieldErrors: { confirm: 'Type RESET to confirm resetting your reading history.' },
			validationMessage: (errors) => errors.confirm ?? errors.current_password!,
			values: { username: 'reader' },
			fallbackMessage: 'Reading history could not be reset.',
			execute
		});

		expect(outcome.ok).toBe(false);
		if (!outcome.ok) {
			expect(outcome.failure).toEqual({
				status: 400,
				data: {
					formId: 'resetHistory',
					message: 'Type RESET to confirm resetting your reading history.',
					error: true,
					fieldErrors: {
						confirm: 'Type RESET to confirm resetting your reading history.',
						current_password: 'Enter your current password.'
					},
					values: { username: 'reader' }
				}
			});
		}
		expect(execute).not.toHaveBeenCalled();
	});

	it('forwards sessionToken and resolved clientIp via RequestContext and returns discriminated success', async () => {
		const confirmationInput = makeLongInput();
		const form = new FormData();
		form.set('current_password', confirmationInput);

		let seenSession: string | undefined;
		let seenIp: string | undefined;
		let receivedInput: string | undefined;

		await withSessionToken('active-session', async () => {
			const outcome = await runPasswordConfirmedAction({
				event: { getClientAddress: () => '203.0.113.19' },
				form,
				formId: 'changePassword',
				fallbackMessage: 'Password could not be updated.',
				execute: async (submitted) => {
					receivedInput = submitted;
					seenSession = currentSessionToken();
					seenIp = currentClientIp();
					return { rotated: true };
				}
			});

			expect(outcome).toEqual({ ok: true, data: { rotated: true } });
			expect(receivedInput).toBe(confirmationInput);
			expect(seenSession).toBe('active-session');
			expect(seenIp).toBe('203.0.113.19');
		});

		await withRequestContext(
			{ sessionToken: 'context-session', clientIp: '198.51.100.88' },
			async () => {
				let inheritedIp: string | undefined;
				const getClientAddress = vi.fn(() => '203.0.113.99');
				const outcome = await runPasswordConfirmedAction({
					event: { getClientAddress },
					form: new FormData(),
					formId: 'deleteAccount',
					fallbackMessage: 'Account could not be deleted.',
					execute: async () => {
						inheritedIp = currentClientIp();
						return { deleted: true };
					}
				});

				expect(outcome).toEqual({ ok: true, data: { deleted: true } });
				expect(inheritedIp).toBe('198.51.100.88');
				expect(getClientAddress).not.toHaveBeenCalled();
			}
		);
	});

	it('formats HTTP 429 lockouts with explicit or default 900s retry-after headers and optional values', async () => {
		const lockoutCandidate = makeLongInput();
		const form = new FormData();
		form.set('current_password', lockoutCandidate);
		const setHeaders = vi.fn();
		const onError = vi.fn();

		const defaultLockout = await runPasswordConfirmedAction({
			event: { setHeaders },
			form,
			formId: 'changePassword',
			values: { username: 'enrolled-reader' },
			fallbackMessage: 'Password could not be updated.',
			onError,
			execute: async () => {
				throw new EngineError('Too many failed attempts.', 429);
			}
		});

		expect(setHeaders).toHaveBeenCalledWith({ 'retry-after': '900' });
		expect(onError).not.toHaveBeenCalled();
		expect(defaultLockout.ok).toBe(false);
		if (!defaultLockout.ok) {
			expect(defaultLockout.failure).toEqual({
				status: 429,
				data: {
					formId: 'changePassword',
					message: 'Too many password attempts. Wait 15 minutes before trying again.',
					error: true,
					fieldErrors: {},
					rateLimited: true,
					retryAfterSeconds: 900,
					values: { username: 'enrolled-reader' }
				}
			});
			assertNoCredentialEcho(defaultLockout.failure, lockoutCandidate);
		}

		const subMinuteHeaders = vi.fn();
		const subMinuteLockout = await runPasswordConfirmedAction({
			event: { setHeaders: subMinuteHeaders },
			form,
			formId: 'deleteAccount-reader-7',
			fallbackMessage: 'Account operation failed.',
			execute: async () => {
				throw new EngineError('Rate limit exceeded.', 429, 45);
			}
		});

		expect(subMinuteHeaders).toHaveBeenCalledWith({ 'retry-after': '45' });
		expect(subMinuteLockout.ok).toBe(false);
		if (!subMinuteLockout.ok) {
			expect(subMinuteLockout.failure).toEqual({
				status: 429,
				data: {
					formId: 'deleteAccount-reader-7',
					message: 'Too many password attempts. Wait 45 seconds before trying again.',
					error: true,
					fieldErrors: {},
					rateLimited: true,
					retryAfterSeconds: 45
				}
			});
			assertNoCredentialEcho(subMinuteLockout.failure, lockoutCandidate);
		}
	});

	it('maps current-password, HTTP 409, HTTP 400, and non-Error 503 failures while invoking onError', async () => {
		expect(
			mapPasswordActionFieldErrors(400, 'Current password is required.', [
				{ status: 400, pattern: /password/i, field: 'new_password' }
			])
		).toEqual({ current_password: 'Current password is required.' });

		expect(
			mapPasswordActionFieldErrors(409, 'Username is already taken.', [
				{ status: 409, field: 'username' }
			])
		).toEqual({ username: 'Username is already taken.' });

		expect(
			mapPasswordActionFieldErrors(400, 'Password must be at least 12 characters.', [
				{ status: 400, pattern: /password/i, field: 'new_password' }
			])
		).toEqual({ new_password: 'Password must be at least 12 characters.' });

		const wrongCandidate = makeLongInput();
		const form = new FormData();
		form.set('current_password', wrongCandidate);
		const seenErrors: unknown[] = [];

		const nonErrorOutcome = await runPasswordConfirmedAction({
			event: {},
			form,
			formId: 'deleteAccount',
			fallbackMessage: 'Account could not be deleted.',
			onError: (err) => seenErrors.push(err),
			execute: async () => {
				throw 'unexpected string rejection';
			}
		});

		expect(seenErrors).toEqual(['unexpected string rejection']);
		expect(nonErrorOutcome.ok).toBe(false);
		if (!nonErrorOutcome.ok) {
			expect(nonErrorOutcome.failure).toEqual({
				status: 503,
				data: {
					formId: 'deleteAccount',
					message: 'Account could not be deleted.',
					error: true,
					fieldErrors: {}
				}
			});
			assertNoCredentialEcho(nonErrorOutcome.failure, wrongCandidate);
		}

		const busyHeaders = vi.fn();
		const busyOutcome = await runPasswordConfirmedAction({
			event: { setHeaders: busyHeaders },
			form,
			formId: 'changePassword',
			fallbackMessage: 'Password could not be updated.',
			execute: async () => {
				throw new EngineError('Password verification is busy. Try again shortly.', 503, 1);
			}
		});
		expect(busyHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(busyOutcome.ok).toBe(false);
		if (!busyOutcome.ok) {
			expect(busyOutcome.failure).toEqual({
				status: 503,
				data: {
					formId: 'changePassword',
					message: 'Password verification is busy. Try again shortly.',
					error: true,
					fieldErrors: {}
				}
			});
			assertNoCredentialEcho(busyOutcome.failure, wrongCandidate);
		}
	});

	it('keeps non-field error codes (profile_mismatch, must_change_password, service_auth_mismatch, restore_fence) as form-level banners and forwards code', async () => {
		for (const code of [
			'profile_mismatch',
			'must_change_password',
			'service_auth_mismatch',
			'restore_fence'
		]) {
			expect(
				mapPasswordActionFieldErrors(
					409,
					'This page belongs to a different profile.',
					[{ status: 409, field: 'username' }],
					code
				)
			).toEqual({});
		}

		const candidate = makeLongInput();
		const form = new FormData();
		form.set('current_password', candidate);
		const mismatchOutcome = await runPasswordConfirmedAction({
			event: {},
			form,
			formId: 'changePassword',
			errorMatchers: [{ status: 409, field: 'username' }],
			fallbackMessage: 'Password could not be updated.',
			execute: async () => {
				throw new EngineError(
					'This page belongs to a different profile.',
					409,
					undefined,
					undefined,
					'profile_mismatch'
				);
			}
		});

		expect(mismatchOutcome.ok).toBe(false);
		if (!mismatchOutcome.ok) {
			expect(mismatchOutcome.failure).toEqual({
				status: 409,
				data: {
					formId: 'changePassword',
					code: 'profile_mismatch',
					message: 'This page belongs to a different profile.',
					error: true,
					fieldErrors: {}
				}
			});
			assertNoCredentialEcho(mismatchOutcome.failure, candidate);
		}
	});
});
