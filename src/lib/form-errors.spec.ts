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
	enhanceValidatedForm,
	fieldError,
	focusFirstInvalidControl,
	formErrorBanner,
	formSuccessBanner,
	formValue,
	hasFieldErrors,
	isCredentialError
} from './form-errors';

describe('form-errors utilities', () => {
	it('resolves admin hook errors to the submitted account row', () => {
		const formData = new FormData();
		formData.set('account_id', '  acct-7  ');
		expect(
			adminFormId({
				action: new URL('http://bookward.test/admin?/resetPassword'),
				formData
			})
		).toBe('resetPassword-acct-7');
		expect(adminFormId({ action: new URL('http://bookward.test/admin?/create') })).toBe('create');
		expect(actionFormId(new URL('http://bookward.test/login?/login'))).toBe('login');
	});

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

	it('focuses first aria-invalid control on field errors and preserves submitter focus on banner-only errors', () => {
		const focusSpy = vi.fn();
		const ancestorDetails = {
			open: false,
			parentElement: null
		};
		const invalidInput = {
			closest: vi.fn(() => ancestorDetails),
			focus: focusSpy
		} as unknown as HTMLElement;

		const formWithInvalid = {
			querySelector: vi.fn((selector: string) =>
				selector.includes('aria-invalid="true"') ? invalidInput : null
			)
		} as unknown as HTMLFormElement;

		expect(focusFirstInvalidControl(formWithInvalid)).toBe(true);
		expect(ancestorDetails.open).toBe(true);
		expect(focusSpy).toHaveBeenCalledTimes(1);

		// Banner-only error (e.g. HTTP 429 rate-limit lockout): no [aria-invalid="true"], keep/restore submitter focus
		const alertDetails = { open: false, parentElement: null };
		const alertBanner = {
			closest: vi.fn(() => alertDetails)
		} as unknown as HTMLElement;
		const submitFocus = vi.fn();
		const submitter = {
			isConnected: true,
			hasAttribute: vi.fn(() => false),
			focus: submitFocus
		} as unknown as HTMLElement;
		const fakeBody = {} as HTMLElement;
		const bannerDoc = {
			body: fakeBody,
			documentElement: {} as HTMLElement,
			activeElement: fakeBody as Element | null
		};
		const formWithBanner = {
			ownerDocument: bannerDoc,
			querySelector: vi.fn((selector: string) => {
				if (selector === '[role="alert"]') return alertBanner;
				return null;
			})
		} as unknown as HTMLFormElement;

		expect(focusFirstInvalidControl(formWithBanner, submitter)).toBe(false);
		expect(alertDetails.open).toBe(true);
		expect(submitFocus).toHaveBeenCalledWith({ preventScroll: true });

		// Respect user-initiated focus move to another connected control while request was in flight
		submitFocus.mockClear();
		const otherControl = {
			isConnected: true,
			hasAttribute: vi.fn(() => false)
		} as unknown as Element;
		bannerDoc.activeElement = otherControl;
		expect(focusFirstInvalidControl(formWithBanner, submitter)).toBe(false);
		expect(submitFocus).not.toHaveBeenCalled();
	});

	it('progressively sets noValidate on mount, focuses invalid controls on failure, cancels duplicate submits, and restores noValidate on destroy', async () => {
		let capturedSubmit:
			| ((input: unknown) => ((outcome: unknown) => Promise<void>) | undefined)
			| undefined;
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

		const cancelDuplicate = vi.fn();
		const busySubmitter = {
			getAttribute: (attr: string) => (attr === 'aria-disabled' ? 'true' : null)
		} as unknown as HTMLElement;
		expect(capturedSubmit!({ formElement, submitter: busySubmitter, cancel: cancelDuplicate })).toBeUndefined();
		expect(cancelDuplicate).toHaveBeenCalledTimes(1);
		expect(events).toEqual([]);

		const updateFailure = vi.fn().mockImplementation(async (opts) => {
			events.push(`update:reset=${String(opts?.reset)}`);
		});
		const handleFailure = capturedSubmit!({ formElement })!;
		expect(events).toEqual(['start']);

		// While the first submit is in flight, repeated activation on the same form cancels via per-form pending state
		const cancelInFlight = vi.fn();
		expect(capturedSubmit!({ formElement, cancel: cancelInFlight })).toBeUndefined();
		expect(cancelInFlight).toHaveBeenCalledTimes(1);

		await handleFailure({
			result: { type: 'failure', status: 400, data: { error: true } },
			update: updateFailure
		});

		expect(events).toEqual(['start', 'result:failure', 'update:reset=false', 'finish']);
		expect(detailsParent.open).toBe(true);
		expect(focusSpy).toHaveBeenCalledTimes(1);

		// Hook-level result.type === 'error' coordinates with #382 setFormError without calling update(), and recovers pending state
		const setFormError = vi.fn();
		const nextFinish = vi.fn();
		action.update({
			formId: 'resetPassword-1',
			setFormError,
			onFinish: nextFinish
		});
		const hookErrorUpdate = vi.fn();
		const handleHookError = capturedSubmit!({
			formElement,
			action: new URL('http://bookward.test/admin?/resetPassword')
		})!;
		await handleHookError({
			result: { type: 'error', status: 403, error: { message: 'CSRF origin mismatch.' } },
			update: hookErrorUpdate
		});
		expect(hookErrorUpdate).not.toHaveBeenCalled();
		expect(setFormError).toHaveBeenCalledWith({
			formId: 'resetPassword-1',
			error: true,
			message: 'CSRF origin mismatch.',
			fieldErrors: {}
		});
		expect(nextFinish).toHaveBeenCalledTimes(1);

		// Thrown update() error reports via setFormError and still resets pending state so retry succeeds
		const thrownUpdate = vi.fn().mockRejectedValue(new Error('Client navigation failed.'));
		const handleThrown = capturedSubmit!({
			formElement,
			action: new URL('http://bookward.test/admin?/resetPassword')
		})!;
		await handleThrown({
			result: { type: 'success', status: 200 },
			update: thrownUpdate
		});
		expect(setFormError).toHaveBeenLastCalledWith({
			formId: 'resetPassword-1',
			error: true,
			message: 'Client navigation failed.',
			fieldErrors: {}
		});
		expect(nextFinish).toHaveBeenCalledTimes(2);

		// Retry after failure succeeds cleanly
		const updateSuccess = vi.fn().mockResolvedValue(undefined);
		const handleSuccess = capturedSubmit!({ formElement })!;
		await handleSuccess({
			result: { type: 'success', status: 200 },
			update: updateSuccess
		});
		expect(updateSuccess).toHaveBeenCalledWith({ reset: true });
		expect(nextFinish).toHaveBeenCalledTimes(3);

		action.destroy();
		expect(destroySpy).toHaveBeenCalledTimes(1);
		expect(formElement.noValidate).toBe(false);
	});

	it('snapshots submit-control ARIA state before onStart, marks controls aria-disabled and active submitter aria-busy while pending, and restores before onFinish or on destroy', async () => {
		let capturedSubmit:
			| ((input: unknown) => ((outcome: unknown) => Promise<void>) | undefined)
			| undefined;
		enhanceMock.mockImplementationOnce((_formEl, submitFn) => {
			capturedSubmit = submitFn;
			return { destroy: vi.fn() };
		});

		const createMockButton = (initialAttrs: Record<string, string> = {}) => {
			const attrs = new Map<string, string>(Object.entries(initialAttrs));
			return {
				disabled: false,
				attrs,
				getAttribute: (name: string) => attrs.get(name) ?? null,
				setAttribute: (name: string, value: string) => {
					attrs.set(name, value);
				},
				removeAttribute: (name: string) => {
					attrs.delete(name);
				},
				hasAttribute: (name: string) => attrs.has(name)
			} as unknown as HTMLElement & { attrs: Map<string, string> };
		};

		const primaryBtn = createMockButton();
		const secondaryBtn = createMockButton({ 'aria-disabled': 'false', 'aria-busy': 'false' });
		const formElement = {
			noValidate: false,
			querySelectorAll: vi.fn(() => [primaryBtn, secondaryBtn]),
			querySelector: vi.fn(() => null)
		} as unknown as HTMLFormElement;

		const observedDuringCallbacks: Array<{
			phase: string;
			primaryDisabled: string | null;
			primaryBusy: string | null;
			secondaryDisabled: string | null;
			secondaryBusy: string | null;
		}> = [];

		const snapshotState = (phase: string) => {
			observedDuringCallbacks.push({
				phase,
				primaryDisabled: primaryBtn.getAttribute('aria-disabled'),
				primaryBusy: primaryBtn.getAttribute('aria-busy'),
				secondaryDisabled: secondaryBtn.getAttribute('aria-disabled'),
				secondaryBusy: secondaryBtn.getAttribute('aria-busy')
			});
		};

		const action = enhanceValidatedForm(formElement, {
			onStart: () => {
				// Mutating reactive state in onStart (like /login submitting = true) happens AFTER prior ARIA snapshot was captured
				snapshotState('onStart');
			},
			onFinish: () => {
				// Prior ARIA attributes must already be restored BEFORE onFinish runs
				snapshotState('onFinish');
			}
		});

		// 1. Submit via secondaryBtn: both submit controls get aria-disabled="true", only secondaryBtn gets aria-busy="true"
		const finishFirst = capturedSubmit!({ formElement, submitter: secondaryBtn })!;
		expect(primaryBtn.getAttribute('aria-disabled')).toBe('true');
		expect(primaryBtn.getAttribute('aria-busy')).toBeNull();
		expect(secondaryBtn.getAttribute('aria-disabled')).toBe('true');
		expect(secondaryBtn.getAttribute('aria-busy')).toBe('true');
		expect((primaryBtn as unknown as { disabled: boolean }).disabled).toBe(false);
		expect((secondaryBtn as unknown as { disabled: boolean }).disabled).toBe(false);

		await finishFirst({
			result: { type: 'success', status: 200 },
			update: vi.fn().mockResolvedValue(undefined)
		});

		expect(observedDuringCallbacks).toEqual([
			{
				phase: 'onStart',
				primaryDisabled: 'true',
				primaryBusy: null,
				secondaryDisabled: 'true',
				secondaryBusy: 'true'
			},
			{
				phase: 'onFinish',
				primaryDisabled: null,
				primaryBusy: null,
				secondaryDisabled: 'false',
				secondaryBusy: 'false'
			}
		]);

		// 2. Submit without explicit submitter (e.g. form.requestSubmit()): first submit control gets aria-busy="true", and destroy() mid-flight restores prior attributes
		const finishSecond = capturedSubmit!({ formElement })!;
		expect(primaryBtn.getAttribute('aria-disabled')).toBe('true');
		expect(primaryBtn.getAttribute('aria-busy')).toBe('true');
		expect(secondaryBtn.getAttribute('aria-disabled')).toBe('true');
		expect(secondaryBtn.getAttribute('aria-busy')).toBe('false');

		action.destroy();
		expect(primaryBtn.getAttribute('aria-disabled')).toBeNull();
		expect(primaryBtn.getAttribute('aria-busy')).toBeNull();
		expect(secondaryBtn.getAttribute('aria-disabled')).toBe('false');
		expect(secondaryBtn.getAttribute('aria-busy')).toBe('false');

		// Settling the in-flight callback after destroy() stays idempotent
		await finishSecond({
			result: { type: 'success', status: 200 },
			update: vi.fn().mockResolvedValue(undefined)
		});
		expect(primaryBtn.getAttribute('aria-disabled')).toBeNull();
		expect(secondaryBtn.getAttribute('aria-disabled')).toBe('false');
	});
});
