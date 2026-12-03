import { enhance, type SubmitFunction } from '$app/forms';
import { tick } from 'svelte';

type EnhanceCallback = Exclude<Awaited<ReturnType<SubmitFunction>>, void>;
export type EnhanceResult = Parameters<EnhanceCallback>[0]['result'];

export type FieldErrorMap = Record<string, string>;

export type StructuredFormState = {
	formId?: string;
	error?: boolean;
	status?: number;
	code?: string;
	errorKind?: string;
	credentialError?: boolean;
	rateLimited?: boolean;
	retryAfterSeconds?: number;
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

export function isRateLimitedForm(form: StructuredFormState, formId?: string): boolean {
	if (!form) return false;
	if (formId !== undefined && form.formId !== formId) return false;
	return Boolean(form.rateLimited || form.code === 'rate_limited');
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

export class StickyFormValues {
	#byFormId = new Map<string, Record<string, string>>();

	read(form: StructuredFormState, formId: string, field: string): string | undefined {
		if (form?.formId === formId) {
			if (!form.error) {
				this.#byFormId.delete(formId);
				return undefined;
			}
			if (form.values) {
				this.#byFormId.set(formId, form.values);
			}
		}
		const values =
			form?.formId === formId
				? (form.values ?? this.#byFormId.get(formId))
				: this.#byFormId.get(formId);
		const value = values?.[field];
		return typeof value === 'string' ? value : undefined;
	}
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

export function openAncestorDetails(element: { closest?: (selector: string) => unknown } | null | undefined): void {
	if (!element || typeof element.closest !== 'function') return;
	let details = (element.closest('details') as (HTMLDetailsElement & { parentElement?: Element | null }) | null) ?? null;
	while (details) {
		details.open = true;
		const parent = details.parentElement;
		details =
			parent && typeof parent.closest === 'function'
				? (parent.closest('details') as HTMLDetailsElement | null)
				: null;
	}
}

function isEnabledControl(node: unknown): node is HTMLElement {
	if (!node || typeof node !== 'object') return false;
	if (typeof (node as HTMLElement).focus !== 'function') return false;
	if ('disabled' in node && Boolean((node as HTMLInputElement | HTMLButtonElement).disabled)) {
		return false;
	}
	if ('isConnected' in node && (node as Node).isConnected === false) {
		return false;
	}
	return true;
}

export function focusFirstInvalidControl(formElement: HTMLFormElement | null | undefined): boolean {
	if (!formElement || typeof formElement.querySelector !== 'function') return false;
	const invalid = formElement.querySelector<HTMLElement>('[aria-invalid="true"]:not(:disabled)');
	if (invalid && isEnabledControl(invalid)) {
		openAncestorDetails(invalid);
		invalid.focus();
		return true;
	}
	const alert = formElement.querySelector<HTMLElement>('[role="alert"]');
	openAncestorDetails(alert ?? formElement);
	return false;
}

export function focusFormAfterFailure(
	formElement: HTMLFormElement | null | undefined,
	submitter?: HTMLElement | null
): boolean {
	if (!formElement) return false;
	if (focusFirstInvalidControl(formElement)) return true;

	const active = typeof document !== 'undefined' ? document.activeElement : null;
	if (
		active &&
		typeof formElement.contains === 'function' &&
		formElement.contains(active) &&
		active !== formElement &&
		isEnabledControl(active)
	) {
		openAncestorDetails(active);
		return true;
	}

	if (isEnabledControl(submitter)) {
		openAncestorDetails(submitter);
		submitter.focus();
		return true;
	}

	if (typeof formElement.querySelector === 'function') {
		const fallback = formElement.querySelector<HTMLElement>(
			'input:not([type="hidden"]):not(:disabled), select:not(:disabled), textarea:not(:disabled), button:not(:disabled)'
		);
		if (fallback && isEnabledControl(fallback)) {
			openAncestorDetails(fallback);
			fallback.focus();
			return true;
		}
	}
	return false;
}

export type EnhanceValidatedFormOptions = {
	onStart?: () => void;
	onResult?: (result: EnhanceResult) => void | Promise<void>;
	onFinish?: () => void;
	submit?: SubmitFunction;
};

export function enhanceValidatedForm(
	formElement: HTMLFormElement,
	options: EnhanceValidatedFormOptions = {}
) {
	let currentOptions = options;
	formElement.noValidate = true;

	const submit: SubmitFunction = (input) => {
		const activeOptions = currentOptions;
		if (activeOptions.submit) {
			return activeOptions.submit(input);
		}
		const { formElement: submittedForm, submitter } = input ?? {};
		const targetForm = submittedForm ?? formElement;
		activeOptions.onStart?.();
		let finished = false;
		const finishOnce = () => {
			if (finished) return;
			finished = true;
			activeOptions.onFinish?.();
		};
		return async ({ result, update }) => {
			try {
				await activeOptions.onResult?.(result);
				await update({
					reset: result.type === 'success',
					...(result.type === 'failure' ? { navigate: false } : {})
				});
				if (result.type === 'failure') {
					finishOnce();
					await tick();
					focusFormAfterFailure(targetForm, submitter ?? null);
				}
			} finally {
				finishOnce();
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
