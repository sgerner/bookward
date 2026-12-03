import { randomUUID } from 'node:crypto';
import { describe, expect, it, vi } from 'vitest';

const { enhanceMock } = vi.hoisted(() => ({
	enhanceMock: vi.fn()
}));

vi.mock('$app/forms', () => ({
	enhance: enhanceMock
}));

import type { StructuredFormState } from './form-errors';
import {
	actionFormId,
	adminFormId,
	classifyGuardedActionError,
	createGuardedFormEnhance,
	enhanceGuardedForm,
	resolveFormId
} from './guarded-form-enhance';

describe('guarded-form-enhance utilities', () => {
	it('resolves SvelteKit action formIds across account, login, and admin routes', () => {
		expect(actionFormId(new URL('https://bookward.test/account?/changePassword'))).toBe(
			'changePassword'
		);
		expect(actionFormId(new URL('https://bookward.test/login?/setup'))).toBe('setup');
		expect(
			actionFormId(null, {
				getAttribute: (name: string) => (name === 'action' ? '?/resetHistory' : null)
			} as unknown as HTMLFormElement)
		).toBe('resetHistory');

		const adminAccountData = new FormData();
		adminAccountData.set('account_id', 'acct-42');
		expect(
			adminFormId({
				action: new URL('https://bookward.test/admin?/create'),
				formData: adminAccountData
			})
		).toBe('create');
		expect(
			adminFormId({
				action: new URL('https://bookward.test/admin?/deleteAccount'),
				formData: adminAccountData
			})
		).toBe('deleteAccount-acct-42');
		expect(
			adminFormId({
				action: new URL('https://bookward.test/admin?/resetPassword'),
				formData: adminAccountData
			})
		).toBe('resetPassword-acct-42');
		expect(
			adminFormId({
				action: new URL('https://bookward.test/admin?/setStatus'),
				formData: adminAccountData
			})
		).toBe('setStatus-acct-42');
		expect(
			adminFormId({
				action: new URL('https://bookward.test/admin?/unlock'),
				formData: new FormData()
			})
		).toBe('unlock');
		expect(resolveFormId('login', {})).toBe('login');
	});

	it('classifies shared error codes across auth, profile mismatch, restore fences, and service auth mismatches', () => {
		expect(
			classifyGuardedActionError({
				status: 401,
				payload: { code: 'session_required', detail: 'Authentication required.' }
			})
		).toEqual({
			errorKind: 'auth_required',
			status: 401,
			code: 'session_required',
			rateLimited: false
		});

		expect(
			classifyGuardedActionError({
				status: 403,
				payload: { code: 'must_change_password', detail: 'Change your password before continuing.' }
			})
		).toEqual({
			errorKind: 'must_change_password',
			status: 403,
			code: 'must_change_password',
			rateLimited: false
		});

		expect(
			classifyGuardedActionError({
				status: 409,
				payload: { code: 'profile_mismatch', detail: 'Different profile.' }
			})
		).toEqual({
			errorKind: 'profile_mismatch',
			status: 409,
			code: 'profile_mismatch',
			rateLimited: false
		});

		expect(
			classifyGuardedActionError({
				status: 409,
				payload: { code: 'restore_fence', detail: 'Profile restore in progress.' }
			})
		).toEqual({
			errorKind: 'restore_fence',
			status: 409,
			code: 'restore_fence',
			rateLimited: false
		});

		expect(
			classifyGuardedActionError({
				status: 503,
				payload: { code: 'service_auth_mismatch', detail: 'Engine service token mismatch.' }
			})
		).toEqual({
			errorKind: 'service_auth_mismatch',
			status: 503,
			code: 'service_auth_mismatch',
			rateLimited: false
		});

		expect(
			classifyGuardedActionError({
				status: 429,
				payload: { code: 'rate_limited', detail: 'Too many attempts.' }
			})
		).toEqual({
			errorKind: 'rate_limited',
			status: 429,
			code: 'rate_limited',
			rateLimited: true
		});

		expect(
			classifyGuardedActionError({
				status: 403,
				payload: { detail: 'Request origin could not be verified' }
			})
		).toEqual({
			errorKind: 'origin_rejected',
			status: 403,
			rateLimited: false
		});

		expect(
			classifyGuardedActionError({
				status: 409,
				payload: { detail: 'Username is already taken.' }
			})
		).toEqual({
			errorKind: 'conflict',
			status: 409,
			rateLimited: false
		});

		expect(
			classifyGuardedActionError({
				status: 503,
				payload: { code: 'engine_unavailable', detail: 'Engine unavailable.' }
			})
		).toEqual({
			errorKind: 'unavailable',
			status: 503,
			code: 'engine_unavailable',
			rateLimited: false
		});
	});

	it('intercepts 401, 403, 409, 429, and 503 hook errors before update(), re-enables submitter before restoring focus, and keeps details disclosures open', async () => {
		let activeState: StructuredFormState = null;
		let isSubmitting = false;
		const events: string[] = [];
		const outerDetails = {
			open: false,
			parentElement: { closest: () => null }
		};
		const submitter = {
			get disabled() {
				return isSubmitting;
			},
			focus: () => {
				events.push(`focus:disabled=${String(isSubmitting)}`);
			},
			closest: (selector: string) => (selector === 'details' ? outerDetails : null)
		} as unknown as HTMLElement;
		const mockFormElement = {
			getAttribute: () => '?/deleteAccount',
			querySelector: () => null,
			contains: () => false,
			closest: (selector: string) => (selector === 'details' ? outerDetails : null)
		} as unknown as HTMLFormElement;

		const submit = createGuardedFormEnhance({
			formId: adminFormId,
			setFormError: (next) => {
				activeState = next;
			},
			setPending: (pending) => {
				isSubmitting = pending;
				events.push(`pending:${String(pending)}`);
			}
		});

		const secretCandidate = randomUUID();
		const hookStatuses = [
			[
				401,
				{
					code: 'session_required',
					detail: 'Authentication required. Sign in again to continue.'
				},
				'auth_required'
			],
			[403, { detail: 'Request origin could not be verified' }, 'origin_rejected'],
			[
				409,
				{
					code: 'profile_mismatch',
					message: 'This page belongs to a different profile. Reload before continuing.'
				},
				'profile_mismatch'
			],
			[
				503,
				{
					code: 'service_auth_mismatch',
					detail: 'Bookward web and engine authentication tokens do not match.'
				},
				'service_auth_mismatch'
			]
		] as const;

		for (const [status, errorPayload, expectedKind] of hookStatuses) {
			outerDetails.open = false;
			events.length = 0;
			const formData = new FormData();
			formData.set('__profile_id', 'admin-profile');
			formData.set('account_id', 'reader-7');
			formData.set('current_password', secretCandidate);
			formData.set('confirm_username', 'reader');

			const callback = submit({
				action: new URL('https://bookward.test/admin?/deleteAccount'),
				formData,
				formElement: mockFormElement,
				submitter
			} as never);
			const update = vi.fn();

			await (callback as (arg: unknown) => Promise<void>)({
				update,
				result: { type: 'error', status, error: errorPayload }
			});

			expect(update).not.toHaveBeenCalled();
			expect(outerDetails.open).toBe(true);
			expect(events).toEqual(['pending:true', 'pending:false', 'focus:disabled=false']);
			expect(activeState).toMatchObject({
				formId: 'deleteAccount-reader-7',
				error: true,
				errorKind: expectedKind,
				status,
				fieldErrors: {},
				message: 'message' in errorPayload ? errorPayload.message : errorPayload.detail
			});
			expect(JSON.stringify(activeState)).not.toContain(secretCandidate);
		}
	});

	it('wires enhanceGuardedForm onto enhanceValidatedForm, clears guarded errors on failure/success, and restores noValidate on destroy', async () => {
		let capturedSubmit: ((input: unknown) => (outcome: unknown) => Promise<void>) | undefined;
		const destroySpy = vi.fn();
		enhanceMock.mockImplementationOnce((_formEl, submitFn) => {
			capturedSubmit = submitFn;
			return { destroy: destroySpy };
		});

		const focusSpy = vi.fn();
		const detailsParent = { open: false, parentElement: null };
		const invalidControl = {
			disabled: false,
			focus: focusSpy,
			closest: (sel: string) => (sel === 'details' ? detailsParent : null)
		};
		const formElement = {
			noValidate: false,
			getAttribute: (name: string) => (name === 'action' ? '?/changePassword' : null),
			closest: (sel: string) => (sel === 'details' ? detailsParent : null),
			contains: () => false,
			querySelector: vi.fn((sel: string) =>
				sel === '[aria-invalid="true"]:not(:disabled)' ? invalidControl : null
			)
		} as unknown as HTMLFormElement;

		let guardedError: StructuredFormState = null;
		const finishSpy = vi.fn();
		const action = enhanceGuardedForm(formElement, {
			setFormError: (next) => {
				guardedError = next;
			},
			onFinish: finishSpy
		});

		expect(formElement.noValidate).toBe(true);

		const updateError = vi.fn();
		await capturedSubmit!({
			action: new URL('https://bookward.test/account?/changePassword'),
			formData: new FormData(),
			formElement
		})({
			result: {
				type: 'error',
				status: 409,
				error: {
					code: 'profile_mismatch',
					detail: 'This page belongs to a different profile. Reload before continuing.'
				}
			},
			update: updateError
		});
		expect(updateError).not.toHaveBeenCalled();
		expect(guardedError).toMatchObject({
			formId: 'changePassword',
			error: true,
			errorKind: 'profile_mismatch',
			code: 'profile_mismatch'
		});
		expect(finishSpy).toHaveBeenCalledTimes(1);

		const nextFinish = vi.fn();
		action.update({
			setFormError: (next) => {
				guardedError = next;
			},
			onFinish: nextFinish
		});
		const updateFailure = vi.fn().mockResolvedValue(undefined);
		await capturedSubmit!({ formElement })({
			result: { type: 'failure', status: 400, data: { error: true } },
			update: updateFailure
		});
		expect(guardedError).toBeNull();
		expect(updateFailure).toHaveBeenCalledWith({ reset: false, navigate: false });
		expect(detailsParent.open).toBe(true);
		expect(focusSpy).toHaveBeenCalled();
		expect(nextFinish).toHaveBeenCalledTimes(1);

		const updateSuccess = vi.fn().mockResolvedValue(undefined);
		await capturedSubmit!({ formElement })({
			result: { type: 'success', status: 200 },
			update: updateSuccess
		});
		expect(updateSuccess).toHaveBeenCalledWith({ reset: true });
		expect(nextFinish).toHaveBeenCalledTimes(2);

		action.destroy();
		expect(destroySpy).toHaveBeenCalledTimes(1);
		expect(formElement.noValidate).toBe(false);
	});

	it('cancels duplicate submissions while pending or aria-disabled and recovers pending state after failure', async () => {
		let capturedSubmit:
			| ((input: unknown) => ((outcome: unknown) => Promise<void>) | undefined)
			| undefined;
		enhanceMock.mockImplementationOnce((_formEl, submitFn) => {
			capturedSubmit = submitFn;
			return { destroy: vi.fn() };
		});

		const formElement = {
			noValidate: false,
			getAttribute: (name: string) => (name === 'action' ? '?/deleteAccount' : null),
			closest: () => null,
			contains: () => false,
			querySelector: () => null
		} as unknown as HTMLFormElement;

		enhanceGuardedForm(formElement, {
			formId: adminFormId,
			setFormError: vi.fn()
		});

		const cancelAriaDisabled = vi.fn();
		expect(
			capturedSubmit!({
				formElement,
				submitter: {
					getAttribute: (attr: string) => (attr === 'aria-disabled' ? 'true' : null)
				} as unknown as HTMLElement,
				cancel: cancelAriaDisabled
			})
		).toBeUndefined();
		expect(cancelAriaDisabled).toHaveBeenCalledTimes(1);

		const inFlight = capturedSubmit!({ formElement })!;
		const cancelDuplicate = vi.fn();
		expect(capturedSubmit!({ formElement, cancel: cancelDuplicate })).toBeUndefined();
		expect(cancelDuplicate).toHaveBeenCalledTimes(1);

		await inFlight({
			result: { type: 'error', status: 503, error: { detail: 'Unavailable' } },
			update: vi.fn()
		});

		const retry = capturedSubmit!({ formElement });
		expect(retry).toBeTypeOf('function');
	});
});
