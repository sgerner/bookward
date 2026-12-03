import { enhance, type SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';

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

export function openAncestorDetails(
	element: { closest?: (selector: string) => unknown } | null | undefined
): void {
	if (!element || typeof element.closest !== 'function') return;
	let details =
		(element.closest('details') as (HTMLDetailsElement & { parentElement?: Element | null }) | null) ??
		null;
	while (details) {
		details.open = true;
		const parent = details.parentElement;
		details =
			parent && typeof parent.closest === 'function'
				? (parent.closest('details') as HTMLDetailsElement | null)
				: null;
	}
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
	const rawAction = formElement?.getAttribute?.('action') ?? '';
	const slashIndex = rawAction.indexOf('?/');
	if (slashIndex !== -1) {
		return rawAction.slice(slashIndex + 2).split('&')[0] ?? '';
	}
	return '';
}

function isEnabledControl(node: unknown): node is HTMLElement {
	if (!node || typeof node !== 'object') return false;
	if (typeof (node as HTMLElement).focus !== 'function') return false;
	if ('disabled' in node && Boolean((node as HTMLInputElement | HTMLButtonElement).disabled)) {
		return false;
	}
	if (
		typeof (node as HTMLElement).hasAttribute === 'function' &&
		(node as HTMLElement).hasAttribute('disabled')
	) {
		return false;
	}
	if ('isConnected' in node && (node as Node).isConnected === false) {
		return false;
	}
	return true;
}

function focusInvalidElement(formElement: HTMLFormElement): boolean {
	if (typeof formElement.querySelector !== 'function') return false;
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

export function focusFirstInvalidControl(
	formElement: HTMLFormElement | null | undefined,
	fallbackSubmitter?: HTMLElement | null
): boolean {
	if (!formElement) return false;
	if (focusInvalidElement(formElement)) return true;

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
		(lostFocus && typeof formElement.querySelector === 'function'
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

export function focusFormAfterFailure(
	formElement: HTMLFormElement | null | undefined,
	submitter?: HTMLElement | null
): boolean {
	if (!formElement) return false;
	if (focusInvalidElement(formElement)) return true;

	const doc =
		formElement.ownerDocument ?? (typeof document !== 'undefined' ? document : undefined);
	const active = doc?.activeElement ?? null;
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
	formId?: FormIdResolver;
	setFormError?: (state: NonNullable<StructuredFormState> | null) => void;
	shouldCancel?: (params: {
		submitter: HTMLElement | null;
		formElement: HTMLFormElement;
	}) => boolean;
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
	let pending = false;
	formElement.noValidate = true;

	const submit: SubmitFunction = (input) => {
		const activeOptions = currentOptions;
		if (activeOptions.submit) {
			return activeOptions.submit(input);
		}
		const { action, formData, formElement: submittedForm, submitter: rawSubmitter, cancel } =
			input ?? {};
		const targetForm = submittedForm ?? formElement;
		const submitter = rawSubmitter ?? null;
		if (
			pending ||
			activeOptions.shouldCancel?.({ submitter, formElement: targetForm }) ||
			submitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		pending = true;
		const doc = targetForm?.ownerDocument;
		const hadSubmitterFocus = Boolean(submitter && doc?.activeElement === submitter);
		activeOptions.onStart?.();
		const resolvedFormId = activeOptions.setFormError
			? typeof activeOptions.formId === 'function'
				? activeOptions.formId({ action, formData, formElement: targetForm })
				: activeOptions.formId || actionFormId(action, targetForm)
			: '';

		let finished = false;
		const finishOnce = () => {
			if (finished) return;
			finished = true;
			pending = false;
			activeOptions.onFinish?.();
		};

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
					finishOnce();
					await tick();
					focusFirstInvalidControl(targetForm, hadSubmitterFocus ? submitter : null);
					return;
				}
				activeOptions.setFormError?.(null);
				await update({
					reset: result.type === 'success',
					...(result.type === 'failure' ? { navigate: false } : {})
				});
				if (
					(result.type === 'failure' || result.type === 'error') &&
					targetForm?.isConnected !== false
				) {
					finishOnce();
					await tick();
					focusFirstInvalidControl(targetForm, hadSubmitterFocus ? submitter : null);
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
				finishOnce();
				await tick();
				focusFirstInvalidControl(targetForm, hadSubmitterFocus ? submitter : null);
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
			pending = false;
			enhanced?.destroy?.();
			formElement.noValidate = false;
		}
	};
}
