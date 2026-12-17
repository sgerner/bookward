import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	MAX_UNDO_BANNERS,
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
			message: '1 book added to your shortlist.',
			undo_label: 'shortlisting this book'
		});

		channels.clearUndoKey('undo-22');
		expect(channels.getState().undoBanner).toBeNull();

		channels.destroy();
	});

	it('distinguishes In progress pending notices from All set notices and Action needs attention alerts', () => {
		const channels = createNotificationChannels();

		channels.applyForm({
			message: 'Refresh is still running (550e8400).',
			pending: true
		});
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'Refresh is still running (550e8400).',
			error: false,
			pending: true,
			tone: 'pending',
			heading: 'In progress'
		});

		channels.announceSuccess('Sources scanned and recommendations refreshed.');
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'Sources scanned and recommendations refreshed.',
			error: false,
			pending: false,
			tone: 'success',
			heading: 'All set'
		});

		channels.announcePending('Embedding rebuild is still running (660e8400).');
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'Embedding rebuild is still running (660e8400).',
			error: false,
			pending: true,
			tone: 'pending',
			heading: 'In progress'
		});

		channels.announceError('Recommendation refresh failed.');
		expect(channels.getState().transientNotice).toMatchObject({
			message: 'Recommendation refresh failed.',
			error: true,
			pending: false,
			tone: 'error',
			heading: 'Action needs attention'
		});

		channels.destroy();
	});

	it('retains a bounded stack of up to 3 per-book Undo banners and clears individual entries independently', () => {
		expect(MAX_UNDO_BANNERS).toBe(3);
		const channels = createNotificationChannels();

		channels.applyForm({
			message: 'Passed on this recommendation.',
			id: 101,
			undo_id: 1,
			undo_label: 'passing on this book'
		});
		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 102,
			undo_id: 2,
			undo_label: 'shortlisting this book'
		});
		channels.applyForm({
			message: 'Saved for maybe later.',
			id: 103,
			undo_id: 3,
			undo_label: 'setting this book aside'
		});

		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual([
			'undo-3',
			'undo-2',
			'undo-1'
		]);
		expect(channels.getState().announcedUndo?.key).toBe('undo-3');

		// Undoing the middle item ('undo-2') removes only book 102 while keeping 103 and 101.
		channels.clearUndoKey('undo-2');
		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual(['undo-3', 'undo-1']);
		expect(channels.getState().announcedUndo?.key).toBe('undo-3');

		// Dismissing the newest item ('undo-3') clears announcedUndo instead of re-announcing 'undo-1'.
		channels.dismissUndo('undo-3');
		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual(['undo-1']);
		expect(channels.getState().announcedUndo).toBeNull();

		// Adding 3 more distinct books caps visible stack at 3 newest items.
		channels.applyForm({ message: 'Saved to your shortlist.', id: 104, undo_id: 4 });
		channels.applyForm({ message: 'Passed on this recommendation.', id: 105, undo_id: 5 });
		channels.applyForm({ message: 'Saved for maybe later.', id: 106, undo_id: 6 });
		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual([
			'undo-6',
			'undo-5',
			'undo-4'
		]);

		// Marking book 105 read clears only its banner.
		channels.clearUndoForBook(105);
		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual(['undo-6', 'undo-4']);

		channels.destroy();
	});

	it('creates zero timers when autoDismiss is disabled for SSR rendering', () => {
		const channels = createNotificationChannels(undefined, { autoDismiss: false });

		channels.applyForm({
			message: 'Refresh is still running (550e8400).',
			pending: true
		});
		expect(vi.getTimerCount()).toBe(0);
		expect(channels.getState().transientNotice?.heading).toBe('In progress');

		channels.destroy();
	});

	it('replaces or narrows stale Undo entries for the same book when a newer decision arrives', () => {
		const channels = createNotificationChannels();

		channels.applyForm({
			message: '2 books added to your shortlist.',
			undo_decisions: [
				{ id: 7, decision_id: 21 },
				{ id: 8, decision_id: 22 }
			],
			undo_label: 'shortlisting 2 books'
		});
		channels.applyForm({
			message: 'Passed on this recommendation.',
			id: 9,
			undo_id: 23,
			undo_label: 'passing on this book'
		});
		// Now book 7 is removed from shortlist (restored to Discover): stale decision 21 for book 7
		// is narrowed out of the batch banner while book 8 (decision 22) and book 9 (decision 23) stay!
		channels.applyForm({
			message: 'Returned to Discover.',
			id: 7,
			undo_id: 24,
			undo_label: 'restoring this book'
		});

		expect(channels.getState().undoBanners.map((b) => ({ key: b.key, ids: b.decisions }))).toEqual([
			{ key: 'undo-24', ids: [{ id: 7, decision_id: 24 }] },
			{ key: 'undo-23', ids: [{ id: 9, decision_id: 23 }] },
			{ key: 'undo-22', ids: [{ id: 8, decision_id: 22 }] }
		]);

		// Acting again on single-book banner 9 replaces 'undo-23' with 'undo-25' at the top.
		channels.applyForm({
			message: 'Returned to Discover.',
			id: 9,
			undo_id: 25,
			undo_label: 'restoring this book'
		});
		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual([
			'undo-25',
			'undo-24',
			'undo-22'
		]);

		channels.destroy();
	});

	it('clears pending In progress notices via clearPending even when hover-paused without dismissing success or error notices', () => {
		const channels = createNotificationChannels();

		channels.announcePending('Refresh is still running (550e8400).');
		channels.setPointerInside(true);
		channels.setFocusInside(true);
		expect(channels.getState().transientNotice?.pending).toBe(true);

		channels.clearPending();
		expect(channels.getState().transientNotice).toBeNull();

		channels.announceSuccess('Sources scanned and recommendations refreshed.');
		channels.clearPending();
		expect(channels.getState().transientNotice?.heading).toBe('All set');

		channels.announceError('Recommendation refresh failed.');
		channels.clearPending();
		expect(channels.getState().transientNotice?.heading).toBe('Action needs attention');

		channels.destroy();
	});

	it('tracks consecutive actions on one book while preserving unrelated Undo banners', () => {
		const channels = createNotificationChannels(undefined, { profileId: 'owner' });

		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 50,
			undo_id: 301,
			undo_label: 'shortlisting Book 50'
		});
		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 51,
			undo_id: 302,
			undo_label: 'shortlisting Book 51'
		});
		// Consecutive transitions on Book 51: saved -> maybe_later -> rejected -> recommended
		channels.applyForm({
			message: 'Saved for maybe later.',
			id: 51,
			undo_id: 303,
			undo_label: 'setting Book 51 aside'
		});
		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual(['undo-303', 'undo-301']);
		expect(channels.getState().announcedUndo?.key).toBe('undo-303');

		channels.applyForm({
			message: 'Passed on this recommendation.',
			id: 51,
			undo_id: 304,
			undo_label: 'passing on Book 51'
		});
		expect(channels.getState().undoBanners.map((b) => b.key)).toEqual(['undo-304', 'undo-301']);
		expect(channels.getState().announcedUndo?.key).toBe('undo-304');

		channels.applyForm({
			message: 'Returned to Discover.',
			id: 51,
			undo_id: 305,
			undo_label: 'restoring Book 51'
		});
		expect(channels.getState().undoBanners).toEqual([
			expect.objectContaining({
				key: 'undo-305',
				profileId: 'owner',
				decisions: [{ id: 51, decision_id: 305 }]
			}),
			expect.objectContaining({
				key: 'undo-301',
				profileId: 'owner',
				decisions: [{ id: 50, decision_id: 301 }]
			})
		]);

		channels.destroy();
	});

	it('isolates Undo banners and transient notices per profile when switching profiles', () => {
		const channels = createNotificationChannels(undefined, { profileId: 'owner' });

		const ownerUndoPayload = {
			message: 'Saved to your shortlist.',
			id: 77,
			undo_id: 401,
			undo_label: 'shortlisting this book',
			profileId: 'owner'
		};
		channels.applyForm(ownerUndoPayload);
		channels.applyForm({ message: 'Settings saved.', profileId: 'owner' });

		expect(channels.getState().undoBanners).toHaveLength(1);
		expect(channels.getState().undoBanners[0]?.profileId).toBe('owner');
		expect(channels.getState().announcedUndo?.key).toBe('undo-401');
		expect(channels.getState().transientNotice?.message).toBe('Settings saved.');

		// Switching active profile immediately clears Undo banners, announcements, and notices.
		channels.setProfile('alice');
		expect(channels.getState().undoBanners).toEqual([]);
		expect(channels.getState().undoBanner).toBeNull();
		expect(channels.getState().announcedUndo).toBeNull();
		expect(channels.getState().transientNotice).toBeNull();

		// Stale payloads tagged for 'owner' (or same-reference form re-runs) are ignored under 'alice'.
		channels.applyForm(ownerUndoPayload);
		channels.applyForm({
			message: 'Passed on this recommendation.',
			id: 78,
			undo_id: 402,
			profileId: 'owner'
		});
		expect(channels.getState().undoBanners).toEqual([]);

		// Payloads for 'alice' apply cleanly and record 'alice' as their profileId.
		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 77,
			undo_id: 1,
			profileId: 'alice'
		});
		expect(channels.getState().undoBanners).toEqual([
			expect.objectContaining({
				key: 'undo-1',
				profileId: 'alice',
				decisions: [{ id: 77, decision_id: 1 }]
			})
		]);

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
			undoBanner: null,
			undoBanners: [],
			announcedUndo: null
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

	it('rewrites bulk shortlist message and undo_label as items are narrowed by book or decision ID', () => {
		const channels = createNotificationChannels();

		channels.applyForm({
			message: '3 books added to your shortlist.',
			undo_decisions: [
				{ id: 10, decision_id: 101 },
				{ id: 11, decision_id: 102 },
				{ id: 12, decision_id: 103 }
			],
			undo_label: 'shortlisting 3 books'
		});

		// Narrowing from 3 -> 2 via clearUndoDecision updates both message and undo_label.
		channels.clearUndoDecision(101);
		expect(channels.getState().undoBanner).toEqual({
			key: 'undo-102-103',
			decisions: [
				{ id: 11, decision_id: 102 },
				{ id: 12, decision_id: 103 }
			],
			id: undefined,
			undo_id: undefined,
			message: '2 books added to your shortlist.',
			undo_label: 'shortlisting 2 books'
		});

		// Narrowing from 2 -> 1 via a newer action on book 11 updates copy to singular form.
		channels.applyForm({
			message: 'Returned to Discover.',
			id: 11,
			undo_id: 104,
			undo_label: 'restoring this book'
		});
		const narrowedBulk = channels.getState().undoBanners.find((b) => b.key === 'undo-103');
		expect(narrowedBulk).toEqual({
			key: 'undo-103',
			decisions: [{ id: 12, decision_id: 103 }],
			id: 12,
			undo_id: 103,
			message: '1 book added to your shortlist.',
			undo_label: 'shortlisting this book'
		});

		// Non-bulk custom copy is left untouched when narrowed.
		channels.dismissUndo();
		channels.applyForm({
			message: 'Custom batch action applied.',
			undo_decisions: [
				{ id: 20, decision_id: 201 },
				{ id: 21, decision_id: 202 }
			],
			undo_label: 'custom batch label'
		});
		channels.clearUndoDecision(201);
		expect(channels.getState().undoBanner).toEqual({
			key: 'undo-202',
			decisions: [{ id: 21, decision_id: 202 }],
			id: 21,
			undo_id: 202,
			message: 'Custom batch action applied.',
			undo_label: 'custom batch label'
		});

		channels.destroy();
	});

	it('narrows bulkEditUndo banners when overlapping decisions are superseded without dropping tag snapshots', () => {
		const channels = createNotificationChannels();

		channels.applyForm({
			message: 'Saved to your shortlist.',
			id: 41,
			undo_id: 401,
			undo_label: 'shortlisting this book'
		});
		channels.applyForm({
			message: 'Updated 2 books.',
			undo_bulk_edit: {
				key: 'shortlist-bulk-undo-1',
				tagSnapshots: [{ id: 41, tags: ['old'] }],
				decisions: [
					{ id: 41, decision_id: 402 },
					{ id: 42, decision_id: 403 }
				]
			},
			undo_label: 'updating 2 books'
		});

		// Previous decision banner for book 41 was pruned by the newer bulkEditUndo decision.
		expect(channels.getState().undoBanners).toHaveLength(1);
		expect(channels.getState().undoBanner?.key).toBe('shortlist-bulk-undo-1');

		// Clearing decision 402 narrows both banner.decisions and bulkEditUndo.decisions while keeping tagSnapshots.
		channels.clearUndoDecision(402);
		expect(channels.getState().undoBanner?.decisions).toEqual([{ id: 42, decision_id: 403 }]);
		expect(channels.getState().undoBanner?.bulkEditUndo?.decisions).toEqual([
			{ id: 42, decision_id: 403 }
		]);
		expect(channels.getState().undoBanner?.bulkEditUndo?.tagSnapshots).toEqual([
			{ id: 41, tags: ['old'] }
		]);

		// Clearing remaining decision 403 keeps the banner alive because tagSnapshots still exist.
		channels.clearUndoDecision(403);
		expect(channels.getState().undoBanner?.decisions).toEqual([]);
		expect(channels.getState().undoBanner?.bulkEditUndo?.decisions).toBeUndefined();
		expect(channels.getState().undoBanner?.bulkEditUndo?.tagSnapshots).toEqual([
			{ id: 41, tags: ['old'] }
		]);

		channels.destroy();
	});
});
