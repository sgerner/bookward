import { enhance, type SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';

type EnhanceCallback = Exclude<Awaited<ReturnType<SubmitFunction>>, void>;
export type EnhanceResult = Parameters<EnhanceCallback>[0]['result'];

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
	let details = element?.closest?.('details') ?? null;
	while (details) {
		details.open = true;
		details = details.parentElement?.closest?.('details') ?? null;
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

export function adminFormId(context: FormIdContext): string {
	const base = actionFormId(context.action, context.formElement);
	if (!base || base === 'create') return base || 'create';
	const accountId = String(context.formData?.get('account_id') || '').trim();
	return accountId ? `${base}-${accountId}` : base;
}

export function focusFirstInvalidControl(
	formElement: HTMLFormElement | null | undefined,
	fallbackSubmitter?: HTMLElement | null
): boolean {
	if (!formElement) return false;
	const invalid = formElement.querySelector<HTMLElement>('[aria-invalid="true"]:not(:disabled)');
	if (invalid) {
		openAncestorDetails(invalid);
		invalid.focus();
		return true;
	}
	const alert = formElement.querySelector<HTMLElement>('[role="alert"]');
	openAncestorDetails(alert ?? formElement);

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
};

const SUBMIT_CONTROL_SELECTOR =
	'button[type="submit"]:not(:disabled), button:not([type]):not(:disabled), input[type="submit"]:not(:disabled), input[type="image"]:not(:disabled)';

function collectSubmitControls(
	targetForm: HTMLFormElement | null | undefined,
	submitter: HTMLElement | null
): HTMLElement[] {
	const controls: HTMLElement[] = [];
	const seen = new Set<HTMLElement>();
	const add = (element: HTMLElement | null | undefined) => {
		if (element && !seen.has(element)) {
			seen.add(element);
			controls.push(element);
		}
	};

	const queriedAll = targetForm?.querySelectorAll?.<HTMLElement>(SUBMIT_CONTROL_SELECTOR);
	if (queriedAll) {
		for (const control of Array.from(queriedAll)) {
			add(control);
		}
	} else {
		add(targetForm?.querySelector?.<HTMLElement>(SUBMIT_CONTROL_SELECTOR));
	}
	add(submitter);
	return controls;
}

export function enhanceValidatedForm(
	formElement: HTMLFormElement,
	options: EnhanceValidatedFormOptions = {}
) {
	let currentOptions = options;
	let pending = false;
	let restorePendingAria: (() => void) | null = null;
	formElement.noValidate = true;

	const submit: SubmitFunction = (input) => {
		const { action, formData, formElement: submittedForm, submitter: rawSubmitter, cancel } =
			input ?? {};
		const targetForm = submittedForm ?? formElement;
		const submitter = rawSubmitter ?? null;
		const activeOptions = currentOptions;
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

		const submitControls = collectSubmitControls(targetForm, submitter);
		const ariaSnapshot = submitControls.map((control) => ({
			control,
			ariaDisabled: control?.getAttribute?.('aria-disabled') ?? null,
			ariaBusy: control?.getAttribute?.('aria-busy') ?? null
		}));
		const activeSubmitter = submitter ?? submitControls[0] ?? null;
		for (const control of submitControls) {
			control?.setAttribute?.('aria-disabled', 'true');
		}
		activeSubmitter?.setAttribute?.('aria-busy', 'true');

		let restored = false;
		const restoreAria = () => {
			if (restored) return;
			restored = true;
			if (restorePendingAria === restoreAria) {
				restorePendingAria = null;
			}
			for (const { control, ariaDisabled, ariaBusy } of ariaSnapshot) {
				if (ariaDisabled === null) {
					control?.removeAttribute?.('aria-disabled');
				} else {
					control?.setAttribute?.('aria-disabled', ariaDisabled);
				}
				if (ariaBusy === null) {
					control?.removeAttribute?.('aria-busy');
				} else {
					control?.setAttribute?.('aria-busy', ariaBusy);
				}
			}
		};
		restorePendingAria = restoreAria;

		let resolvedFormId = '';
		try {
			activeOptions.onStart?.();
			resolvedFormId = activeOptions.setFormError
				? typeof activeOptions.formId === 'function'
					? activeOptions.formId({ action, formData, formElement: targetForm })
					: activeOptions.formId || actionFormId(action, targetForm)
				: '';
		} catch (error) {
			pending = false;
			restoreAria();
			throw error;
		}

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
					focusFirstInvalidControl(targetForm, hadSubmitterFocus ? submitter : null);
					return;
				}
				activeOptions.setFormError?.(null);
				await update({ reset: result.type === 'success' });
				if (
					(result.type === 'failure' || result.type === 'error') &&
					targetForm?.isConnected !== false
				) {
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
				await tick();
				focusFirstInvalidControl(targetForm, hadSubmitterFocus ? submitter : null);
			} finally {
				pending = false;
				restoreAria();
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
			pending = false;
			restorePendingAria?.();
			enhanced?.destroy?.();
			formElement.noValidate = false;
		}
	};
}
