import { enhance, type SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';

type EnhanceCallback = Exclude<Awaited<ReturnType<SubmitFunction>>, void>;
export type EnhanceResult = Parameters<EnhanceCallback>[0]['result'];
export type GuardedActionResult = EnhanceResult;

export type FieldErrorMap = Record<string, string>;

export type StructuredFormState = {
	formId?: string;
	error?: boolean;
	credentialError?: boolean;
	rateLimited?: boolean;
	message?: string;
	fieldErrors?: FieldErrorMap;
	values?: Record<string, string>;
} | null | undefined;

export type FormIdContext = {
	action?: URL | null;
	formData?: FormData | null;
	formElement?: HTMLFormElement | null;
};

export type FormIdResolver = string | ((context: FormIdContext) => string);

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

function openAncestorDetails(element: Element | null | undefined): void {
	let details = element?.closest('details') ?? null;
	while (details) {
		details.open = true;
		details = details.parentElement?.closest('details') ?? null;
	}
}

export function focusFirstInvalidControl(formElement: HTMLFormElement | null | undefined): boolean {
	if (!formElement) return false;
	const invalid = formElement.querySelector<HTMLElement>('[aria-invalid="true"]:not(:disabled)');
	if (invalid) {
		openAncestorDetails(invalid);
		invalid.focus();
		return true;
	}
	const alert = formElement.querySelector<HTMLElement>('[role="alert"]');
	openAncestorDetails(alert ?? formElement);
	return false;
}

export function actionFormId(
	action?: URL | null,
	formElement?: HTMLFormElement | null
): string {
	if (action) {
		for (const key of action.searchParams.keys()) {
			if (key.startsWith('/') && key.length > 1) return key.slice(1);
		}
	}
	const rawAction = formElement?.getAttribute('action') ?? '';
	const slashIndex = rawAction.indexOf('?/');
	if (slashIndex !== -1) {
		return rawAction.slice(slashIndex + 2).split('&')[0] ?? '';
	}
	return '';
}

export function adminFormId(context: FormIdContext): string {
	const base = actionFormId(context.action, context.formElement);
	if (!base || base === 'create') return base || 'create';
	const accountId = String(context.formData?.get('account_id') || '').trim();
	return accountId ? `${base}-${accountId}` : base;
}

export function createGuardedFormEnhance(options: {
	formId?: FormIdResolver;
	setFormError: (state: NonNullable<StructuredFormState> | null) => void;
	setPending?: (pending: boolean) => void;
	onResult?: (result: GuardedActionResult) => void;
}): SubmitFunction {
	return ({ action, formData, formElement }) => {
		options.setPending?.(true);
		const resolvedFormId =
			typeof options.formId === 'function'
				? options.formId({ action, formData, formElement })
				: options.formId || actionFormId(action, formElement);
		return async ({ result, update }) => {
			try {
				options.onResult?.(result);
				if (result.type === 'error') {
					options.setFormError({
						formId: resolvedFormId,
						error: true,
						message: actionResultMessage(result),
						fieldErrors: {}
					});
					await tick();
					focusFirstInvalidControl(formElement);
					return;
				}
				options.setFormError(null);
				await update({ reset: result.type === 'success' });
				if (result.type === 'failure') {
					await tick();
					focusFirstInvalidControl(formElement);
				}
			} catch (error) {
				options.setFormError({
					formId: resolvedFormId,
					error: true,
					message:
						error instanceof Error && error.message.trim()
							? error.message
							: actionResultMessage({ type: 'error', error }),
					fieldErrors: {}
				});
				await tick();
				focusFirstInvalidControl(formElement);
			} finally {
				options.setPending?.(false);
			}
		};
	};
}

export type EnhanceValidatedFormOptions = {
	formId?: FormIdResolver;
	setFormError?: (state: NonNullable<StructuredFormState> | null) => void;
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
		const { action, formData, formElement: submittedForm } = input ?? {};
		const targetForm = submittedForm ?? formElement;
		const activeOptions = currentOptions;
		activeOptions.onStart?.();
		const resolvedFormId = activeOptions.setFormError
			? typeof activeOptions.formId === 'function'
				? activeOptions.formId({ action, formData, formElement: targetForm })
				: activeOptions.formId || actionFormId(action, targetForm)
			: '';
		return async ({ result, update }) => {
			try {
				await activeOptions.onResult?.(result);
				if (result.type === 'error' && activeOptions.setFormError) {
					activeOptions.setFormError({
						formId: resolvedFormId,
						error: true,
						message: actionResultMessage(result),
						fieldErrors: {}
					});
					await tick();
					focusFirstInvalidControl(targetForm);
					return;
				}
				activeOptions.setFormError?.(null);
				await update({ reset: result.type === 'success' });
				if (result.type === 'failure') {
					await tick();
					focusFirstInvalidControl(targetForm);
				}
			} catch (error) {
				if (!activeOptions.setFormError) {
					throw error;
				}
				activeOptions.setFormError({
					formId: resolvedFormId,
					error: true,
					message:
						error instanceof Error && error.message.trim()
							? error.message
							: actionResultMessage({ type: 'error', error }),
					fieldErrors: {}
				});
				await tick();
				focusFirstInvalidControl(targetForm);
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
