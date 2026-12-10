import { tick } from 'svelte';
import {
	reconcilePendingFocusAfterUpdate,
	type PendingFocusDocumentLike
} from '#lib/pending-focus.js';

export type PendingFocusFallback = Parameters<typeof reconcilePendingFocusAfterUpdate>[0]['fallback'];

export type SubmitterFocusSnapshot = {
	doc: PendingFocusDocumentLike | undefined;
	submitter: HTMLElement | null;
	hadFocus: boolean;
};

export function captureSubmitterFocus(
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

export async function restoreSubmitterFocusAfterUpdate(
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
