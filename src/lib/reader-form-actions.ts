import type { SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';
import { focusFirstInvalidControl } from '#lib/form-errors.js';
import { reconcilePendingFocusAfterUpdate } from '#lib/pending-focus.js';
import {
	parseOptionalReadAtInput,
	READ_DATE_INPUT_VALIDATION_MESSAGE,
	resolveBrowserTimeZone,
} from '#lib/reading-history-dates.js';

export type ActionResultLike = {
	type: string;
	status?: number;
	data?: unknown;
	error?: unknown;
};

export type OptimisticChange = {
	commit?: (result?: ActionResultLike) => void;
	rollback?: () => void;
};

export function isTerminalUndoErrorStatus(status: number | undefined): boolean {
	return status === 404 || status === 409;
}

export function parseUndoFormIds(formData: FormData): number[] {
	const ids = new Set<number>();
	for (const value of formData.getAll('id')) {
		const id = Number(value);
		if (Number.isInteger(id) && id > 0) {
			ids.add(id);
		}
	}
	const rawDecisions = formData.get('decisions');
	if (typeof rawDecisions === 'string' && rawDecisions.trim()) {
		try {
			const parsed: unknown = JSON.parse(rawDecisions);
			if (Array.isArray(parsed)) {
				for (const entry of parsed) {
					if (entry && typeof entry === 'object' && 'id' in entry) {
						const id = Number((entry as { id: unknown }).id);
						if (Number.isInteger(id) && id > 0) {
							ids.add(id);
						}
					}
				}
			}
		} catch {
			// Fall back to explicit id fields when JSON is malformed.
		}
	}
	return [...ids];
}

const FULL_RELOAD_PENDING_KEYS = new Set([
	'sync',
	'csv-import',
	'goodreads-csv',
	'rebuild-embeddings',
	'restore-backup'
]);

const RESET_ON_SUCCESS_PENDING_KEYS = new Set([
	'source',
	'create-api-token',
	'csv-import',
	'goodreads-csv',
	'restore-backup'
]);

export function shouldResetPendingForm(key: string): boolean {
	return RESET_ON_SUCCESS_PENDING_KEYS.has(key);
}

export function shouldReloadPendingAction(params: {
	key: string;
	action?: URL;
	formData: FormData;
	resultData?: Record<string, unknown>;
	shouldReloadSourceToggle?: (resultData?: Record<string, unknown>, formData?: FormData) => boolean;
}): boolean {
	const { key, action, formData, resultData } = params;
	if (resultData && typeof resultData.reloadWorkspace === 'boolean') {
		if (key === 'toggle-default' || key.startsWith('toggle-source-')) {
			return (
				resultData.reloadWorkspace ||
				Boolean(params.shouldReloadSourceToggle?.(resultData, formData))
			);
		}
		return resultData.reloadWorkspace;
	}
	if (FULL_RELOAD_PENDING_KEYS.has(key)) {
		return true;
	}
	if (key === 'goodreads-rss') {
		const actionQuery = action?.search ?? '';
		if (actionQuery.includes('disconnectGoodreads')) return false;
		return Boolean(String(formData.get('url') ?? '').trim());
	}
	if (key === 'toggle-default' || key.startsWith('toggle-source-')) {
		return Boolean(params.shouldReloadSourceToggle?.(resultData, formData));
	}
	return false;
}

function clearTransientSecretInputs(formElement: HTMLFormElement | undefined) {
	if (!formElement || typeof formElement.querySelectorAll !== 'function') return;
	for (const input of formElement.querySelectorAll('input[type="password"]')) {
		if ('value' in input) {
			(input as HTMLInputElement).value = '';
		}
	}
	for (const checkbox of formElement.querySelectorAll(
		'input[type="checkbox"][name="clear"], input[type="checkbox"][name="clearApiKey"], input[type="checkbox"][name="confirmRecoveryHold"]'
	)) {
		if ('checked' in checkbox) {
			(checkbox as HTMLInputElement).checked = false;
		}
	}
}

function applySubmitterFormData(
	formData: FormData,
	submitter: HTMLElement | null
): void {
	if (
		typeof HTMLButtonElement !== 'undefined' &&
		submitter instanceof HTMLButtonElement &&
		submitter.name &&
		!formData.has(submitter.name)
	) {
		formData.set(submitter.name, submitter.value);
	}
}

function extractActionFieldErrors(result: ActionResultLike): Record<string, string> {
	if (result.type !== 'failure' || !result.data || typeof result.data !== 'object') {
		return {};
	}
	const raw = (result.data as { fieldErrors?: unknown }).fieldErrors;
	if (!raw || typeof raw !== 'object') return {};
	const cleaned: Record<string, string> = {};
	for (const [field, value] of Object.entries(raw as Record<string, unknown>)) {
		if (typeof value === 'string' && value.trim()) {
			cleaned[field] = value.trim();
		}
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
	onSuccess: (data?: TData, formData?: FormData) => void;
	getView?: () => string;
	onSuccessResult?: (data: Record<string, unknown> | undefined) => void;
	flushTelemetry?: () => Promise<void> | void;
}): SubmitFunction {
	const key = `shortlist-read-${options.bookId}`;
	return ({ formData, formElement, submitter, cancel }) => {
		const resolvedSubmitter = submitter ?? null;
		if (
			options.isPending?.(key) ||
			resolvedSubmitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		const doc =
			formElement?.ownerDocument ??
			(typeof document !== 'undefined' ? document : undefined);
		const hadFocus = Boolean(resolvedSubmitter && doc?.activeElement === resolvedSubmitter);
		let timezone = String(formData.get('timezone') ?? '').trim();
		if (!timezone) {
			timezone = resolveBrowserTimeZone();
			if (timezone) formData.set('timezone', timezone);
		}
		const dateInput = formElement?.querySelector?.('input[name="read_at"]') as
			| HTMLInputElement
			| null
			| undefined;
		const rawReadAt = formData.has('read_at')
			? String(formData.get('read_at') ?? '')
			: String(dateInput?.value ?? '');
		const parsedReadAt = dateInput?.validity?.badInput
			? ({ ok: false, message: READ_DATE_INPUT_VALIDATION_MESSAGE } as const)
			: parseOptionalReadAtInput(rawReadAt, timezone || undefined);
		if (!parsedReadAt.ok) {
			if (options.setFieldErrors) {
				options.setFieldErrors({ read_at: parsedReadAt.message });
				options.setError('');
			} else {
				options.setError(parsedReadAt.message);
			}
			cancel?.();
			if (typeof formElement?.querySelector === 'function') {
				void tick().then(() => {
					focusFirstInvalidControl(formElement, hadFocus ? resolvedSubmitter : null);
				});
			}
			return;
		}
		const view = options.getView?.();
		if (view && !formData.has('view')) {
			formData.set('view', view);
		}
		options.setFieldErrors?.({});
		options.setError('');
		options.setPending(key, true);
		let change: OptimisticChange | void;
		try {
			change = options.startOptimistic(formData);
		} catch {
			change = undefined;
		}
		const pendingFlush = options.flushTelemetry?.();
		const handleResult: ReturnType<SubmitFunction> = async ({ update, result }) => {
			if (pendingFlush !== undefined) {
				try {
					await pendingFlush;
				} catch {
					// Telemetry is advisory and must not fail user actions.
				}
			}
			const succeeded = result.type === 'success' || result.type === 'redirect';
			let failed = !succeeded;
			const rollback = () => {
				try {
					change?.rollback?.();
				} catch {
					// A rollback must never obscure the action result.
				}
			};
			try {
				if (!succeeded) {
					rollback();
					const responseFieldErrors = extractActionFieldErrors(result);
					if (options.setFieldErrors && Object.keys(responseFieldErrors).length > 0) {
						options.setFieldErrors(responseFieldErrors);
						options.setError('');
					} else {
						options.setFieldErrors?.({});
						options.setError(actionResultMessage(result));
					}
					return;
				}
				await update({ reset: false, navigate: false, invalidateAll: false });
				const payload =
					result.type === 'success' ? (result.data as TData | undefined) : undefined;
				options.onSuccess(payload, formData);
				options.onSuccessResult?.(
					result.type === 'success'
						? (result.data as Record<string, unknown> | undefined)
						: undefined
				);
				change?.commit?.(result);
			} catch (error) {
				failed = true;
				rollback();
				options.setFieldErrors?.({});
				options.setError(
					error instanceof Error
						? error.message
						: 'The request could not be completed. Your change was reverted.'
				);
			} finally {
				options.setPending(key, false);
				if (failed) {
					await tick();
					const focusedInvalid =
						typeof formElement?.querySelector === 'function'
							? focusFirstInvalidControl(
									formElement,
									hadFocus ? resolvedSubmitter : null
								)
							: false;
					if (!focusedInvalid && hadFocus) {
						reconcilePendingFocusAfterUpdate({
							doc,
							submitter: resolvedSubmitter,
							hadFocus
						});
					}
				}
			}
		};
		return handleResult;
	};
}

export function createLibrarrWaitlistSubmit<TData = Record<string, unknown>>(options: {
	bookId: number;
	isPending?: (key: string) => boolean;
	setError: (message: string) => void;
	setMessage?: (message: string) => void;
	setPending: (key: string, pending: boolean) => void;
	startOptimistic?: (formData: FormData) => OptimisticChange | void;
	flushTelemetry?: () => Promise<void> | void;
	onBeforeReload?: () => void;
	reloadWorkspace?: () => Promise<void>;
	onSuccess?: (data?: TData, formData?: FormData) => void;
}): SubmitFunction {
	const key = `import-${options.bookId}`;
	return ({ action, formData, formElement, submitter, cancel }) => {
		const resolvedSubmitter = submitter ?? null;
		if (
			options.isPending?.(key) ||
			resolvedSubmitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		applySubmitterFormData(formData, resolvedSubmitter);
		const doc =
			formElement?.ownerDocument ??
			(typeof document !== 'undefined' ? document : undefined);
		const hadFocus = Boolean(resolvedSubmitter && doc?.activeElement === resolvedSubmitter);
		options.setError('');
		options.setMessage?.('');
		options.setPending(key, true);
		let change: OptimisticChange | void;
		try {
			change = options.startOptimistic?.(formData);
		} catch {
			change = undefined;
		}
		const pendingFlush = options.flushTelemetry?.();
		return async ({ update, result }) => {
			if (pendingFlush !== undefined) {
				try {
					await pendingFlush;
				} catch {
					// Telemetry is advisory and must not fail user actions.
				}
			}
			const succeeded = result.type === 'success' || result.type === 'redirect';
			const rollback = () => {
				try {
					change?.rollback?.();
				} catch {
					// A rollback must never obscure the action result.
				}
			};
			try {
				if (!succeeded) {
					rollback();
					options.setError(
						actionResultMessage(result, 'Librarr could not waitlist that book.')
					);
					return;
				}
				const rawData =
					result.type === 'success'
						? (result.data as Record<string, unknown> | undefined)
						: undefined;
				const reloadWorkspace = shouldReloadPendingAction({
					key,
					action,
					formData,
					resultData: rawData
				});
				if (reloadWorkspace) {
					options.onBeforeReload?.();
				}
				if (reloadWorkspace && options.reloadWorkspace) {
					await options.reloadWorkspace();
					await update({
						reset: false,
						navigate: false,
						invalidateAll: false
					});
				} else {
					await update({
						reset: false,
						navigate: false,
						invalidateAll: reloadWorkspace
					});
				}
				const payload =
					result.type === 'success' ? (result.data as TData | undefined) : undefined;
				const resolvedMessage =
					typeof rawData?.message === 'string' && rawData.message.trim()
						? rawData.message.trim()
						: 'Book added to the Librarr wishlist.';
				options.setMessage?.(resolvedMessage);
				options.onSuccess?.(payload, formData);
				change?.commit?.(result);
			} catch (error) {
				rollback();
				options.setError(
					error instanceof Error
						? error.message
						: 'The request could not be completed. Your change was reverted.'
				);
			} finally {
				options.setPending(key, false);
				if (hadFocus) {
					await tick();
					reconcilePendingFocusAfterUpdate({
						doc,
						submitter: resolvedSubmitter,
						hadFocus,
						fallback: [
							() =>
								formElement?.querySelector<HTMLElement>(
									'button[type="submit"]:not(:disabled)'
								) ?? null
						]
					});
				}
			}
		};
	};
}

export function createUndoDecisionSubmit<
	TData = Record<string, unknown>,
	TState = void
>(options: {
	key: string;
	isPending?: (key: string) => boolean;
	setPending: (key: string, pending: boolean) => void;
	startOptimistic: (formData: FormData) => OptimisticChange | void;
	clearUndoKey: (key: string) => void;
	clearUndoSnapshots?: (ids: number[]) => void;
	announceError: (message: string) => void;
	getView?: () => string;
	onSuccess?: (data?: TData, formData?: FormData) => void;
	flushTelemetry?: () => Promise<void> | void;
	onFailure?: (params: {
		status: number;
		terminalConflict: boolean;
		ids: number[];
		data?: TData;
		formData: FormData;
	}) => void;
	onBeforeOptimistic?: (params: {
		formData: FormData;
		submitter: HTMLElement | null;
		ids: number[];
	}) => TState;
	onAfterOptimistic?: (state: TState) => void;
	onFinally?: (params: {
		failed: boolean;
		terminalConflict: boolean;
		submitter: HTMLElement | null;
		state: TState;
	}) => void | Promise<void>;
}): SubmitFunction {
	return ({ formData, submitter, cancel }) => {
		const resolvedSubmitter = submitter ?? null;

		if (
			options.isPending?.(options.key) ||
			resolvedSubmitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		const view = options.getView?.();
		if (view && !formData.has('view')) {
			formData.set('view', view);
		}
		const ids = parseUndoFormIds(formData);
		const state = options.onBeforeOptimistic?.({
			formData,
			submitter: resolvedSubmitter,
			ids
		}) as TState;
		options.setPending(options.key, true);
		let change: OptimisticChange | void;
		try {
			change = options.startOptimistic(formData);
		} catch {
			change = undefined;
		}
		options.onAfterOptimistic?.(state);
		const pendingFlush = options.flushTelemetry?.();
		return async ({ update, result }) => {
			if (pendingFlush !== undefined) {
				try {
					await pendingFlush;
				} catch {
					// Telemetry is advisory and must not fail user actions.
				}
			}
			const succeeded = result.type === 'success' || result.type === 'redirect';
			let failed = !succeeded;
			const status =
				'status' in result && typeof result.status === 'number' ? result.status : undefined;
			const terminalConflict = !succeeded && isTerminalUndoErrorStatus(status);
			const rollback = () => {
				try {
					change?.rollback?.();
				} catch {
					// A rollback must never obscure the action result.
				}
			};
			try {
				if (!succeeded) {
					rollback();
				}
				if (terminalConflict) {
					options.clearUndoSnapshots?.(ids);
					options.clearUndoKey(options.key);
				}
				if (result.type === 'error') {
					options.announceError(actionResultMessage(result));
					return;
				}
				await update({ reset: false, navigate: false, invalidateAll: false });
				if (succeeded) {
					options.clearUndoKey(options.key);
					const payload =
						result.type === 'success' ? (result.data as TData | undefined) : undefined;
					options.onSuccess?.(payload, formData);
					change?.commit?.(result);
				} else if (result.type === 'failure') {
					options.onFailure?.({
						status: result.status,
						terminalConflict,
						ids,
						data: result.data as TData | undefined,
						formData
					});
				}
			} catch (error) {
				failed = true;
				rollback();
				options.announceError(
					error instanceof Error
						? error.message
						: 'The request could not be completed. Your change was reverted.'
				);
			} finally {
				options.setPending(options.key, false);
				await options.onFinally?.({
					failed,
					terminalConflict,
					submitter: resolvedSubmitter,
					state
				});
			}
		};
	};
}

export function createPendingActionSubmit<
	TData = Record<string, unknown>,
	TState = void
>(options: {
	key: string;
	isPending?: (key: string) => boolean;
	shouldCancel?: (params: {
		key: string;
		submitter: HTMLElement | null;
		formElement?: HTMLFormElement;
		formData: FormData;
	}) => boolean;
	setPending: (key: string, pending: boolean) => void;
	startOptimistic?: (
		formData: FormData,
		context: { action: URL; submitter: HTMLElement | null }
	) => OptimisticChange | void;
	announceError: (message: string) => void;
	getView?: () => string;
	refreshWorkspace?: () => Promise<void>;
	flushTelemetry?: () => Promise<void> | void;
	onBeforeReload?: () => void;
	shouldReloadSourceToggle?: (resultData?: Record<string, unknown>, formData?: FormData) => boolean;
	reloadWorkspace?: () => Promise<void>;
	onSuccess?: (params: {
		key: string;
		data?: TData;
		formData: FormData;
		state: TState;
		reloadedWorkspace: boolean;
		formElement?: HTMLFormElement;
	}) => void;
	onFailureData?: (params: {
		key: string;
		data?: TData;
		formData: FormData;
	}) => void;
	onBeforeOptimistic?: (params: {
		formData: FormData;
		submitter: HTMLElement | null;
		formElement?: HTMLFormElement;
	}) => TState;
	onAfterOptimistic?: (state: TState) => void;
	onFinally?: (params: {
		failed: boolean;
		submitter: HTMLElement | null;
		formElement?: HTMLFormElement;
		state: TState;
	}) => void | Promise<void>;
}): SubmitFunction {
	return ({ action, formData, formElement, submitter, cancel }) => {
		const resolvedSubmitter = submitter ?? null;
		const isLlmTest =
			options.key === 'llm-rerank' && Boolean(action?.search.includes('testLlmRerank'));
		const pendingKey = isLlmTest ? 'llm-rerank-test' : options.key;
		if (
			options.isPending?.(options.key) ||
			options.isPending?.(pendingKey) ||
			(options.key === 'llm-rerank' && options.isPending?.('llm-rerank-test')) ||
			options.shouldCancel?.({
				key: options.key,
				submitter: resolvedSubmitter,
				formElement,
				formData
			}) ||
			resolvedSubmitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		const view = options.getView?.();
		if (view && !formData.has('view')) {
			formData.set('view', view);
		}
		applySubmitterFormData(formData, resolvedSubmitter);
		const state = options.onBeforeOptimistic?.({
			formData,
			submitter: resolvedSubmitter,
			formElement
		}) as TState;
		options.setPending(pendingKey, true);
		let change: OptimisticChange | void;
		if (!isLlmTest) {
			try {
				change = options.startOptimistic?.(formData, { action, submitter: resolvedSubmitter });
			} catch {
				change = undefined;
			}
		}
		options.onAfterOptimistic?.(state);
		const pendingFlush = options.flushTelemetry?.();
		return async ({ update, result }) => {
			if (pendingFlush !== undefined) {
				try {
					await pendingFlush;
				} catch {
					// Telemetry is advisory and must not fail user actions.
				}
			}
			const succeeded = result.type === 'success' || result.type === 'redirect';
			let failed = !succeeded;
			const rollback = () => {
				try {
					change?.rollback?.();
				} catch {
					// A rollback must never obscure the action result.
				}
			};
			try {
				if (!succeeded) {
					rollback();
				}
				if (result.type === 'error') {
					options.announceError(actionResultMessage(result));
					return;
				}
				const rawData =
					result.type === 'success' || result.type === 'failure'
						? (result.data as Record<string, unknown> | undefined)
						: undefined;
				const reloadWorkspace = succeeded
					? shouldReloadPendingAction({
							key: pendingKey,
							action,
							formData,
							resultData: rawData,
							shouldReloadSourceToggle: options.shouldReloadSourceToggle
						})
					: false;
				const resetForm = succeeded && shouldResetPendingForm(pendingKey);
				if (reloadWorkspace) options.onBeforeReload?.();
				const workspaceReloader = options.reloadWorkspace ?? options.refreshWorkspace;
				if (reloadWorkspace && workspaceReloader) {
					await workspaceReloader();
					await update({
						reset: resetForm,
						navigate: false,
						invalidateAll: false
					});
				} else {
					await update({
						reset: resetForm,
						navigate: false,
						invalidateAll: reloadWorkspace
					});
				}
				if (succeeded) {
					if (!resetForm && !isLlmTest) {
						clearTransientSecretInputs(formElement);
					}
					options.onSuccess?.({
						key: pendingKey,
						data: rawData as TData | undefined,
						formData,
						state,
						reloadedWorkspace: reloadWorkspace,
						formElement
					});
					change?.commit?.(result);
				} else if (result.type === 'failure' && rawData) {
					options.onFailureData?.({
						key: pendingKey,
						data: rawData as TData | undefined,
						formData
					});
				}
			} catch (error) {
				failed = true;
				rollback();
				options.announceError(
					error instanceof Error
						? error.message
						: 'The request could not be completed. Your change was reverted.'
				);
			} finally {
				options.setPending(pendingKey, false);
				await options.onFinally?.({
					failed,
					submitter: resolvedSubmitter,
					formElement,
					state
				});
			}
		};
	};
}

export function createSourceEditSubmit<
	TData = Record<string, unknown>,
	TState = void
>(options: {
	sourceId: number;
	isPending?: (key: string) => boolean;
	setPending: (key: string, pending: boolean) => void;
	onBeforeSubmit?: (params: {
		formData: FormData;
		submitter: HTMLElement | null;
		formElement?: HTMLFormElement;
	}) => TState;
	saveDraft: (sourceId: number, draft: { label: string; url: string }) => void;
	clearDraft: (sourceId: number) => void;
	setOpen: (sourceId: number, open: boolean) => void;
	announceError: (message: string) => void;
	onSuccess?: (data?: TData, formData?: FormData) => void;
	onFinally?: (params: {
		submitter: HTMLElement | null;
		formElement?: HTMLFormElement;
		state: TState;
	}) => void | Promise<void>;
}): SubmitFunction {
	const key = `edit-source-${options.sourceId}`;
	return ({ formData, formElement, submitter, cancel }) => {
		const resolvedSubmitter = submitter ?? null;
		if (
			options.isPending?.(key) ||
			resolvedSubmitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		applySubmitterFormData(formData, resolvedSubmitter);
		const doc =
			formElement?.ownerDocument ??
			(typeof document !== 'undefined' ? document : undefined);
		const hadFocus = Boolean(resolvedSubmitter && doc?.activeElement === resolvedSubmitter);
		const detailsElement = formElement?.closest?.('details') ?? null;
		const state = options.onBeforeSubmit?.({
			formData,
			submitter: resolvedSubmitter,
			formElement
		}) as TState;
		options.setPending(key, true);
		const submittedLabel = String(formData.get('label') ?? '');
		const submittedUrl = String(formData.get('url') ?? '');
		options.saveDraft(options.sourceId, { label: submittedLabel, url: submittedUrl });
		options.setOpen(options.sourceId, true);
		return async ({ update, result }) => {
			const succeeded = result.type === 'success' || result.type === 'redirect';
			try {
				if (result.type === 'error') {
					options.announceError(actionResultMessage(result));
					return;
				}
				await update({ reset: false, navigate: false, invalidateAll: false });
				if (succeeded) {
					const payload =
						result.type === 'success' ? (result.data as TData | undefined) : undefined;
					options.clearDraft(options.sourceId);
					options.setOpen(options.sourceId, false);
					options.onSuccess?.(payload, formData);
				}
			} catch (error) {
				options.announceError(
					error instanceof Error ? error.message : 'The request could not be completed.'
				);
			} finally {
				options.setPending(key, false);
				if (hadFocus) {
					await tick();
					reconcilePendingFocusAfterUpdate({
						doc,
						submitter: resolvedSubmitter,
						hadFocus,
						fallback: [
							() =>
								formElement?.querySelector<HTMLElement>(
									'button[type="submit"]:not(:disabled)'
								) ?? null,
							() => detailsElement?.querySelector<HTMLElement>('summary') ?? null
						]
					});
				}
				await options.onFinally?.({
					submitter: resolvedSubmitter,
					formElement,
					state
				});
			}
		};
	};
}

export function createLogoutSubmit(options: {
	isPending?: () => boolean;
	setPending: (pending: boolean) => void;
	closeMenu: (closeOptions?: { restoreFocus?: boolean }) => void;
	announceError: (message: string) => void;
	notifyLogout?: () => void;
}): SubmitFunction {
	return (input) => {
		const resolvedSubmitter = input?.submitter ?? null;
		if (
			options.isPending?.() ||
			resolvedSubmitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			input?.cancel?.();
			return;
		}
		options.setPending(true);
		return async ({ update, result }) => {
			const succeeded = result.type === 'success' || result.type === 'redirect';
			try {
				if (!succeeded) {
					options.closeMenu({ restoreFocus: true });
					options.announceError(actionResultMessage(result, 'Sign-out could not be completed.'));
					return;
				}
				options.closeMenu({ restoreFocus: false });
				if (options.notifyLogout) {
					options.notifyLogout();
				} else if (typeof window !== 'undefined') {
					window.dispatchEvent(new CustomEvent('bookward:logout'));
				}
				await update();
			} catch (error) {
				options.closeMenu({ restoreFocus: true });
				options.announceError(
					error instanceof Error ? error.message : 'Sign-out could not be completed.'
				);
			} finally {
				options.setPending(false);
			}
		};
	};
}
