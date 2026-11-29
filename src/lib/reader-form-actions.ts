import type { SubmitFunction } from '$app/forms';
import { tick } from 'svelte';
import { actionResultMessage } from '#lib/action-result-message.js';

export type OptimisticChange = {
	commit?: (committedStatus?: string) => void;
	rollback?: () => void;
};

export function isTerminalUndoErrorStatus(status: number | undefined): boolean {
	return status === 404 || status === 409;
}

export type UndoFocusLifecycle = {
	afterOptimistic?: () => void;
	afterSettled?: (outcome: {
		failed: boolean;
		terminalConflict: boolean;
	}) => Promise<void> | void;
};

export function createUndoDecisionSubmit(options: {
	key: string;
	setPending: (key: string, pending: boolean) => void;
	startOptimistic: (formData: FormData) => OptimisticChange | void;
	clearUndoKey: (key: string) => void;
	clearUndoSnapshots?: (ids: number[]) => void;
	announceError: (message: string) => void;
	prepareFocusHandoff?: (context: {
		ids: number[];
		submitter: HTMLElement | null;
	}) => UndoFocusLifecycle | void;
}): SubmitFunction {
	return ({ formData, submitter }) => {
		const ids = [
			...new Set(
				formData
					.getAll('id')
					.map((value) => Number(value))
					.filter((id) => Number.isInteger(id))
			)
		];
		const focusLifecycle = options.prepareFocusHandoff?.({
			ids,
			submitter: submitter ?? null
		});
		options.setPending(options.key, true);
		let change: OptimisticChange | void;
		try {
			change = options.startOptimistic(formData);
		} catch {
			change = undefined;
		}
		focusLifecycle?.afterOptimistic?.();
		return async ({ update, result }) => {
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
				await update({ navigate: false });
				if (succeeded) {
					options.clearUndoKey(options.key);
					change?.commit?.();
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
				await focusLifecycle?.afterSettled?.({ failed, terminalConflict });
			}
		};
	};
}

export function createMarkReadSubmit(options: {
	bookId: number;
	setError: (message: string) => void;
	setPending: (key: string, pending: boolean) => void;
	startOptimistic: (formData: FormData) => OptimisticChange | void;
	onSuccess: () => void;
}): SubmitFunction {
	const key = `shortlist-read-${options.bookId}`;
	return ({ formData, submitter }) => {
		options.setError('');
		options.setPending(key, true);
		let change: OptimisticChange | void;
		try {
			change = options.startOptimistic(formData);
		} catch {
			change = undefined;
		}
		return async ({ update, result }) => {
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
					options.setError(actionResultMessage(result));
					return;
				}
				await update({ reset: false, navigate: false });
				options.onSuccess();
				change?.commit?.();
			} catch (error) {
				failed = true;
				rollback();
				options.setError(
					error instanceof Error
						? error.message
						: 'The request could not be completed. Your change was reverted.'
				);
			} finally {
				options.setPending(key, false);
				if (failed && typeof HTMLElement !== 'undefined' && submitter instanceof HTMLElement) {
					await tick();
					const dialogNode = submitter.closest('dialog, [role="dialog"]');
					if (
						submitter.isConnected &&
						dialogNode &&
						typeof document !== 'undefined' &&
						!dialogNode.contains(document.activeElement)
					) {
						submitter.focus({ preventScroll: true });
					}
				}
			}
		};
	};
}

export function createLogoutSubmit(options: {
	setPending: (pending: boolean) => void;
	closeMenu: () => void;
	announceError: (message: string) => void;
	notifyLogout?: () => void;
}): SubmitFunction {
	return () => {
		options.setPending(true);
		return async ({ update, result }) => {
			const succeeded = result.type === 'success' || result.type === 'redirect';
			try {
				options.closeMenu();
				if (!succeeded) {
					options.announceError(actionResultMessage(result, 'Sign-out could not be completed.'));
					return;
				}
				if (options.notifyLogout) {
					options.notifyLogout();
				} else if (typeof window !== 'undefined') {
					window.dispatchEvent(new CustomEvent('bookward:logout'));
				}
				await update();
			} catch (error) {
				options.closeMenu();
				options.announceError(
					error instanceof Error ? error.message : 'Sign-out could not be completed.'
				);
			} finally {
				options.setPending(false);
			}
		};
	};
}
