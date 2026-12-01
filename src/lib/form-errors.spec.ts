import { describe, expect, it, vi } from 'vitest';

const { enhanceMock } = vi.hoisted(() => ({
	enhanceMock: vi.fn()
}));

vi.mock('$app/forms', () => ({
	enhance: enhanceMock
}));

import {
	actionFormId,
	adminFormId,
	conciseFieldErrorToast,
	createGuardedFormEnhance,
	enhanceValidatedForm,
	fieldError,
	focusFirstInvalidControl,
	formErrorBanner,
	formSuccessBanner,
	formValue,
	hasFieldErrors,
	isCredentialError,
	type StructuredFormState
} from './form-errors';

describe('form-errors utilities', () => {
	it('scopes field errors strictly to the matching formId', () => {
		const state = {
			formId: 'resetPassword-acct-1',
			error: true,
			message: 'Use a password between 12 and 1024 characters.',
			fieldErrors: { password: 'Use a password between 12 and 1024 characters.' }
		};

		expect(fieldError(state, 'resetPassword-acct-1', 'password')).toBe(
			'Use a password between 12 and 1024 characters.'
		);
		expect(fieldError(state, 'resetPassword-acct-2', 'password')).toBeUndefined();
		expect(fieldError(state, 'create', 'password')).toBeUndefined();
		expect(hasFieldErrors(state, 'resetPassword-acct-1')).toBe(true);
		expect(hasFieldErrors(state, 'resetPassword-acct-2')).toBe(false);
		expect(formErrorBanner(state, 'resetPassword-acct-1')).toBeUndefined();
	});

	it('exposes non-field error banners and success banners only for the submitted form', () => {
		const failed = {
			formId: 'setStatus-acct-2',
			error: true,
			message: 'The installation must retain an active administrator',
			fieldErrors: {}
		};
		const succeeded = {
			formId: 'changePassword',
			message: 'Password updated.'
		};

		expect(formErrorBanner(failed, 'setStatus-acct-2')).toBe(
			'The installation must retain an active administrator'
		);
		expect(formErrorBanner(failed, 'setStatus-acct-1')).toBeUndefined();
		expect(formSuccessBanner(succeeded, 'changePassword')).toBe('Password updated.');
		expect(formSuccessBanner(succeeded, 'unlink')).toBeUndefined();
	});

	it('handles credential-pair failures, preserved values, and concise toast summaries', () => {
		const single = {
			formId: 'login',
			error: true,
			message: 'Enter your password.',
			fieldErrors: { password: 'Enter your password.' },
			values: { username: 'reader' }
		};
		const credential = {
			formId: 'login',
			error: true,
			credentialError: true,
			message: 'Username or password is incorrect.',
			fieldErrors: {},
			values: { username: 'reader' }
		};

		expect(conciseFieldErrorToast(single)).toBe('Fix the highlighted field and try again.');
		expect(conciseFieldErrorToast(credential)).toBe('Fix the highlighted fields and try again.');
		expect(isCredentialError(credential, 'login')).toBe(true);
		expect(isCredentialError(credential, 'setup')).toBe(false);
		expect(formErrorBanner(credential, 'login')).toBe('Username or password is incorrect.');
		expect(formValue(single, 'login', 'username')).toBe('reader');
		expect(formValue(single, 'setup', 'username')).toBeUndefined();
	});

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
	});

	it('intercepts 401, 403, 409, and 503 hook errors before update(), preserves non-password inputs, and keeps details disclosures open', async () => {
		let activeState: StructuredFormState = null;
		const pendingHistory: boolean[] = [];
		const outerDetails = {
			open: false,
			parentElement: { closest: () => null }
		};
		const alertNode = {
			closest: (selector: string) => (selector === 'details' ? outerDetails : null)
		};
		const mockFormElement = {
			getAttribute: () => '?/deleteAccount',
			querySelector: (selector: string) => (selector === '[role="alert"]' ? alertNode : null),
			closest: (selector: string) => (selector === 'details' ? outerDetails : null)
		} as unknown as HTMLFormElement;

		const submit = createGuardedFormEnhance({
			formId: adminFormId,
			setFormError: (next) => {
				activeState = next;
			},
			setPending: (pending) => {
				pendingHistory.push(pending);
			}
		});

		const hookStatuses = [
			[401, { detail: 'Authentication required. Sign in again to continue.' }],
			[403, { detail: 'Request origin could not be verified' }],
			[409, { message: 'This page belongs to a different profile. Reload before continuing.' }],
			[503, { detail: "Bookward's recommendation engine is unavailable." }]
		] as const;

		for (const [status, errorPayload] of hookStatuses) {
			outerDetails.open = false;
			const formData = new FormData();
			formData.set('__profile_id', 'admin-profile');
			formData.set('account_id', 'reader-7');
			formData.set('current_password', 'Secret-Admin-Pass-123');
			formData.set('confirm_username', 'reader');

			const callback = submit({
				action: new URL('https://bookward.test/admin?/deleteAccount'),
				formData,
				formElement: mockFormElement
			} as never);
			const update = vi.fn();

			await (callback as (arg: unknown) => Promise<void>)({
				update,
				result: { type: 'error', status, error: errorPayload }
			});

			expect(update).not.toHaveBeenCalled();
			expect(outerDetails.open).toBe(true);
			expect(activeState).toEqual({
				formId: 'deleteAccount-reader-7',
				error: true,
				fieldErrors: {},
				message:
					'message' in errorPayload ? errorPayload.message : errorPayload.detail
			});
			expect(JSON.stringify(activeState)).not.toContain('Secret-Admin-Pass-123');
		}
		expect(pendingHistory).toEqual([true, false, true, false, true, false, true, false]);

		// Subsequent failure clears hook state, calls update({ reset: false }), and focuses invalid input
		const focusSpy = vi.fn();
		const invalidDetails = { open: false, parentElement: { closest: () => null } };
		const invalidInput = {
			focus: focusSpy,
			closest: (selector: string) => (selector === 'details' ? invalidDetails : null)
		};
		const failureFormElement = {
			getAttribute: () => '?/changePassword',
			querySelector: (selector: string) =>
				selector.startsWith('[aria-invalid="true"]') ? invalidInput : null,
			closest: () => null
		} as unknown as HTMLFormElement;

		const accountSubmit = createGuardedFormEnhance({
			setFormError: (next) => {
				activeState = next;
			}
		});
		const failureUpdate = vi.fn().mockResolvedValue(undefined);
		const failureCallback = accountSubmit({
			action: new URL('https://bookward.test/account?/changePassword'),
			formData: new FormData(),
			formElement: failureFormElement
		} as never);
		await (failureCallback as (arg: unknown) => Promise<void>)({
			update: failureUpdate,
			result: {
				type: 'failure',
				status: 400,
				data: { formId: 'changePassword', error: true, message: 'Short password' }
			}
		});
		expect(activeState).toBeNull();
		expect(failureUpdate).toHaveBeenCalledWith({ reset: false });
		expect(invalidDetails.open).toBe(true);
		expect(focusSpy).toHaveBeenCalledTimes(1);

		// Unlink form inside <details> whose [role="alert"] is outside formElement still keeps <details> open
		const unlinkDetails = { open: false, parentElement: { closest: () => null } };
		const unlinkFormElement = {
			querySelector: () => null,
			closest: (selector: string) => (selector === 'details' ? unlinkDetails : null)
		} as unknown as HTMLFormElement;
		expect(focusFirstInvalidControl(unlinkFormElement)).toBe(false);
		expect(unlinkDetails.open).toBe(true);
	});

	it('progressively sets noValidate on mount, focuses invalid controls on failure, guards hook errors when setFormError is supplied, and restores noValidate on destroy', async () => {
		let capturedSubmit: ((input: unknown) => (outcome: unknown) => Promise<void>) | undefined;
		const destroySpy = vi.fn();
		enhanceMock.mockImplementationOnce((_formEl, submitFn) => {
			capturedSubmit = submitFn;
			return { destroy: destroySpy };
		});

		const focusSpy = vi.fn();
		const detailsParent = { open: false, parentElement: null };
		const invalidControl = {
			focus: focusSpy,
			closest: (sel: string) => (sel === 'details' ? detailsParent : null)
		};
		const formElement = {
			noValidate: false,
			getAttribute: (name: string) => (name === 'action' ? '?/changePassword' : null),
			closest: (sel: string) => (sel === 'details' ? detailsParent : null),
			querySelector: vi.fn((sel: string) =>
				sel === '[aria-invalid="true"]:not(:disabled)' ? invalidControl : null
			)
		} as unknown as HTMLFormElement;

		const events: string[] = [];
		const action = enhanceValidatedForm(formElement, {
			onStart: () => {
				events.push('start');
			},
			onResult: (result) => {
				events.push(`result:${result.type}`);
			},
			onFinish: () => {
				events.push('finish');
			}
		});

		expect(formElement.noValidate).toBe(true);
		expect(capturedSubmit).toBeTypeOf('function');

		const updateFailure = vi.fn().mockImplementation(async (opts) => {
			events.push(`update:reset=${String(opts?.reset)}`);
		});
		const handleFailure = capturedSubmit!({ formElement });
		expect(events).toEqual(['start']);

		await handleFailure({
			result: { type: 'failure', status: 400, data: { error: true } },
			update: updateFailure
		});

		expect(events).toEqual(['start', 'result:failure', 'update:reset=false', 'finish']);
		expect(detailsParent.open).toBe(true);
		expect(focusSpy).toHaveBeenCalledTimes(1);

		let guardedError: StructuredFormState = null;
		const nextFinish = vi.fn();
		action.update({
			setFormError: (next) => {
				guardedError = next;
			},
			onFinish: nextFinish
		});
		const updateError = vi.fn();
		const handleError = capturedSubmit!({
			action: new URL('https://bookward.test/account?/changePassword'),
			formData: new FormData(),
			formElement
		});
		await handleError({
			result: {
				type: 'error',
				status: 409,
				error: { detail: 'This page belongs to a different profile. Reload before continuing.' }
			},
			update: updateError
		});
		expect(updateError).not.toHaveBeenCalled();
		expect(guardedError).toEqual({
			formId: 'changePassword',
			error: true,
			fieldErrors: {},
			message: 'This page belongs to a different profile. Reload before continuing.'
		});
		expect(nextFinish).toHaveBeenCalledTimes(1);

		const updateSuccess = vi.fn().mockResolvedValue(undefined);
		const handleSuccess = capturedSubmit!({ formElement });
		await handleSuccess({
			result: { type: 'success', status: 200 },
			update: updateSuccess
		});
		expect(guardedError).toBeNull();
		expect(updateSuccess).toHaveBeenCalledWith({ reset: true });
		expect(nextFinish).toHaveBeenCalledTimes(2);

		action.destroy();
		expect(destroySpy).toHaveBeenCalledTimes(1);
		expect(formElement.noValidate).toBe(false);
	});
});
