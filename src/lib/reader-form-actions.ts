import type { SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';
import { focusFirstInvalidControl } from '#lib/form-errors.js';
import {
	reconcilePendingFocusAfterUpdate,
	SOURCE_TRIAGE_FALLBACK_SELECTORS,
	type PendingFocusDocumentLike
} from '#lib/pending-focus.js';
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
	beforeUpdate?: () => void;
	commit?: (result?: ActionResultLike) => void;
	rollback?: () => void;
};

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
	'paste-source',
	'rebuild-embeddings',
	'restore-backup'
]);

const RESET_ON_SUCCESS_PENDING_KEYS = new Set([
	'source',
	'create-api-token',
	'csv-import',
	'goodreads-csv',
	'opml-import',
	'paste-source',
	'restore-backup'
]);

export function shouldResetPendingForm(
	key: string,
	resultData?: Record<string, unknown>
): boolean {
	if (key === 'paste-source') {
		const pastedImport = resultData?.pastedSourceImport as { skipped?: unknown } | undefined;
		if (pastedImport && Number(pastedImport.skipped ?? 0) > 0) {
			return false;
		}
	}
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

type SubmitResultInput = Parameters<Exclude<Awaited<ReturnType<SubmitFunction>>, void>>[0];
type SubmitResult = SubmitResultInput['result'];
type SubmitUpdate = SubmitResultInput['update'];
type PendingFocusFallback = Parameters<typeof reconcilePendingFocusAfterUpdate>[0]['fallback'];

type SubmitterFocusSnapshot = {
	doc: PendingFocusDocumentLike | undefined;
	submitter: HTMLElement | null;
	hadFocus: boolean;
};

function captureSubmitterFocus(
	formElement: HTMLFormElement | undefined,
	submitter: HTMLElement | null
): SubmitterFocusSnapshot {
	const doc =
		formElement?.ownerDocument ?? (typeof document !== 'undefined' ? document : undefined);
	return {
		doc,
		submitter,
		hadFocus: Boolean(submitter && doc?.activeElement === submitter)
	};
}

async function restoreSubmitterFocusAfterUpdate(
	snapshot: SubmitterFocusSnapshot,
	fallback?: PendingFocusFallback
): Promise<void> {
	if (!snapshot.hadFocus) return;
	await tick();
	reconcilePendingFocusAfterUpdate({
		doc: snapshot.doc,
		submitter: snapshot.submitter,
		hadFocus: snapshot.hadFocus,
		fallback
	});
}

async function runWorkspaceUpdate(params: {
	update: SubmitUpdate;
	reload: boolean;
	reset?: boolean;
	onBeforeReload?: () => void;
	reloadWorkspace?: () => Promise<void>;
	refreshWorkspace?: () => Promise<void>;
}): Promise<void> {
	const { update, reload, reset = false, onBeforeReload, reloadWorkspace, refreshWorkspace } =
		params;
	if (reload) onBeforeReload?.();
	const workspaceReloader = reload ? (reloadWorkspace ?? refreshWorkspace) : undefined;
	if (workspaceReloader) await workspaceReloader();
	await update({
		reset,
		navigate: false,
		invalidateAll: reload && !workspaceReloader
	});
}

type OptimisticSubmitContext = {
	action: URL;
	formData: FormData;
	formElement?: HTMLFormElement;
	submitter: HTMLElement | null;
};

type OptimisticResultContext<TState> = {
	result: SubmitResult;
	successData: Record<string, unknown> | undefined;
	update: SubmitUpdate;
	ctx: OptimisticSubmitContext;
	state: TState;
	pendingKey: string;
};

function createOptimisticSubmit<TState = void>(config: {
	key: string | ((ctx: OptimisticSubmitContext) => string);
	validateBeforeGuard?: (ctx: OptimisticSubmitContext) => boolean;
	isPending?: (key: string) => boolean;
	shouldCancel?: (ctx: OptimisticSubmitContext, pendingKey: string) => boolean;
	getView?: () => string;
	setPending: (key: string, pending: boolean) => void;
	onBeforeOptimistic?: (ctx: OptimisticSubmitContext, pendingKey: string) => TState;
	startOptimistic?: (
		ctx: OptimisticSubmitContext,
		state: TState,
		pendingKey: string
	) => OptimisticChange | void;
	onAfterOptimistic?: (state: TState) => void;
	prepareSuccess?: (
		params: OptimisticResultContext<TState>,
		change: OptimisticChange | void
	) => Promise<void> | void;
	flushTelemetry?: () => Promise<void> | void;
	reportError: (message: string) => void;
	onSuccess: (params: OptimisticResultContext<TState>) => Promise<void> | void;
	onNonSuccess: (params: OptimisticResultContext<TState>) => Promise<void> | void;
	onFinally?: (params: {
		failed: boolean;
		result: SubmitResult;
		ctx: OptimisticSubmitContext;
		state: TState;
	}) => Promise<void> | void;
}): SubmitFunction {
	return ({ action, formData, formElement, submitter, cancel }) => {
		const resolvedSubmitter = submitter ?? null;
		const ctx: OptimisticSubmitContext = {
			action,
			formData,
			formElement,
			submitter: resolvedSubmitter
		};
		if (config.validateBeforeGuard && !config.validateBeforeGuard(ctx)) {
			cancel?.();
			return;
		}
		const pendingKey = typeof config.key === 'function' ? config.key(ctx) : config.key;
		if (
			config.isPending?.(pendingKey) ||
			config.shouldCancel?.(ctx, pendingKey) ||
			resolvedSubmitter?.getAttribute?.('aria-disabled') === 'true'
		) {
			cancel?.();
			return;
		}
		const view = config.getView?.();
		if (view && !formData.has('view')) {
			formData.set('view', view);
		}
		applySubmitterFormData(formData, resolvedSubmitter);
		const state = config.onBeforeOptimistic
			? config.onBeforeOptimistic(ctx, pendingKey)
			: (undefined as TState);
		config.setPending(pendingKey, true);
		let change: OptimisticChange | void;
		try {
			change = config.startOptimistic?.(ctx, state, pendingKey);
		} catch {
			change = undefined;
		}
		config.onAfterOptimistic?.(state);
		let pendingFlush: Promise<void> | void;
		try {
			pendingFlush = config.flushTelemetry?.();
			if (pendingFlush && typeof (pendingFlush as Promise<void>).catch === 'function') {
				void pendingFlush.catch(() => {});
			}
		} catch {
			pendingFlush = undefined;
		}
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
			const successData =
				result.type === 'success'
					? (result.data as Record<string, unknown> | undefined)
					: undefined;
			const resultCtx: OptimisticResultContext<TState> = {
				result,
				successData,
				update,
				ctx,
				state,
				pendingKey
			};
			try {
				if (!succeeded) {
					rollback();
					await config.onNonSuccess(resultCtx);
					return;
				}
				await config.prepareSuccess?.(resultCtx, change);
				await config.onSuccess(resultCtx);
				change?.commit?.(result);
			} catch (error) {
				failed = true;
				rollback();
				config.reportError(
					error instanceof Error
						? error.message
						: 'The request could not be completed. Your change was reverted.'
				);
			} finally {
				config.setPending(pendingKey, false);
				await config.onFinally?.({ failed, result, ctx, state });
			}
		};
	};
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
			const parsedReadAt = badDateInput || invalidType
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

export function createLibrarrWaitlistSubmit<TData = Record<string, unknown>>(options: {
	bookId: number;
	isPending?: (key: string) => boolean;
	setError: (message: string) => void;
	setMessage?: (message: string) => void;
	announceToast?: (
		message: string,
		meta: { appliedByFormUpdate: boolean }
	) => void;
	onClose?: () => void;
	setPending: (key: string, pending: boolean) => void;
	startOptimistic?: (formData: FormData) => OptimisticChange | void;
	flushTelemetry?: () => Promise<void> | void;
	onBeforeReload?: () => void;
	reloadWorkspace?: () => Promise<void>;
	onSuccess?: (data?: TData, formData?: FormData) => void;
}): SubmitFunction {
	return createOptimisticSubmit<SubmitterFocusSnapshot>({
		key: `import-${options.bookId}`,
		isPending: options.isPending,
		setPending: options.setPending,
		onBeforeOptimistic: ({ formElement, submitter }) => {
			const focus = captureSubmitterFocus(formElement, submitter);
			options.setError('');
			options.setMessage?.('');
			return focus;
		},
		startOptimistic: ({ formData }) => options.startOptimistic?.(formData),
		flushTelemetry: options.flushTelemetry,
		reportError: options.setError,
		onNonSuccess: ({ result }) => {
			options.setError(actionResultMessage(result, 'Librarr could not waitlist that book.'));
		},
		onSuccess: async ({ successData, update, ctx, pendingKey }) => {
			const reloadWorkspace = shouldReloadPendingAction({
				key: pendingKey,
				action: ctx.action,
				formData: ctx.formData,
				resultData: successData
			});
			const hasFormMessage =
				typeof successData?.message === 'string' && Boolean(successData.message.trim());
			const resolvedMessage = hasFormMessage
				? (successData!.message as string).trim()
				: 'Book added to the Librarr wishlist.';
			if (options.onClose) {
				options.onSuccess?.(successData as TData | undefined, ctx.formData);
				options.onClose();
				await tick();
			}
			await runWorkspaceUpdate({
				update,
				reload: reloadWorkspace,
				onBeforeReload: options.onBeforeReload,
				reloadWorkspace: options.reloadWorkspace
			});
			if (!options.onClose) {
				options.setMessage?.(resolvedMessage);
				options.onSuccess?.(successData as TData | undefined, ctx.formData);
			}
			options.announceToast?.(resolvedMessage, { appliedByFormUpdate: hasFormMessage });
		},
		onFinally: ({ failed, ctx, state }) => {
			if (!failed && options.onClose) return;
			return restoreSubmitterFocusAfterUpdate(state, [
				() =>
					ctx.formElement?.querySelector<HTMLElement>(
						'button[type="submit"]:not(:disabled)'
					) ?? null
			]);
		}
	});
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
	const isTerminalResult = (result: SubmitResult): boolean => {
		const succeeded = result.type === 'success' || result.type === 'redirect';
		const status =
			'status' in result && typeof result.status === 'number' ? result.status : undefined;
		return !succeeded && isTerminalUndoErrorStatus(status);
	};

	return createOptimisticSubmit<{ ids: number[]; callerState: TState }>({
		key: options.key,
		isPending: options.isPending,
		getView: options.getView,
		setPending: options.setPending,
		onBeforeOptimistic: ({ formData, submitter }) => {
			const ids = parseUndoFormIds(formData);
			const callerState = options.onBeforeOptimistic?.({
				formData,
				submitter,
				ids
			}) as TState;
			return { ids, callerState };
		},
		startOptimistic: ({ formData }) => options.startOptimistic(formData),
		onAfterOptimistic: ({ callerState }) => options.onAfterOptimistic?.(callerState),
		flushTelemetry: options.flushTelemetry,
		reportError: options.announceError,
		onNonSuccess: async ({ result, update, ctx, state }) => {
			const terminalConflict = isTerminalResult(result);
			if (terminalConflict) {
				options.clearUndoSnapshots?.(state.ids);
				options.clearUndoKey(options.key);
			}
			if (result.type === 'error') {
				options.announceError(actionResultMessage(result));
				return;
			}
			await runWorkspaceUpdate({ update, reload: false });
			if (result.type === 'failure') {
				options.onFailure?.({
					status: result.status,
					terminalConflict,
					ids: state.ids,
					data: result.data as TData | undefined,
					formData: ctx.formData
				});
			}
		},
		onSuccess: async ({ successData, update, ctx }) => {
			await runWorkspaceUpdate({ update, reload: false });
			options.clearUndoKey(options.key);
			options.onSuccess?.(successData as TData | undefined, ctx.formData);
		},
		onFinally: ({ failed, result, ctx, state }) =>
			options.onFinally?.({
				failed,
				terminalConflict: isTerminalResult(result),
				submitter: ctx.submitter,
				state: state.callerState
			})
	});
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
	const isLlmRerankTest = (pendingKey: string): boolean =>
		options.key === 'llm-rerank' && pendingKey === 'llm-rerank-test';
	const isEmbeddingsTest = (pendingKey: string): boolean =>
		options.key === 'embeddings' && pendingKey === 'embeddings-test';
	const isLibrarrTest = (pendingKey: string): boolean =>
		options.key === 'librarr' && pendingKey === 'librarr-test';
	const isStandaloneConnectionTest = (pendingKey: string): boolean =>
		isLlmRerankTest(pendingKey) || isEmbeddingsTest(pendingKey) || isLibrarrTest(pendingKey);
	const isPasteSourcePreviewKey = (key: string): boolean =>
		key === 'paste-source' || key.startsWith('append-pasted-');

	return createOptimisticSubmit<TState>({
		key: ({ action }) =>
			options.key === 'llm-rerank' && Boolean(action?.search.includes('testLlmRerank'))
				? 'llm-rerank-test'
				: options.key === 'embeddings' && Boolean(action?.search.includes('testEmbeddings'))
					? 'embeddings-test'
					: options.key === 'librarr' && Boolean(action?.search.includes('testLibrar'))
						? 'librarr-test'
					: options.key === 'csv-import' && Boolean(action?.search.includes('previewCsv'))
						? 'csv-import-preview'
					: isPasteSourcePreviewKey(options.key) &&
						  Boolean(action?.search.includes('previewPasteSource'))
						? `${options.key}-preview`
						: options.key,
		isPending: options.isPending,
		shouldCancel: ({ submitter, formElement, formData }, pendingKey) =>
			(pendingKey !== options.key && Boolean(options.isPending?.(options.key))) ||
			(options.key === 'llm-rerank' &&
				pendingKey !== 'llm-rerank-test' &&
				Boolean(options.isPending?.('llm-rerank-test'))) ||
			(options.key === 'embeddings' &&
				pendingKey !== 'embeddings-test' &&
				Boolean(options.isPending?.('embeddings-test'))) ||
			(options.key === 'librarr' &&
				pendingKey !== 'librarr-test' &&
				Boolean(options.isPending?.('librarr-test'))) ||
			(options.key === 'csv-import' &&
				pendingKey !== 'csv-import-preview' &&
				Boolean(options.isPending?.('csv-import-preview'))) ||
			(isPasteSourcePreviewKey(options.key) &&
				pendingKey !== `${options.key}-preview` &&
				Boolean(options.isPending?.(`${options.key}-preview`))) ||
			Boolean(
				options.shouldCancel?.({
					key: options.key,
					submitter,
					formElement,
					formData
				})
			),
		getView: options.getView,
		setPending: options.setPending,
		onBeforeOptimistic: ({ formData, submitter, formElement }) =>
			options.onBeforeOptimistic?.({ formData, submitter, formElement }) as TState,
		startOptimistic: ({ action, formData, submitter }, _state, pendingKey) =>
			isStandaloneConnectionTest(pendingKey)
				? undefined
				: options.startOptimistic?.(formData, { action, submitter }),
		onAfterOptimistic: options.onAfterOptimistic,
		flushTelemetry: options.flushTelemetry,
		reportError: options.announceError,
		onNonSuccess: async ({ result, update, ctx, pendingKey }) => {
			if (result.type === 'error') {
				options.announceError(actionResultMessage(result));
				return;
			}
			await runWorkspaceUpdate({ update, reload: false, reset: false });
			if (result.type === 'failure' && result.data) {
				options.onFailureData?.({
					key: pendingKey,
					data: result.data as TData,
					formData: ctx.formData
				});
			}
		},
		onSuccess: async ({ successData, update, ctx, state, pendingKey }) => {
			const reloadWorkspace = shouldReloadPendingAction({
				key: pendingKey,
				action: ctx.action,
				formData: ctx.formData,
				resultData: successData,
				shouldReloadSourceToggle: options.shouldReloadSourceToggle
			});
			const resetForm = shouldResetPendingForm(pendingKey, successData);
			await runWorkspaceUpdate({
				update,
				reload: reloadWorkspace,
				reset: resetForm,
				onBeforeReload: options.onBeforeReload,
				reloadWorkspace: options.reloadWorkspace,
				refreshWorkspace: options.refreshWorkspace
			});
			if (!resetForm && !isStandaloneConnectionTest(pendingKey)) {
				clearTransientSecretInputs(ctx.formElement);
			}
			options.onSuccess?.({
				key: pendingKey,
				data: successData as TData | undefined,
				formData: ctx.formData,
				state,
				reloadedWorkspace: reloadWorkspace,
				formElement: ctx.formElement
			});
		},
		onFinally: ({ failed, ctx, state }) =>
			options.onFinally?.({
				failed,
				submitter: ctx.submitter,
				formElement: ctx.formElement,
				state
			})
	});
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
		const activeElement = doc?.activeElement ?? null;
		const hadFocus = Boolean(
			activeElement &&
				(activeElement === resolvedSubmitter ||
					(typeof formElement?.contains === 'function' &&
						formElement.contains(activeElement as Node)))
		);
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
							() => detailsElement?.querySelector<HTMLElement>('summary') ?? null,
							...SOURCE_TRIAGE_FALLBACK_SELECTORS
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
