import type { SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';
import { focusFirstInvalidControl } from '#lib/form-errors.js';
import {
	createOptimisticSubmit,
	runWorkspaceUpdate,
	type ActionResultLike,
	type OptimisticChange
} from '#lib/reader-form-actions.js';
import {
	parseOptionalReadAtInput,
	READ_DATE_INPUT_VALIDATION_MESSAGE,
	resolveBrowserTimeZone
} from '#lib/reading-history-dates.js';
import {
	captureSubmitterFocus,
	restoreSubmitterFocusAfterUpdate,
	type SubmitterFocusSnapshot
} from '#lib/submitter-focus.js';

function extractActionFieldErrors(result: ActionResultLike): Record<string, string> {
	if (result.type !== 'failure' || !result.data || typeof result.data !== 'object') {
		return {};
	}
	const raw = (result.data as { fieldErrors?: unknown }).fieldErrors;
	if (!raw || typeof raw !== 'object') return {};
	const cleaned: Record<string, string> = {};
	for (const [field, value] of Object.entries(raw as Record<string, unknown>)) {
		if (typeof value === 'string' && value.trim()) cleaned[field] = value.trim();
	}
	return cleaned;
}

export function createMarkReadSubmit<TData = Record<string, unknown>>(options: {
	bookId: number;
	isPending?: (key: string) => boolean;
	setError: (message: string) => void;
	setFieldErrors?: (fieldErrors: Record<string, string>) => void;
	setPending: (key: string, pending: boolean) => void;
	startOptimistic: (formData: FormData) => OptimisticChange | void;
	closeModal?: () => void;
	onSuccess: (data?: TData, formData?: FormData) => void;
	getView?: () => string;
	onSuccessResult?: (data: Record<string, unknown> | undefined) => void;
	flushTelemetry?: () => Promise<void> | void;
}): SubmitFunction {
	return createOptimisticSubmit<SubmitterFocusSnapshot>({
		key: `shortlist-read-${options.bookId}`,
		validateBeforeGuard: ({ formData, formElement }) => {
			const dateInput = formElement?.querySelector?.('input[name="read_at"]') as
				| HTMLInputElement
				| null
				| undefined;
			let timezone = String(formData.get('timezone') ?? '').trim();
			if (!timezone) {
				const resolvedTimezone = resolveBrowserTimeZone();
				if (resolvedTimezone) formData.set('timezone', resolvedTimezone);
				timezone = String(formData.get('timezone') ?? '').trim();
			}
			const rawReadAtEntry = formData.get('read_at');
			const badDateInput = dateInput?.validity?.badInput === true;
			const invalidType = rawReadAtEntry !== null && typeof rawReadAtEntry !== 'string';
			const rawReadAt =
				typeof rawReadAtEntry === 'string'
					? rawReadAtEntry
					: typeof dateInput?.value === 'string'
						? dateInput.value
						: '';
			const parsedReadAt =
				badDateInput || invalidType
					? ({ ok: false, message: READ_DATE_INPUT_VALIDATION_MESSAGE } as const)
					: parseOptionalReadAtInput(rawReadAt, timezone || undefined);
			if (!parsedReadAt.ok) {
				if (options.setFieldErrors) {
					options.setFieldErrors({ read_at: parsedReadAt.message });
					options.setError('');
					void tick().then(() => focusFirstInvalidControl(formElement));
				} else {
					options.setError(parsedReadAt.message);
					dateInput?.focus?.();
				}
				return false;
			}
			return true;
		},
		isPending: options.isPending,
		getView: options.getView,
		setPending: options.setPending,
		onBeforeOptimistic: ({ formElement, submitter }) => {
			const focus = captureSubmitterFocus(formElement, submitter);
			options.setFieldErrors?.({});
			options.setError('');
			return focus;
		},
		startOptimistic: ({ formData }) => options.startOptimistic(formData),
		flushTelemetry: options.flushTelemetry,
		reportError: options.setError,
		prepareSuccess: async ({ result }, change) => {
			if (result.type !== 'success') return;
			options.closeModal?.();
			change?.beforeUpdate?.();
			await tick();
		},
		onNonSuccess: ({ result }) => {
			const responseFieldErrors = extractActionFieldErrors(result);
			if (options.setFieldErrors && Object.keys(responseFieldErrors).length > 0) {
				options.setFieldErrors(responseFieldErrors);
				options.setError('');
			} else {
				options.setFieldErrors?.({});
				options.setError(actionResultMessage(result));
			}
		},
		onSuccess: async ({ successData, update, ctx }) => {
			await runWorkspaceUpdate({ update, reload: false });
			options.onSuccess(successData as TData | undefined, ctx.formData);
			options.onSuccessResult?.(successData);
		},
		onFinally: async ({ failed, ctx, state }) => {
			if (!failed) return;
			await tick();
			const focusedInvalid =
				typeof ctx.formElement?.querySelector === 'function'
					? focusFirstInvalidControl(
							ctx.formElement,
							state.hadFocus ? state.submitter : null
						)
					: false;
			if (!focusedInvalid && state.hadFocus) {
				await restoreSubmitterFocusAfterUpdate(state);
			}
		}
	});
}
