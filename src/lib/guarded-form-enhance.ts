import type { SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';
import {
	enhanceValidatedForm,
	focusFormAfterFailure,
	type EnhanceResult,
	type StructuredFormState
} from '#lib/form-errors.js';

export type GuardedActionResult = EnhanceResult;

export type FormIdContext = {
	action?: URL | null;
	formData?: FormData | null;
	formElement?: HTMLFormElement | null;
};

export type FormIdResolver = string | ((context: FormIdContext) => string);

export type GuardedActionErrorKind =
	| 'auth_required'
	| 'must_change_password'
	| 'origin_rejected'
	| 'profile_mismatch'
	| 'conflict'
	| 'rate_limited'
	| 'restore_fence'
	| 'service_auth_mismatch'
	| 'unavailable'
	| 'action_error';

export type ClassifiedGuardedActionError = {
	errorKind: GuardedActionErrorKind;
	status?: number;
	code?: string;
	rateLimited: boolean;
};

function readPayloadCode(payload: unknown): string | undefined {
	if (!payload || typeof payload !== 'object') return undefined;
	const code = (payload as Record<string, unknown>).code;
	return typeof code === 'string' && code.trim() ? code.trim() : undefined;
}

function readPayloadRateLimited(payload: unknown): boolean {
	if (!payload || typeof payload !== 'object') return false;
	return Boolean((payload as Record<string, unknown>).rateLimited);
}

function readPayloadText(payload: unknown): string {
	if (typeof payload === 'string') return payload;
	if (!payload || typeof payload !== 'object') return '';
	const record = payload as Record<string, unknown>;
	if (typeof record.message === 'string' && record.message.trim()) return record.message;
	if (typeof record.detail === 'string' && record.detail.trim()) return record.detail;
	return '';
}

export function classifyGuardedActionError(input: {
	status?: number;
	payload?: unknown;
}): ClassifiedGuardedActionError {
	const { status, payload } = input;
	const code = readPayloadCode(payload);
	const rateLimited = readPayloadRateLimited(payload) || code === 'rate_limited' || status === 429;

	let errorKind: GuardedActionErrorKind = 'action_error';
	if (code === 'must_change_password') {
		errorKind = 'must_change_password';
	} else if (code === 'session_required' || code === 'reauth_required' || status === 401) {
		errorKind = 'auth_required';
	} else if (code === 'profile_mismatch') {
		errorKind = 'profile_mismatch';
	} else if (code === 'restore_fence') {
		errorKind = 'restore_fence';
	} else if (code === 'service_auth_mismatch') {
		errorKind = 'service_auth_mismatch';
	} else if (rateLimited) {
		errorKind = 'rate_limited';
	} else if (status === 403) {
		errorKind = 'origin_rejected';
	} else if (status === 409) {
		const text = readPayloadText(payload);
		errorKind = /different profile|stale profile/i.test(text) ? 'profile_mismatch' : 'conflict';
	} else if (code === 'engine_unavailable' || (typeof status === 'number' && status >= 500)) {
		errorKind = 'unavailable';
	}

	return {
		errorKind,
		...(typeof status === 'number' ? { status } : {}),
		...(code ? { code } : {}),
		rateLimited
	};
}

function buildGuardedErrorState(params: {
	formId: string;
	status?: number;
	payload?: unknown;
	message: string;
}): NonNullable<StructuredFormState> {
	const classified = classifyGuardedActionError({
		status: params.status,
		payload: params.payload
	});
	return {
		formId: params.formId,
		error: true,
		fieldErrors: {},
		message: params.message,
		errorKind: classified.errorKind,
		...(classified.status !== undefined ? { status: classified.status } : {}),
		...(classified.code ? { code: classified.code } : {}),
		...(classified.rateLimited ? { rateLimited: true } : {})
	};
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
	const rawAction =
		formElement && typeof formElement.getAttribute === 'function'
			? (formElement.getAttribute('action') ?? '')
			: '';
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

export function resolveFormId(
	resolver: FormIdResolver | undefined,
	context: FormIdContext
): string {
	if (typeof resolver === 'function') {
		return resolver(context);
	}
	return resolver || actionFormId(context.action, context.formElement);
}

export type GuardedFormEnhanceOptions = {
	formId?: FormIdResolver;
	setFormError: (state: NonNullable<StructuredFormState> | null) => void;
	shouldCancel?: (params: {
		submitter: HTMLElement | null;
		formElement: HTMLFormElement | null;
	}) => boolean;
	setPending?: (pending: boolean) => void;
	onStart?: () => void;
	onResult?: (result: GuardedActionResult) => void | Promise<void>;
	onFinish?: () => void;
	fallbackFormElement?: HTMLFormElement | null;
};

export function createGuardedFormEnhance(options: GuardedFormEnhanceOptions): SubmitFunction {
	let pending = false;
	return (input) => {
		const {
			action,
			formData,
			formElement: submittedForm,
			submitter: rawSubmitter,
			cancel
		} = input ?? {};
		const targetForm = submittedForm ?? options.fallbackFormElement ?? null;
		const submitter = rawSubmitter ?? null;
		if (
			pending ||
			options.shouldCancel?.({ submitter, formElement: targetForm }) ||
			submitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		pending = true;
		options.onStart?.();
		options.setPending?.(true);
		const resolvedFormId = resolveFormId(options.formId, {
			action,
			formData,
			formElement: targetForm
		});

		let finished = false;
		const finishOnce = () => {
			if (finished) return;
			finished = true;
			pending = false;
			options.setPending?.(false);
			options.onFinish?.();
		};

		return async ({ result, update }) => {
			try {
				await options.onResult?.(result);
				if (result.type === 'error') {
					options.setFormError(
						buildGuardedErrorState({
							formId: resolvedFormId,
							status: result.status,
							payload: result.error,
							message: actionResultMessage(result)
						})
					);
					finishOnce();
					await tick();
					focusFormAfterFailure(targetForm, submitter);
					return;
				}
				options.setFormError(null);
				await update({
					reset: result.type === 'success',
					...(result.type === 'failure' ? { navigate: false } : {})
				});
				if (result.type === 'failure') {
					finishOnce();
					await tick();
					focusFormAfterFailure(targetForm, submitter);
				}
			} catch (error) {
				options.setFormError(
					buildGuardedErrorState({
						formId: resolvedFormId,
						payload: error,
						message:
							error instanceof Error && error.message.trim()
								? error.message
								: actionResultMessage({ type: 'error', error })
					})
				);
				finishOnce();
				await tick();
				focusFormAfterFailure(targetForm, submitter);
			} finally {
				finishOnce();
			}
		};
	};
}

export type EnhanceGuardedFormOptions = Omit<GuardedFormEnhanceOptions, 'fallbackFormElement'>;

export function enhanceGuardedForm(
	formElement: HTMLFormElement,
	options: EnhanceGuardedFormOptions
) {
	let currentOptions = options;
	const guardedSubmit = createGuardedFormEnhance({
		get formId() {
			return currentOptions.formId;
		},
		setFormError: (state) => currentOptions.setFormError(state),
		shouldCancel: (params) => currentOptions.shouldCancel?.(params) ?? false,
		setPending: (next) => currentOptions.setPending?.(next),
		onStart: () => currentOptions.onStart?.(),
		onResult: (result) => currentOptions.onResult?.(result),
		onFinish: () => currentOptions.onFinish?.(),
		fallbackFormElement: formElement
	});
	const action = enhanceValidatedForm(formElement, {
		submit: guardedSubmit
	});

	return {
		update(nextOptions: EnhanceGuardedFormOptions) {
			currentOptions = nextOptions;
		},
		destroy() {
			action.destroy();
		}
	};
}
