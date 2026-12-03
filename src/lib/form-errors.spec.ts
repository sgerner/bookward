import { describe, expect, it, vi } from 'vitest';

const { enhanceMock } = vi.hoisted(() => ({
	enhanceMock: vi.fn()
}));

vi.mock('$app/forms', () => ({
	enhance: enhanceMock
}));

import {
	StickyFormValues,
	conciseFieldErrorToast,
	enhanceValidatedForm,
	fieldError,
	focusFirstInvalidControl,
	focusFormAfterFailure,
	formErrorBanner,
	formSuccessBanner,
	formValue,
	hasFieldErrors,
	isCredentialError,
	isRateLimitedForm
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

	it('exposes non-field error banners, rate-limit flags, and success banners only for the submitted form', () => {
		const failed = {
			formId: 'setStatus-acct-2',
			error: true,
			code: 'rate_limited',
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
		expect(isRateLimitedForm(failed, 'setStatus-acct-2')).toBe(true);
		expect(isRateLimitedForm(failed, 'setStatus-acct-1')).toBe(false);
		expect(formSuccessBanner(succeeded, 'changePassword')).toBe('Password updated.');
		expect(formSuccessBanner(succeeded, 'unlink')).toBeUndefined();
	});

	it('handles credential-pair failures, sticky multi-form values, and concise toast summaries', () => {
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

		const sticky = new StickyFormValues();
		const createFailure = {
			formId: 'create',
			error: true,
			values: { username: 'new-admin', display_name: 'New Admin', role: 'admin' }
		};
		expect(sticky.read(createFailure, 'create', 'role')).toBe('admin');

		// Failing a sibling nested form must not wipe previously failed create values.
		const siblingFailure = {
			formId: 'deleteAccount-user-2',
			error: true,
			message: 'Enter your current password.'
		};
		expect(sticky.read(siblingFailure, 'create', 'username')).toBe('new-admin');
		expect(sticky.read(siblingFailure, 'create', 'role')).toBe('admin');

		// Succeeding on create clears its cached sticky values.
		const createSuccess = {
			formId: 'create',
			message: 'Account created.'
		};
		expect(sticky.read(createSuccess, 'create', 'username')).toBeUndefined();
		expect(sticky.read(siblingFailure, 'create', 'role')).toBeUndefined();
	});

	it('restores focus to invalid fields, submitters, or first enabled controls while opening ancestor details', () => {
		const unlinkDetails = { open: false, parentElement: { closest: () => null } };
		const unlinkFormElement = {
			querySelector: () => null,
			closest: (selector: string) => (selector === 'details' ? unlinkDetails : null)
		} as unknown as HTMLFormElement;
		expect(focusFirstInvalidControl(unlinkFormElement)).toBe(false);
		expect(unlinkDetails.open).toBe(true);

		const submitterFocus = vi.fn();
		const nestedDetails = { open: false, parentElement: { closest: () => null } };
		const submitter = {
			disabled: false,
			focus: submitterFocus,
			closest: (selector: string) => (selector === 'details' ? nestedDetails : null)
		} as unknown as HTMLElement;
		const nestedForm = {
			querySelector: () => null,
			contains: () => false,
			closest: (selector: string) => (selector === 'details' ? nestedDetails : null)
		} as unknown as HTMLFormElement;

		expect(focusFormAfterFailure(nestedForm, submitter)).toBe(true);
		expect(nestedDetails.open).toBe(true);
		expect(submitterFocus).toHaveBeenCalledTimes(1);

		// Falls back to first enabled non-hidden control when submitter is absent or disabled.
		const fallbackFocus = vi.fn();
		const fallbackDetails = { open: false, parentElement: { closest: () => null } };
		const firstInput = {
			disabled: false,
			focus: fallbackFocus,
			closest: (selector: string) => (selector === 'details' ? fallbackDetails : null)
		};
		const formWithDisabledSubmitter = {
			querySelector: (selector: string) =>
				selector.startsWith('input:not([type="hidden"])') ? firstInput : null,
			contains: () => false,
			closest: () => null
		} as unknown as HTMLFormElement;

		expect(
			focusFormAfterFailure(formWithDisabledSubmitter, {
				disabled: true,
				focus: vi.fn()
			} as unknown as HTMLElement)
		).toBe(true);
		expect(fallbackDetails.open).toBe(true);
		expect(fallbackFocus).toHaveBeenCalledTimes(1);
	});

	it('progressively sets noValidate on mount, finishes before focusing invalid controls on failure, supports custom submit delegation, and restores noValidate on destroy', async () => {
		let capturedSubmit: ((input: unknown) => (outcome: unknown) => Promise<void>) | undefined;
		const destroySpy = vi.fn();
		enhanceMock.mockImplementationOnce((_formEl, submitFn) => {
			capturedSubmit = submitFn;
			return { destroy: destroySpy };
		});

		const events: string[] = [];
		const detailsParent = { open: false, parentElement: null };
		const invalidControl = {
			disabled: false,
			focus: () => {
				events.push('focus');
			},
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

		expect(events).toEqual(['start', 'result:failure', 'update:reset=false', 'finish', 'focus']);
		expect(detailsParent.open).toBe(true);

		const delegated = vi.fn(() => async () => {});
		action.update({ submit: delegated as never });
		await capturedSubmit!({ formElement })({
			result: { type: 'success', status: 200 },
			update: vi.fn()
		});
		expect(delegated).toHaveBeenCalledTimes(1);

		action.destroy();
		expect(destroySpy).toHaveBeenCalledTimes(1);
		expect(formElement.noValidate).toBe(false);
	});
});
