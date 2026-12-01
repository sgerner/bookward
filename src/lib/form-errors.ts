import { enhance, type SubmitFunction } from '$app/forms';
import { tick } from 'svelte';

export type FieldErrorMap = Record<string, string>;

export type StructuredFormState = {
	formId?: string;
	error?: boolean;
	credentialError?: boolean;
	message?: string;
	fieldErrors?: FieldErrorMap;
	values?: Record<string, string>;
} | null | undefined;

export function fieldError(
	form: StructuredFormState,
	formId: string,
	field: string
): string | undefined {
	if (!form || form.formId !== formId) return undefined;
	const value = form.fieldErrors?.[field];
	return typeof value === 'string' && value.trim() ? value.trim() : undefined;
}

export function fieldErrorCount(form: StructuredFormState, formId?: string): number {
	if (!form) return 0;
	if (formId !== undefined && form.formId !== formId) return 0;
	if (!form.fieldErrors) return 0;
	return Object.values(form.fieldErrors).filter(
		(value) => typeof value === 'string' && value.trim().length > 0
	).length;
}

export function hasFieldErrors(form: StructuredFormState, formId?: string): boolean {
	return fieldErrorCount(form, formId) > 0;
}

export function isCredentialError(form: StructuredFormState, formId?: string): boolean {
	if (!form) return false;
	if (formId !== undefined && form.formId !== formId) return false;
	return Boolean(form.credentialError);
}

export function formErrorBanner(form: StructuredFormState, formId: string): string | undefined {
	if (!form || form.formId !== formId) return undefined;
	if (!form.error) return undefined;
	if (hasFieldErrors(form, formId)) return undefined;
	return typeof form.message === 'string' && form.message.trim() ? form.message.trim() : undefined;
}

export function formSuccessBanner(form: StructuredFormState, formId: string): string | undefined {
	if (!form || form.formId !== formId || form.error) return undefined;
	return typeof form.message === 'string' && form.message.trim() ? form.message.trim() : undefined;
}

export function formValue(
	form: StructuredFormState,
	formId: string,
	field: string
): string | undefined {
	if (!form || form.formId !== formId) return undefined;
	const value = form.values?.[field];
	return typeof value === 'string' ? value : undefined;
}

export function conciseFieldErrorToast(form: StructuredFormState): string {
	if (isCredentialError(form)) {
		return 'Fix the highlighted fields and try again.';
	}
	const count = fieldErrorCount(form);
	return count > 1
		? 'Fix the highlighted fields and try again.'
		: 'Fix the highlighted field and try again.';
}

export function focusFirstInvalidControl(
	formElement: HTMLFormElement | null | undefined,
	fallbackSubmitter?: HTMLElement | null
): boolean {
	if (!formElement) return false;
	const invalid = formElement.querySelector<HTMLElement>('[aria-invalid="true"]:not(:disabled)');
	if (invalid) {
		let details = invalid.closest('details');
		while (details) {
			details.open = true;
			details = details.parentElement?.closest('details') ?? null;
		}
		invalid.focus();
		return true;
	}
	const alert = formElement.querySelector<HTMLElement>('[role="alert"]');
	if (alert) {
		let details = alert.closest('details');
		while (details) {
			details.open = true;
			details = details.parentElement?.closest('details') ?? null;
		}
	}
	const doc = formElement.ownerDocument;
	const active = doc?.activeElement ?? null;
	const lostFocus =
		!active ||
		active === doc?.body ||
		active === doc?.documentElement ||
		(typeof active === 'object' && 'isConnected' in active && active.isConnected === false) ||
		(typeof active === 'object' &&
			'hasAttribute' in active &&
			typeof (active as HTMLElement).hasAttribute === 'function' &&
			(active as HTMLElement).hasAttribute('disabled'));
	const submitter =
		fallbackSubmitter ??
		(lostFocus
			? formElement.querySelector<HTMLElement>(
					'button[type="submit"]:not(:disabled), input[type="submit"]:not(:disabled)'
				)
			: null);
	if (
		submitter &&
		submitter.isConnected !== false &&
		!submitter.hasAttribute?.('disabled') &&
		(lostFocus || active === submitter)
	) {
		submitter.focus({ preventScroll: true });
	}
	return false;
}

type EnhanceCallback = Exclude<Awaited<ReturnType<SubmitFunction>>, void>;
export type EnhanceResult = Parameters<EnhanceCallback>[0]['result'];

export type EnhanceValidatedFormOptions = {
	shouldCancel?: (params: {
		submitter: HTMLElement | null;
		formElement: HTMLFormElement;
	}) => boolean;
	onStart?: () => void;
	onResult?: (result: EnhanceResult) => void | Promise<void>;
	onFinish?: () => void;
};

export function enhanceValidatedForm(
	formElement: HTMLFormElement,
	options: EnhanceValidatedFormOptions = {}
) {
	let currentOptions = options;
	formElement.noValidate = true;

	const submit: SubmitFunction = (input) => {
		const activeOptions = currentOptions;
		const submitter = input?.submitter ?? null;
		if (
			activeOptions.shouldCancel?.({ submitter, formElement }) ||
			submitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			input?.cancel?.();
			return;
		}
		const doc = formElement?.ownerDocument;
		const hadSubmitterFocus = Boolean(submitter && doc?.activeElement === submitter);
		activeOptions.onStart?.();
		return async ({ result, update }) => {
			try {
				await activeOptions.onResult?.(result);
				await update({ reset: result.type === 'success' });
				if (result.type === 'failure' || result.type === 'error') {
					await tick();
					focusFirstInvalidControl(formElement, hadSubmitterFocus ? submitter : null);
				}
			} finally {
				activeOptions.onFinish?.();
			}
		};
	};

	const enhanced = enhance(formElement, submit);

	return {
		update(nextOptions: EnhanceValidatedFormOptions = {}) {
			currentOptions = nextOptions;
		},
		destroy() {
			enhanced?.destroy?.();
			formElement.noValidate = false;
		}
	};
}
