import type { SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';
import {
	reconcilePendingFocusAfterUpdate,
	SOURCE_TRIAGE_FALLBACK_SELECTORS
} from '#lib/pending-focus.js';
import { applySubmitterFormData } from '#lib/reader-form-actions.js';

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
			formElement?.ownerDocument ?? (typeof document !== 'undefined' ? document : undefined);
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
