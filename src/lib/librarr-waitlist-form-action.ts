import type { SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';
import {
	createOptimisticSubmit,
	runWorkspaceUpdate,
	shouldReloadPendingAction,
	type OptimisticChange
} from '#lib/reader-form-actions.js';
import {
	captureSubmitterFocus,
	restoreSubmitterFocusAfterUpdate,
	type SubmitterFocusSnapshot
} from '#lib/submitter-focus.js';

export function createLibrarrWaitlistSubmit<TData = Record<string, unknown>>(options: {
	bookId: number;
	isPending?: (key: string) => boolean;
	setError: (message: string) => void;
	setMessage?: (message: string) => void;
	announceToast?: (message: string, meta: { appliedByFormUpdate: boolean }) => void;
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
