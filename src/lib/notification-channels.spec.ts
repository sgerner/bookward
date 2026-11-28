import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	TRANSIENT_ERROR_DISMISS_MS,
	TRANSIENT_NOTICE_DISMISS_MS,
	createNotificationChannels,
	type NotificationSnapshot
} from './notification-channels';
import { createUrlNavigationController, readUrlViewState, type UrlViewState } from './page-state';
import { canDismissNotificationsOnEscape } from './sticky-shell';

describe('split notification channels', () => {
	beforeEach(() => vi.useFakeTimers());
	afterEach(() => vi.useRealTimers());

	it('shows the Undo banner immediately after an action error and keeps it past 6.5 seconds', () => {
		const channels = createNotificationChannels();

		channels.announceError('The request could not be completed. Your change was reverted.');
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'The request could not be completed. Your change was reverted.',
			error: true
		});
		expect(channels.getState().undoBanner).toBeNull();

		vi.advanceTimersByTime(2000);

		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 9,
			undo_id: 55,
			undo_label: 'shortlisting this book'
		});

		expect(channels.getState().undoBanner).toEqual({
			key: 'undo-55',
			decisions: [{ id: 9, decision_id: 55 }],
			id: 9,
			undo_id: 55,
			message: 'Saved to your shortlist.',
			undo_label: 'shortlisting this book'
		});

		// Advance well past the 6.5s transient error timer.
		vi.advanceTimersByTime(TRANSIENT_ERROR_DISMISS_MS + 1000);

		expect(channels.getState().transientNotice).toBeNull();
		expect(channels.getState().undoBanner).toEqual({
			key: 'undo-55',
			decisions: [{ id: 9, decision_id: 55 }],
			id: 9,
			undo_id: 55,
			message: 'Saved to your shortlist.',
			undo_label: 'shortlisting this book'
		});

		channels.destroy();
	});

	it('pauses transient notice dismissal while hovered or focused and resumes afterward', () => {
		const channels = createNotificationChannels();

		channels.announceSuccess('Source preference updated.');
		vi.advanceTimersByTime(3000);
		channels.setPointerInside(true);

		vi.advanceTimersByTime(TRANSIENT_NOTICE_DISMISS_MS * 2);
		expect(channels.getState().transientNotice?.message).toBe('Source preference updated.');

		channels.setPointerInside(false);
		vi.advanceTimersByTime(TRANSIENT_NOTICE_DISMISS_MS - 1);
		expect(channels.getState().transientNotice?.message).toBe('Source preference updated.');

		vi.advanceTimersByTime(1);
		expect(channels.getState().transientNotice).toBeNull();

		channels.destroy();
	});

	it('clears the Undo banner when the decision is undone or the book is marked read', () => {
		const channels = createNotificationChannels();

		channels.applyForm({
			message: 'Passed on this recommendation.',
			id: 12,
			undo_id: 88,
			undo_label: 'passing on this book'
		});
		expect(channels.getState().undoBanner?.undo_id).toBe(88);

		channels.clearUndoDecision(88);
		expect(channels.getState().undoBanner).toBeNull();

		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 14,
			undo_id: 91,
			undo_label: 'shortlisting this book'
		});
		channels.clearUndoForBook(14);
		expect(channels.getState().undoBanner).toBeNull();

		channels.destroy();
	});

	it('keeps hover and focus pause active when a new transient notice replaces an existing one', () => {
		const channels = createNotificationChannels();

		channels.announceSuccess('First notice.');
		channels.setPointerInside(true);
		vi.advanceTimersByTime(2000);

		channels.announceError('Second notice while pointer is still inside.');
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'Second notice while pointer is still inside.',
			error: true
		});

		// Must remain visible indefinitely while pointer stays inside.
		vi.advanceTimersByTime(TRANSIENT_ERROR_DISMISS_MS * 3);
		expect(channels.getState().transientNotice?.message).toBe(
			'Second notice while pointer is still inside.'
		);

		// Once pointer leaves, the full error dismiss window runs before auto-dismiss.
		channels.setPointerInside(false);
		vi.advanceTimersByTime(TRANSIENT_ERROR_DISMISS_MS - 1);
		expect(channels.getState().transientNotice?.message).toBe(
			'Second notice while pointer is still inside.'
		);
		vi.advanceTimersByTime(1);
		expect(channels.getState().transientNotice).toBeNull();

		channels.destroy();
	});

	it('routes error form payloads carrying undo_id or undo_decisions to transientNotice instead of undoBanner', () => {
		const channels = createNotificationChannels();

		channels.applyForm({
			error: true,
			message: 'Could not save decision.',
			id: 19,
			undo_id: 104,
			undo_label: 'shortlisting this book'
		});

		expect(channels.getState().undoBanner).toBeNull();
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'Could not save decision.',
			error: true
		});

		channels.applyForm({
			error: true,
			message: 'Could not shortlist selected books.',
			undo_decisions: [{ id: 7, decision_id: 21 }],
			undo_label: 'shortlisting 1 book'
		});

		expect(channels.getState().undoBanner).toBeNull();
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'Could not shortlist selected books.',
			error: true
		});

		channels.destroy();
	});

	it('tracks batch undo_decisions from bulk shortlist, narrows when one book is marked read, and clears by key', () => {
		const channels = createNotificationChannels();

		channels.applyForm({
			message: '2 books added to your shortlist.',
			undo_decisions: [
				{ id: 7, decision_id: 21 },
				{ id: 8, decision_id: 22 }
			],
			undo_label: 'shortlisting 2 books'
		});

		expect(channels.getState().undoBanner).toEqual({
			key: 'undo-21-22',
			decisions: [
				{ id: 7, decision_id: 21 },
				{ id: 8, decision_id: 22 }
			],
			id: undefined,
			undo_id: undefined,
			message: '2 books added to your shortlist.',
			undo_label: 'shortlisting 2 books'
		});

		channels.clearUndoForBook(7);
		expect(channels.getState().undoBanner).toEqual({
			key: 'undo-22',
			decisions: [{ id: 8, decision_id: 22 }],
			id: 8,
			undo_id: 22,
			message: '2 books added to your shortlist.',
			undo_label: 'shortlisting 2 books'
		});

		channels.clearUndoKey('undo-22');
		expect(channels.getState().undoBanner).toBeNull();

		channels.destroy();
	});

	it('dismisses active undoBanner and transientNotice together via dismissAll in a single emission', () => {
		const snapshots: NotificationSnapshot[] = [];
		const channels = createNotificationChannels((snap) => snapshots.push(snap));

		expect(channels.dismissAll()).toBe(false);
		expect(snapshots).toHaveLength(0);

		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 5,
			undo_id: 41,
			undo_label: 'shortlisting this book'
		});
		channels.announceError('Could not reach Librarr.');
		channels.setPointerInside(true);
		channels.setFocusInside(true);
		const countBeforeDismiss = snapshots.length;

		expect(channels.dismissAll()).toBe(true);
		expect(snapshots).toHaveLength(countBeforeDismiss + 1);
		expect(channels.getState()).toEqual({
			transientNotice: null,
			undoBanner: null
		});

		// Subsequent transient notice still schedules normal auto-dismiss because pause flags were reset.
		channels.announceSuccess('Reconnected to Librarr.');
		vi.advanceTimersByTime(TRANSIENT_NOTICE_DISMISS_MS);
		expect(channels.getState().transientNotice).toBeNull();

		channels.destroy();
	});

	it('yields Escape dismissal to open modals, popovers, native select controls, and openReadMenuId', () => {
		const baseEvent = {
			key: 'Escape',
			defaultPrevented: false,
			isComposing: false,
			target: { tagName: 'BUTTON', closest: () => null } as unknown as EventTarget
		};
		const emptyRoot = {
			querySelector: () => null
		} as unknown as ParentNode;

		expect(
			canDismissNotificationsOnEscape(baseEvent, {
				openReadMenuId: null,
				root: emptyRoot,
				activeElement: { tagName: 'BUTTON', closest: () => null } as unknown as Element
			})
		).toBe(true);

		// Non-Escape, prevented, or IME-composing events never dismiss.
		expect(
			canDismissNotificationsOnEscape({ ...baseEvent, key: 'Enter' }, { root: emptyRoot })
		).toBe(false);
		expect(
			canDismissNotificationsOnEscape(
				{ ...baseEvent, defaultPrevented: true },
				{ root: emptyRoot }
			)
		).toBe(false);
		expect(
			canDismissNotificationsOnEscape({ ...baseEvent, isComposing: true }, { root: emptyRoot })
		).toBe(false);

		// Yields to openReadMenuId.
		expect(
			canDismissNotificationsOnEscape(baseEvent, {
				openReadMenuId: 101,
				root: emptyRoot
			})
		).toBe(false);

		// Yields to native <select> target or activeElement.
		expect(
			canDismissNotificationsOnEscape(
				{
					...baseEvent,
					target: { tagName: 'SELECT', closest: () => null } as unknown as EventTarget
				},
				{ root: emptyRoot, activeElement: null }
			)
		).toBe(false);
		expect(
			canDismissNotificationsOnEscape(baseEvent, {
				root: emptyRoot,
				activeElement: { tagName: 'SELECT', closest: () => null } as unknown as Element
			})
		).toBe(false);

		// Yields to open ModalDialog (dialog[open]) and open PopoverDialog.
		const modalRoot = {
			querySelector: (sel: string) => (sel === 'dialog[open]' ? ({} as Element) : null)
		} as unknown as ParentNode;
		expect(canDismissNotificationsOnEscape(baseEvent, { root: modalRoot, activeElement: null })).toBe(
			false
		);

		const popoverRoot = {
			querySelector: (sel: string) =>
				sel === '[data-popover-root][data-popover-open="true"]' ? ({} as Element) : null
		} as unknown as ParentNode;
		expect(
			canDismissNotificationsOnEscape(baseEvent, { root: popoverRoot, activeElement: null })
		).toBe(false);
	});

	it('clears stale undoBanner on client-side view switches while preserving duplicate-tab and sub-filter state', () => {
		const channels = createNotificationChannels();
		const historyStack = [new URL('http://bookward.test/')];
		let historyIndex = 0;
		let state: UrlViewState = readUrlViewState(historyStack[0]);

		const nav = createUrlNavigationController({
			getState: () => ({ ...state }),
			setState: (patch) => {
				state = { ...state, ...patch };
			},
			getDigestReviewRequested: () => false,
			getCurrentLocationUrl: () => new URL(historyStack[historyIndex].href),
			pushUrl: (nextUrl) => {
				historyStack.splice(historyIndex + 1);
				historyStack.push(new URL(nextUrl.href));
				historyIndex = historyStack.length - 1;
				nav.syncFromUrl(new URL(historyStack[historyIndex].href));
			},
			onViewChange: () => {
				channels.dismissUndo();
			}
		});

		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 101,
			undo_id: 301,
			undo_label: 'shortlisting this book'
		});
		channels.announceSuccess('Source refreshed.');

		// Clicking already-active Discover tab preserves undoBanner.
		nav.go('discover');
		expect(channels.getState().undoBanner?.undo_id).toBe(301);

		// Switching to Shortlist clears stale undoBanner while keeping active transientNotice timer.
		nav.go('saved');
		expect(channels.getState().undoBanner).toBeNull();
		expect(channels.getState().transientNotice?.message).toBe('Source refreshed.');

		// Switching within History sub-filters keeps undoBanner created on History; switching to Settings clears it.
		nav.go('decisions');
		channels.applyForm({
			message: 'Returned to Discover.',
			id: 103,
			undo_id: 302,
			undo_label: 'restoring this book'
		});
		nav.selectDecisionFilter('maybe_later');
		expect(channels.getState().undoBanner?.undo_id).toBe(302);

		nav.goHome();
		expect(channels.getState().undoBanner).toBeNull();

		channels.destroy();
	});
});
