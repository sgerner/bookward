import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	buildReadHistoryDateFocusFallbacks,
	buildReadHistoryExclusionFocusFallbacks,
	buildReadHistoryReviewFocusFallbacks,
	captureReadHistoryDateFocus,
	captureReadHistoryExclusionFocus,
	captureReadHistoryReviewFocus,
	captureRetryFocusContext,
	isDocumentFocusLost,
	parkRetryFocusTarget,
	reconcilePendingFocusAfterUpdate,
	reconcileReadHistoryDateFocus,
	reconcileReadHistoryExclusionFocus,
	reconcileReadHistoryReviewFocus,
	reconcileRetryFocusAfterUpdate,
	resolvePendingActionFallback,
	type PendingFocusDocumentLike
} from './pending-focus';
import { CdpBrowserSession, compileSvelteClientBundle } from './components/svelte-dom-test-harness';

class MockHTMLElement {
	tagName = 'BUTTON';
	disabled = false;
	isConnected = true;
	open?: boolean;
	tabIndex = 0;
	parentElement: MockHTMLElement | null = null;
	attrs = new Map<string, string>();

	constructor(
		options: {
			tagName?: string;
			disabled?: boolean;
			isConnected?: boolean;
			open?: boolean;
			tabIndex?: number;
			parentElement?: MockHTMLElement | null;
			attrs?: Record<string, string>;
		} = {}
	) {
		this.tagName = options.tagName ?? 'BUTTON';
		this.disabled = options.disabled ?? false;
		this.isConnected = options.isConnected ?? true;
		this.open = options.open;
		this.tabIndex = options.tabIndex ?? 0;
		this.parentElement = options.parentElement ?? null;
		for (const [key, value] of Object.entries(options.attrs ?? {})) {
			this.attrs.set(key, value);
			if (key === 'tabindex') this.tabIndex = Number(value);
		}
		if (this.disabled) {
			this.attrs.set('disabled', '');
		}
	}

	hasAttribute(name: string): boolean {
		return this.attrs.has(name);
	}

	getAttribute(name: string): string | null {
		return this.attrs.get(name) ?? null;
	}

	getClientRects() {
		return [{ top: 0, left: 0, width: 80, height: 36 }];
	}

	closest(selector: string): MockHTMLElement | null {
		if (selector === 'details') {
			let cur: MockHTMLElement | null = this.parentElement;
			while (cur) {
				if (cur.tagName === 'DETAILS') return cur;
				cur = cur.parentElement;
			}
		}
		return null;
	}

	querySelector(selector: string): MockHTMLElement | null {
		return null;
	}

	focus = vi.fn((_opts?: { preventScroll?: boolean }) => {
		currentDoc.activeElement = this;
	});
}

let currentDoc: PendingFocusDocumentLike & {
	elements: Map<string, MockHTMLElement>;
};

function setupMockDoc() {
	const body = new MockHTMLElement({ tagName: 'BODY', tabIndex: -1 });
	const documentElement = new MockHTMLElement({ tagName: 'HTML', tabIndex: -1 });
	const elements = new Map<string, MockHTMLElement>();
	currentDoc = {
		activeElement: body,
		body,
		documentElement,
		elements,
		querySelector: (<E extends Element = Element>(selector: string) =>
			(elements.get(selector) as unknown as E | undefined) ?? null)
	};
	return currentDoc;
}

describe('pending-focus unit utilities (reusing modal-focus primitives)', () => {
	beforeEach(() => {
		vi.stubGlobal('HTMLElement', MockHTMLElement);
		vi.stubGlobal('getComputedStyle', () => ({ visibility: 'visible' }));
	});

	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it('restores submitter focus when focus dropped to document.body during SvelteKit update', () => {
		const doc = setupMockDoc();
		const submitter = new MockHTMLElement();
		doc.activeElement = doc.body;

		expect(isDocumentFocusLost(doc)).toBe(true);

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: submitter as unknown as Element,
			hadFocus: true
		});

		expect(submitter.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(submitter);
		expect(isDocumentFocusLost(doc)).toBe(false);
	});

	it('does not move focus if the user already focused another usable connected control in flight', () => {
		const doc = setupMockDoc();
		const submitter = new MockHTMLElement();
		const searchInput = new MockHTMLElement({ tagName: 'INPUT' });
		doc.activeElement = searchInput;

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: submitter as unknown as Element,
			hadFocus: true
		});

		expect(submitter.focus).not.toHaveBeenCalled();
		expect(doc.activeElement).toBe(searchInput);
	});

	it('focuses the parent <summary> when closed <details> hides submitter, and resolves DOM-driven fallbacks without view closures', () => {
		const doc = setupMockDoc();
		const details = new MockHTMLElement({
			tagName: 'DETAILS',
			open: false,
			tabIndex: -1
		});
		const summary = new MockHTMLElement({
			tagName: 'SUMMARY',
			parentElement: details
		});
		details.querySelector = (sel: string) => (sel === 'summary' ? summary : null);

		const form = new MockHTMLElement({
			tagName: 'FORM',
			parentElement: details,
			tabIndex: -1
		});
		const saveSourceBtn = new MockHTMLElement({
			tagName: 'BUTTON',
			parentElement: form
		});
		form.querySelector = (sel: string) => (sel.includes('button[type="submit"]') ? saveSourceBtn : null);

		// Closed <details> -> Save button inside closed details is skipped -> focuses <summary>
		doc.activeElement = saveSourceBtn;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: saveSourceBtn as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('source-filters-12', form as unknown as ParentNode)
		});
		expect(summary.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(summary);

		// Open <details> on error -> Save button remains focusable
		details.open = true;
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: saveSourceBtn as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('source-filters-12', form as unknown as ParentNode)
		});
		expect(saveSourceBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(saveSourceBtn);

		// Source lifecycle fallback resolves selected tab from DOM without closing over sourceFilter
		const disconnectedLifecycleBtn = new MockHTMLElement({ isConnected: false });
		const activeTab = new MockHTMLElement({ attrs: { role: 'tab', 'aria-selected': 'true' } });
		doc.elements.set('[role="tab"][aria-selected="true"]', activeTab);
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: disconnectedLifecycleBtn as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('source-lifecycle-9')
		});
		expect(activeTab.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(activeTab);

		// Clearing unreadable NYT / LibraryThing keys moves focus to remaining warning button or #backup-recovery button
		const disconnectedClearBtn = new MockHTMLElement({ isConnected: false });
		const remainingClearBtn = new MockHTMLElement();
		const backupPrimaryBtn = new MockHTMLElement();
		doc.elements.set(
			'[data-unreadable-credentials-warning] button[type="submit"]:not(:disabled)',
			remainingClearBtn
		);
		doc.elements.set('#backup-recovery button[type="submit"]:not(:disabled)', backupPrimaryBtn);
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: disconnectedClearBtn as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('clear-nyt-key')
		});
		expect(remainingClearBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(remainingClearBtn);

		doc.elements.delete('[data-unreadable-credentials-warning] button[type="submit"]:not(:disabled)');
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: disconnectedClearBtn as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('clear-librarything-key')
		});
		expect(backupPrimaryBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(backupPrimaryBtn);
	});

	it('focuses an enabled sibling audit button during incremental audit and falls back to #catalog-audit-settings on full audit lock', () => {
		const doc = setupMockDoc();
		const incrementalBtn = new MockHTMLElement({ disabled: true });
		const fullSweepBtn = new MockHTMLElement({ disabled: false });
		const auditSection = new MockHTMLElement({
			tagName: 'SECTION',
			attrs: { tabindex: '-1' }
		});

		doc.elements.set('#catalog-audit-settings button:not(:disabled)', fullSweepBtn);
		doc.elements.set('#catalog-audit-settings', auditSection);
		doc.activeElement = incrementalBtn;

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: incrementalBtn as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('catalog-audit-incremental')
		});
		expect(fullSweepBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(fullSweepBtn);

		const lockedFullBtn = new MockHTMLElement({ disabled: true });
		doc.elements.delete('#catalog-audit-settings button:not(:disabled)');
		doc.activeElement = doc.body;

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: lockedFullBtn as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('catalog-audit-full')
		});
		expect(auditSection.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(auditSection);
	});

	it('reconciles Read History date input, Save date, and Clear date focus across reordering and failure rollback', () => {
		const doc = setupMockDoc();
		const dateInput = new MockHTMLElement({ tagName: 'INPUT' });
		const saveBtn = new MockHTMLElement({ tagName: 'BUTTON' });
		const clearBtn = new MockHTMLElement({ tagName: 'BUTTON' });
		doc.elements.set('#read-date-42', dateInput);
		doc.elements.set('[data-save-read-date="42"]', saveBtn);
		doc.elements.set('[data-clear-read-date="42"]', clearBtn);

		doc.activeElement = clearBtn;
		const captured = captureReadHistoryDateFocus(doc, 42);
		expect(captured).toBe('clear');

		// Optimistic clear unmounts Clear date -> focuses #read-date-42
		doc.elements.delete('[data-clear-read-date="42"]');
		doc.activeElement = doc.body;
		reconcileReadHistoryDateFocus({
			doc,
			itemId: 42,
			targetKind: captured
		});
		expect(dateInput.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(dateInput);

		// If server clear fails and rolls back, Clear date remounts and regains focus from fallback dateInput
		doc.elements.set('[data-clear-read-date="42"]', clearBtn);
		reconcileReadHistoryDateFocus({
			doc,
			itemId: 42,
			targetKind: captured
		});
		expect(clearBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(clearBtn);

		// When active filters unmount the edited card completely, falls back to adjacent #read-date, filters, then heading
		doc.elements.delete('[data-clear-read-date="42"]');
		doc.elements.delete('[data-save-read-date="42"]');
		doc.elements.delete('#read-date-42');
		const fallbacks = buildReadHistoryDateFocusFallbacks({ itemId: 42, nextFocusId: 77 });
		expect(fallbacks).toContain('#read-date-77');
		expect(fallbacks).toContain('#reading-history-source-filter');
		expect(fallbacks).toContain('#reading-history-rating-filter');
		expect(fallbacks.at(-1)).toBe('[data-view-heading]');

		const adjacentInput = new MockHTMLElement({ tagName: 'INPUT' });
		doc.elements.set('#read-date-77', adjacentInput);
		doc.activeElement = doc.body;
		reconcileReadHistoryDateFocus({
			doc,
			itemId: 42,
			targetKind: 'clear',
			fallback: fallbacks
		});
		expect(adjacentInput.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(adjacentInput);

		// When no cards remain visible under the filter, focuses #reading-history-source-filter
		doc.elements.delete('#read-date-77');
		const sourceFilterSelect = new MockHTMLElement({ tagName: 'SELECT' });
		doc.elements.set('#reading-history-source-filter', sourceFilterSelect);
		doc.activeElement = doc.body;
		reconcileReadHistoryDateFocus({
			doc,
			itemId: 42,
			targetKind: 'input',
			fallback: buildReadHistoryDateFocusFallbacks({ itemId: 42, nextFocusId: null })
		});
		expect(sourceFilterSelect.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(sourceFilterSelect);
	});

	it('reconciles Read History review focus across disabled Save/Clear buttons, manual Tab moves, closed <details>, and unmounted cards', () => {
		const doc = setupMockDoc();
		const details = new MockHTMLElement({ tagName: 'DETAILS', open: true, tabIndex: -1 });
		const summary = new MockHTMLElement({ tagName: 'SUMMARY', parentElement: details });
		details.querySelector = (sel: string) => (sel === 'summary' ? summary : null);

		const reviewInput = new MockHTMLElement({ tagName: 'TEXTAREA', parentElement: details });
		const saveBtn = new MockHTMLElement({ tagName: 'BUTTON', parentElement: details });
		const clearBtn = new MockHTMLElement({ tagName: 'BUTTON', parentElement: details });
		doc.elements.set('#read-review-42', reviewInput);
		doc.elements.set('[data-save-read-review="42"]', saveBtn);
		doc.elements.set('[data-clear-read-review="42"]', clearBtn);

		// 1. Captures Save review focus and recovers to #read-review-42 when Save disables
		doc.activeElement = saveBtn;
		expect(captureReadHistoryReviewFocus(doc, 42)).toBe('save');

		saveBtn.disabled = true;
		saveBtn.attrs.set('disabled', '');
		doc.activeElement = doc.body;
		reconcileReadHistoryReviewFocus({
			doc,
			itemId: 42,
			targetKind: 'save'
		});
		expect(reviewInput.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(reviewInput);

		// 2. Captures Clear focus and recovers to #read-review-42 when Clear disables
		doc.activeElement = clearBtn;
		expect(captureReadHistoryReviewFocus(doc, 42)).toBe('clear');

		clearBtn.disabled = true;
		clearBtn.attrs.set('disabled', '');
		doc.activeElement = doc.body;
		reviewInput.focus.mockClear();
		reconcileReadHistoryReviewFocus({
			doc,
			itemId: 42,
			targetKind: 'clear'
		});
		expect(reviewInput.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(reviewInput);

		// 3. Preserves manual Tab to another focusable control while in flight
		const otherControl = new MockHTMLElement({ tagName: 'INPUT' });
		doc.activeElement = otherControl;
		reviewInput.focus.mockClear();
		reconcileReadHistoryReviewFocus({
			doc,
			itemId: 42,
			targetKind: 'save'
		});
		expect(reviewInput.focus).not.toHaveBeenCalled();
		expect(doc.activeElement).toBe(otherControl);

		// 4. Closed <details> falls back to card <summary>
		details.open = false;
		doc.activeElement = doc.body;
		reconcileReadHistoryReviewFocus({
			doc,
			itemId: 42,
			targetKind: 'save'
		});
		expect(summary.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(summary);

		// 5. Unmounted card falls back to adjacent card, filters, then heading
		doc.elements.delete('#read-review-42');
		doc.elements.delete('[data-save-read-review="42"]');
		doc.elements.delete('[data-clear-read-review="42"]');
		const fallbacks = buildReadHistoryReviewFocusFallbacks({ itemId: 42, nextFocusId: 77 });
		expect(fallbacks).toContain('#read-review-77');
		expect(fallbacks).toContain('#read-date-77');
		expect(fallbacks).toContain('#reading-history-source-filter');
		expect(fallbacks).toContain('#reading-history-rating-filter');
		expect(fallbacks.at(-1)).toBe('[data-view-heading]');

		const adjacentDateInput = new MockHTMLElement({ tagName: 'INPUT' });
		doc.elements.set('#read-date-77', adjacentDateInput);
		doc.activeElement = doc.body;
		reconcileReadHistoryReviewFocus({
			doc,
			itemId: 42,
			targetKind: 'clear',
			fallback: fallbacks
		});
		expect(adjacentDateInput.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(adjacentDateInput);

		doc.elements.delete('#read-date-77');
		const ratingFilterSelect = new MockHTMLElement({ tagName: 'SELECT' });
		doc.elements.set('#reading-history-rating-filter', ratingFilterSelect);
		doc.activeElement = doc.body;
		reconcileReadHistoryReviewFocus({
			doc,
			itemId: 42,
			targetKind: 'input',
			fallback: buildReadHistoryReviewFocusFallbacks({ itemId: 42, nextFocusId: null })
		});
		expect(ratingFilterSelect.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(ratingFilterSelect);
	});

	it('reconciles Read History exclusion toggle focus across kept buttons, manual Tab moves, adjacent cards, recommendations filter, and heading fallback', () => {
		const doc = setupMockDoc();
		const toggle42 = new MockHTMLElement({ tagName: 'BUTTON' });
		const toggle77 = new MockHTMLElement({ tagName: 'BUTTON' });
		const remainingToggle = new MockHTMLElement({ tagName: 'BUTTON' });
		const recsFilter = new MockHTMLElement({ tagName: 'SELECT' });
		const heading = new MockHTMLElement({ tagName: 'H1', attrs: { tabindex: '-1' } });

		doc.elements.set('[data-exclude-recs-toggle="42"]', toggle42);
		doc.elements.set('[data-exclude-recs-toggle="77"]', toggle77);
		doc.elements.set(
			'[data-exclude-recs-toggle]:not([data-exclude-recs-toggle="42"])',
			remainingToggle
		);
		doc.elements.set('#reading-history-recommendations-filter', recsFilter);
		doc.elements.set('[data-view-heading]', heading);

		// 1. Captures focus only when the item's exclusion toggle is active
		doc.activeElement = toggle77;
		expect(captureReadHistoryExclusionFocus(doc, 42)).toBe(false);
		doc.activeElement = toggle42;
		expect(captureReadHistoryExclusionFocus(doc, 42)).toBe(true);

		// 2. Keeps focus on the same toggle if still mounted and focused
		reconcileReadHistoryExclusionFocus({
			doc,
			itemId: 42,
			hadFocus: true,
			fallback: buildReadHistoryExclusionFocusFallbacks({ itemId: 42, nextFocusId: 77 })
		});
		expect(toggle42.focus).not.toHaveBeenCalled();
		expect(doc.activeElement).toBe(toggle42);

		// 3. Preserves manual Tab move to another focusable control before tick() runs
		const otherControl = new MockHTMLElement({ tagName: 'INPUT' });
		doc.activeElement = otherControl;
		reconcileReadHistoryExclusionFocus({
			doc,
			itemId: 42,
			hadFocus: true,
			fallback: buildReadHistoryExclusionFocusFallbacks({ itemId: 42, nextFocusId: 77 })
		});
		expect(toggle42.focus).not.toHaveBeenCalled();
		expect(toggle77.focus).not.toHaveBeenCalled();
		expect(doc.activeElement).toBe(otherControl);

		// 4. Restores same toggle if still mounted and focus dropped to document.body
		doc.activeElement = doc.body;
		reconcileReadHistoryExclusionFocus({
			doc,
			itemId: 42,
			hadFocus: true,
			fallback: buildReadHistoryExclusionFocusFallbacks({ itemId: 42, nextFocusId: 77 })
		});
		expect(toggle42.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(toggle42);

		// 5. Fallback order when card 42 unmounts: nextFocusId -> remaining toggle -> #reading-history-recommendations-filter -> heading
		const fallbacks = buildReadHistoryExclusionFocusFallbacks({ itemId: 42, nextFocusId: 77 });
		expect(fallbacks[0]).toBe('[data-exclude-recs-toggle="77"]');
		expect(fallbacks[1]).toBe('[data-exclude-recs-toggle]:not([data-exclude-recs-toggle="42"])');
		expect(fallbacks[2]).toBe('#reading-history-recommendations-filter');
		expect(fallbacks.at(-1)).toBe('[data-view-heading]');

		doc.elements.delete('[data-exclude-recs-toggle="42"]');
		doc.activeElement = doc.body;
		reconcileReadHistoryExclusionFocus({
			doc,
			itemId: 42,
			hadFocus: true,
			fallback: fallbacks
		});
		expect(toggle77.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(toggle77);

		// 6. Falls back to any remaining toggle when nextFocusId is unavailable
		doc.elements.delete('[data-exclude-recs-toggle="77"]');
		doc.activeElement = doc.body;
		reconcileReadHistoryExclusionFocus({
			doc,
			itemId: 42,
			hadFocus: true,
			fallback: fallbacks
		});
		expect(remainingToggle.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(remainingToggle);

		// 7. Falls back to #reading-history-recommendations-filter when last card unmounts
		doc.elements.delete('[data-exclude-recs-toggle]:not([data-exclude-recs-toggle="42"])');
		doc.activeElement = doc.body;
		reconcileReadHistoryExclusionFocus({
			doc,
			itemId: 42,
			hadFocus: true,
			fallback: buildReadHistoryExclusionFocusFallbacks({ itemId: 42, nextFocusId: null })
		});
		expect(recsFilter.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(recsFilter);

		// 8. Falls back to [data-view-heading] when filter selects are absent
		doc.elements.delete('#reading-history-recommendations-filter');
		doc.activeElement = doc.body;
		reconcileReadHistoryExclusionFocus({
			doc,
			itemId: 42,
			hadFocus: true,
			fallback: buildReadHistoryExclusionFocusFallbacks({ itemId: 42, nextFocusId: null })
		});
		expect(heading.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(heading);
	});

	it('restores retry focus to remounted retry button on failure, moves to loaded content on recovery, respects manual Tab, and contains modal scope', () => {
		const doc = setupMockDoc();
		const retryBtn1 = new MockHTMLElement();
		doc.elements.set('[data-slice-retry="saved"]', retryBtn1);
		doc.activeElement = retryBtn1;

		const ctxFail = captureRetryFocusContext({ doc });
		expect(ctxFail.hadFocusBeforeRetry).toBe(true);

		// Retry starts -> old retry button unmounts and focus drops to body
		retryBtn1.isConnected = false;
		doc.elements.delete('[data-slice-retry="saved"]');
		doc.activeElement = doc.body;

		// Failure remounts a fresh retry button -> focus returns to new retry button
		const retryBtn2 = new MockHTMLElement();
		doc.elements.set('[data-slice-retry="saved"]', retryBtn2);
		reconcileRetryFocusAfterUpdate({
			context: ctxFail,
			outcome: 'error',
			retryTargets: '[data-slice-retry="saved"]',
			recoveryTargets: '[data-card-action="mark-read"]'
		});
		expect(retryBtn2.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(retryBtn2);

		// Second retry succeeds -> focus moves to loaded card control
		const ctxSuccess = captureRetryFocusContext({ doc });
		retryBtn2.isConnected = false;
		doc.elements.delete('[data-slice-retry="saved"]');
		doc.activeElement = doc.body;

		const loadedCardBtn = new MockHTMLElement();
		doc.elements.set('[data-card-action="mark-read"]', loadedCardBtn);
		reconcileRetryFocusAfterUpdate({
			context: ctxSuccess,
			outcome: 'ready',
			retryTargets: '[data-slice-retry="saved"]',
			recoveryTargets: '[data-card-action="mark-read"]'
		});
		expect(loadedCardBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(loadedCardBtn);

		// Manual Tab during in-flight retry is preserved
		const retryBtn3 = new MockHTMLElement();
		const navBtn = new MockHTMLElement();
		doc.activeElement = retryBtn3;
		const ctxManualTab = captureRetryFocusContext({ doc });
		retryBtn3.isConnected = false;
		doc.activeElement = navBtn;
		reconcileRetryFocusAfterUpdate({
			context: ctxManualTab,
			outcome: 'ready',
			retryTargets: '[data-slice-retry="saved"]',
			recoveryTargets: '[data-card-action="mark-read"]'
		});
		expect(doc.activeElement).toBe(navBtn);

		// Modal dialog scope: parks focus mid-flight and restores inside dialog on failure and recovery
		const modalSearchSubmit = new MockHTMLElement();
		const modalRetry1 = new MockHTMLElement();
		const modalRetry2 = new MockHTMLElement();
		const modalResultAdd = new MockHTMLElement();
		const modalElements = new Map<string, MockHTMLElement>([
			['[data-librarr-search-submit]', modalSearchSubmit],
			['[data-librarr-retry]', modalRetry1]
		]);
		const modalDialog = new MockHTMLElement({ tagName: 'DIALOG', open: true });
		modalDialog.querySelector = (selector: string) => modalElements.get(selector) ?? null;
		const modalScope = Object.assign(modalDialog, {
			contains: (node: Node | null) =>
				node === (modalSearchSubmit as unknown as Node) ||
				node === (modalRetry1 as unknown as Node) ||
				node === (modalRetry2 as unknown as Node) ||
				node === (modalResultAdd as unknown as Node)
		});

		doc.activeElement = modalRetry1;
		const ctxModal = captureRetryFocusContext({ doc, scope: modalScope });
		modalRetry1.isConnected = false;
		modalElements.delete('[data-librarr-retry]');
		doc.activeElement = doc.body;

		parkRetryFocusTarget(
			ctxModal,
			['[data-librarr-search-submit]'],
			modalScope as unknown as ParentNode
		);
		expect(doc.activeElement).toBe(modalSearchSubmit);

		// Modal retry fails -> moves from parked submit button back to remounted Retry button
		modalElements.set('[data-librarr-retry]', modalRetry2);
		reconcileRetryFocusAfterUpdate({
			context: ctxModal,
			outcome: 'error',
			retryTargets: ['[data-librarr-retry]'],
			recoveryTargets: ['[data-librarr-result-action]'],
			scope: modalScope as unknown as ParentNode
		});
		expect(doc.activeElement).toBe(modalRetry2);

		// Modal retry recovers -> moves inside dialog to loaded result action
		const ctxModalRecover = captureRetryFocusContext({ doc, scope: modalScope });
		modalRetry2.isConnected = false;
		modalElements.delete('[data-librarr-retry]');
		doc.activeElement = doc.body;
		parkRetryFocusTarget(
			ctxModalRecover,
			['[data-librarr-search-submit]'],
			modalScope as unknown as ParentNode
		);
		modalElements.set('[data-librarr-result-action]', modalResultAdd);
		reconcileRetryFocusAfterUpdate({
			context: ctxModalRecover,
			outcome: 'ready',
			retryTargets: ['[data-librarr-retry]'],
			recoveryTargets: ['[data-librarr-result-action]'],
			scope: modalScope as unknown as ParentNode
		});
		expect(doc.activeElement).toBe(modalResultAdd);
	});

	it('recovers focus via SOURCE_TRIAGE_FALLBACK_SELECTORS for toggle-source-* and toggle-default when a filtered row unmounts', () => {
		const doc = setupMockDoc();
		const unmountedSwitch = new MockHTMLElement({ isConnected: false });
		const remainingSwitch = new MockHTMLElement({ attrs: { role: 'switch' } });
		const clearFiltersBtn = new MockHTMLElement({ attrs: { 'data-clear-source-filters': '' } });
		const searchInput = new MockHTMLElement({ tagName: 'INPUT' });
		const activeChip = new MockHTMLElement({ attrs: { 'aria-pressed': 'true' } });
		const activeTab = new MockHTMLElement({ attrs: { role: 'tab', 'aria-selected': 'true' } });
		const heading = new MockHTMLElement({ tagName: 'H1', attrs: { tabindex: '-1' } });

		doc.elements.set('#sources-active-panel button[role="switch"]:not(:disabled)', remainingSwitch);
		doc.elements.set('[data-clear-source-filters]', clearFiltersBtn);
		doc.elements.set('#sources-search-input', searchInput);
		doc.elements.set('[aria-label="Filter sources by status"] button[aria-pressed="true"]', activeChip);
		doc.elements.set('[role="tab"][aria-selected="true"]', activeTab);
		doc.elements.set('#sources-view-heading', heading);

		// 1. toggle-source-* with another visible switch -> focuses remaining switch
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: unmountedSwitch as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('toggle-source-17')
		});
		expect(remainingSwitch.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(remainingSwitch);

		// 2. toggle-default when zero sources remain under active filter -> focuses [data-clear-source-filters]
		doc.elements.delete('#sources-active-panel button[role="switch"]:not(:disabled)');
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: unmountedSwitch as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('toggle-default')
		});
		expect(clearFiltersBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(clearFiltersBtn);

		// 3. No clear button -> falls back to #sources-search-input -> active chip -> active tab -> #sources-view-heading
		doc.elements.delete('[data-clear-source-filters]');
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: unmountedSwitch as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('toggle-source-18')
		});
		expect(searchInput.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(searchInput);

		doc.elements.delete('#sources-search-input');
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: unmountedSwitch as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('toggle-default')
		});
		expect(activeChip.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(activeChip);

		doc.elements.delete('[aria-label="Filter sources by status"] button[aria-pressed="true"]');
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: unmountedSwitch as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('toggle-source-19')
		});
		expect(activeTab.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(activeTab);

		doc.elements.delete('[role="tab"][aria-selected="true"]');
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: unmountedSwitch as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('toggle-default')
		});
		expect(heading.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(heading);

		// 4. Manual focus shift before response finishes is preserved
		const manualTarget = new MockHTMLElement();
		doc.activeElement = manualTarget;
		heading.focus.mockClear();
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: unmountedSwitch as unknown as Element,
			hadFocus: true,
			fallback: resolvePendingActionFallback('toggle-source-20')
		});
		expect(heading.focus).not.toHaveBeenCalled();
		expect(doc.activeElement).toBe(manualTarget);
	});
});

describe('Pending focus, repeated keyboard activation, and failure recovery across shared dialogs and Reading History in real Chromium DOM', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/__virtual_pending_harness_entry.ts',
			files: {
				'src/lib/__virtual_PendingHarness.svelte': `
					<script lang="ts">
						import { enhance } from '$app/forms';
						import { tick } from 'svelte';
						import LogoutMenuForm from '#lib/components/LogoutMenuForm.svelte';
						import ModalDialog from '#lib/components/ModalDialog.svelte';
						import PopoverDialog from '#lib/components/PopoverDialog.svelte';
						import MarkReadModal from '#lib/components/reader/MarkReadModal.svelte';
						import RemoveReadModal from '#lib/components/reader/RemoveReadModal.svelte';
						import { sortReadingHistory, type ReadingHistoryItem } from '#lib/page-state.js';
						import {
							buildReadHistoryDateFocusFallbacks,
							captureReadHistoryDateFocus,
							reconcileReadHistoryDateFocus
						} from '#lib/pending-focus.js';
						import { createMarkReadSubmit } from '#lib/mark-read-form-action.js';
						import { createLogoutSubmit } from '#lib/reader-form-actions.js';

						// --- 1. Reading History state ---
						let readingHistory = $state<ReadingHistoryItem[]>([
							{
								id: 1,
								title: 'Dated Recent',
								author: 'Author A',
								rating: 5,
								source: 'manual',
								read_at: '2026-05-10',
								created_at: '2026-05-10T00:00:00Z',
								algorithm_score: 90,
								algorithm_explanation: [],
								rank_score: null
							},
							{
								id: 2,
								title: 'Dated Older',
								author: 'Author B',
								rating: 4,
								source: 'manual',
								read_at: '2025-01-15',
								created_at: '2025-01-15T00:00:00Z',
								algorithm_score: 80,
								algorithm_explanation: [],
								rank_score: null
							},
							{
								id: 3,
								title: 'Undated Book',
								author: 'Author C',
								rating: 4,
								source: 'manual',
								read_at: null,
								created_at: '2026-01-01T00:00:00Z',
								algorithm_score: 75,
								algorithm_explanation: [],
								rank_score: null
							}
						]);
						let readDateDrafts = $state<Record<number, string>>({});
						let pendingReadDateIds = $state(new Set<number>());
						let saveCallCount = $state(0);
						let blurToBodyCount = $state(0);
						let datedOnlyFilter = $state(false);
						const sortedItems = $derived(
							sortReadingHistory(
								datedOnlyFilter ? readingHistory.filter((entry) => Boolean(entry.read_at)) : readingHistory,
								'recent',
								false
							)
						);
						(window as unknown as { __setDatedOnlyFilter: (v: boolean) => void }).__setDatedOnlyFilter = (v) => {
							datedOnlyFilter = v;
						};

						let historyResolver: ((status: number) => void) | null = null;
						(window as unknown as {
							__resolveSave: (status: number) => void;
						}).__resolveSave = (status: number) => {
							historyResolver?.(status);
						};

						async function saveReadHistoryDate(item: ReadingHistoryItem, explicitReadAt?: string | null) {
							if (pendingReadDateIds.has(item.id)) return;
							saveCallCount += 1;
							const rawDraft =
								explicitReadAt !== undefined
									? explicitReadAt
									: (readDateDrafts[item.id] ?? item.read_at ?? '').trim();
							const nextReadAt = rawDraft === null || rawDraft === '' ? null : rawDraft;
							const focusTargetKind = captureReadHistoryDateFocus(document, item.id);
							const currentIds = sortedItems.map((entry) => entry.id);
							const currentIdx = currentIds.indexOf(item.id);
							const nextFocusId =
								currentIdx >= 0
									? (currentIds[currentIdx + 1] ?? currentIds[currentIdx - 1] ?? null)
									: null;
							const focusFallbacks = buildReadHistoryDateFocusFallbacks({
								itemId: item.id,
								nextFocusId
							});
							const snapshot = { ...item };
							const nextPending = new Set(pendingReadDateIds);
							nextPending.add(item.id);
							pendingReadDateIds = nextPending;
							readingHistory = readingHistory.map((entry) =>
								entry.id === item.id ? { ...entry, read_at: nextReadAt } : entry
							);
							if (focusTargetKind) {
								void tick().then(() => {
									reconcileReadHistoryDateFocus({
										doc: document,
										itemId: item.id,
										targetKind: focusTargetKind,
										fallback: focusFallbacks
									});
								});
							}
							try {
								const status = await new Promise<number>((resolve) => {
									historyResolver = resolve;
								});
								if (status >= 400) {
									throw new Error('Server failure');
								}
								const nextDrafts = { ...readDateDrafts };
								delete nextDrafts[item.id];
								readDateDrafts = nextDrafts;
							} catch {
								readingHistory = readingHistory.map((entry) =>
									entry.id === item.id ? snapshot : entry
								);
							} finally {
								const donePending = new Set(pendingReadDateIds);
								donePending.delete(item.id);
								pendingReadDateIds = donePending;
								if (focusTargetKind) {
									await tick();
									reconcileReadHistoryDateFocus({
										doc: document,
										itemId: item.id,
										targetKind: focusTargetKind,
										fallback: focusFallbacks
									});
								}
							}
						}

						// --- 2. Shared ModalDialog + Mark Read & Librarr state ---
						let pendingActions = $state(new Set<string>());
						function withPending(key: string, add: boolean) {
							const next = new Set(pendingActions);
							if (add) next.add(key);
							else next.delete(key);
							pendingActions = next;
						}
						function isPending(key: string) {
							return pendingActions.has(key);
						}

						let shortlistCards = $state([
							{ id: 101, title: 'Piranesi' },
							{ id: 102, title: 'Station Eleven' }
						]);
						let markReadBook = $state<{ id: number; title: string } | null>(null);
						let markReadOpener = $state<Element | null>(null);
						let markReadError = $state('');
						let markReadRequests = $state(0);

						function openMarkRead(book: { id: number; title: string }) {
							markReadOpener = document.activeElement;
							markReadError = '';
							markReadBook = book;
						}
						function closeMarkRead() {
							markReadBook = null;
							markReadError = '';
						}
						function resolveMarkReadFallback() {
							return ['[data-card-mark-read="102"]', '#shortlist-heading'];
						}

						const submitMarkRead = (bookId: number) =>
							createMarkReadSubmit({
								bookId,
								isPending,
								setError: (msg) => {
									markReadError = msg;
								},
								setPending: withPending,
								startOptimistic: () => ({
									commit: () => {
										shortlistCards = shortlistCards.filter((c) => c.id !== bookId);
										closeMarkRead();
									}
								}),
								onSuccess: () => {}
							});

						let librarrOpen = $state(false);
						let librarrOpener = $state<Element | null>(null);
						let librarrBulkAdding = $state(false);
						let librarrAddingKey = $state<string | null>(null);
						let librarrAdded = $state(new Set<string>());
						let librarrError = $state('');
						let librarrAttemptedIds = $state<string[]>([]);
						const librarrMatches = [
							{ id: 'match-a', title: 'Piranesi (Hardcover)' },
							{ id: 'match-b', title: 'Piranesi (Audiobook)' }
						];

						let librarrItemResolver: ((ok: boolean) => void) | null = null;
						(window as unknown as {
							__resolveLibrarrItem: (ok: boolean) => void;
						}).__resolveLibrarrItem = (ok: boolean) => {
							librarrItemResolver?.(ok);
						};

						function openLibrarr() {
							librarrOpener = document.activeElement;
							librarrAdded = new Set();
							librarrError = '';
							librarrAttemptedIds = [];
							librarrOpen = true;
						}
						function closeLibrarr() {
							librarrOpen = false;
						}

						async function addSingleLibrarr(id: string): Promise<boolean> {
							if (librarrAddingKey !== null || librarrAdded.has(id)) return false;
							librarrAddingKey = id;
							librarrAttemptedIds = [...librarrAttemptedIds, id];
							try {
								const ok = await new Promise<boolean>((resolve) => {
									librarrItemResolver = resolve;
								});
								if (!ok) {
									librarrError = \`Failed \${id}\`;
									return false;
								}
								const next = new Set(librarrAdded);
								next.add(id);
								librarrAdded = next;
								return true;
							} finally {
								if (librarrAddingKey === id) librarrAddingKey = null;
							}
						}

						async function addBulkLibrarr() {
							const pendingMatches = librarrMatches.filter((m) => !librarrAdded.has(m.id));
							if (!pendingMatches.length || librarrAddingKey !== null || librarrBulkAdding) return;
							librarrBulkAdding = true;
							librarrError = '';
							let added = 0;
							let failed = 0;
							try {
								for (const item of pendingMatches) {
									const ok = await addSingleLibrarr(item.id);
									if (ok) added += 1;
									else failed += 1;
								}
							} finally {
								librarrBulkAdding = false;
							}
							if (failed) {
								librarrError = \`\${failed} match could not be added.\`;
							} else if (added) {
								closeLibrarr();
							}
						}

						// --- 3. Shared PopoverDialog + LogoutMenuForm state ---
						let profileOpen = $state(false);
						let logoutError = $state('');
						let logoutRequests = $state(0);

						function submitLogout(closePopover: (restoreFocus?: boolean) => void) {
							return createLogoutSubmit({
								isPending: () => isPending('logout'),
								setPending: (p) => withPending('logout', p),
								closeMenu: (opts) => closePopover(opts?.restoreFocus ?? false),
								announceError: (msg) => {
									logoutError = msg;
								},
								notifyLogout: () => {}
							});
						}

						// Wire window.__mockFormAction so $app/forms enhance drives MarkRead and Logout
						let actionResolver: ((outcome: { result: Record<string, unknown> }) => void) | null = null;
						(window as unknown as {
							__mockFormAction: (input: { action: URL }) => Promise<{ result: Record<string, unknown> }>;
							__resolveFormAction: (result: Record<string, unknown>) => void;
						}).__mockFormAction = ({ action }) => {
							if (action.search.includes('markRead')) {
								markReadRequests += 1;
							} else if (action.pathname.includes('/auth/logout')) {
								logoutRequests += 1;
							}
							return new Promise((resolve) => {
								actionResolver = resolve;
							});
						};
						(window as unknown as {
							__resolveFormAction: (result: Record<string, unknown>) => void;
						}).__resolveFormAction = (result) => {
							actionResolver?.({ result });
						};
						let realMarkReadBook = $state<{ id: number; title: string; author: string; status: string } | null>(null);
						let realMarkReadError = $state('');
						let removeReadItem = $state<{ id: number; title: string; author: string; source: string } | null>(null);
						let removeReadPending = $state(false);
						let removeReadTarget = $state<'discover' | 'shortlist'>('discover');
						let removeReadConfirmCalls = $state(0);
						let removeReadCloseCalls = $state(0);

						const submitRealMarkRead = (bookId: number) =>
							createMarkReadSubmit({
								bookId,
								isPending,
								setError: (msg) => {
									realMarkReadError = msg;
								},
								setPending: withPending,
								startOptimistic: () => ({}),
								onSuccess: () => {
									realMarkReadBook = null;
									realMarkReadError = '';
								}
							});

						(window as unknown as Record<string, unknown>).__openRealMarkRead = () => {
							realMarkReadError = '';
							realMarkReadBook = { id: 201, title: 'Piranesi', author: 'Susanna Clarke', status: 'shortlist' };
						};
						(window as unknown as Record<string, unknown>).__closeRealMarkRead = () => {
							realMarkReadBook = null;
							realMarkReadError = '';
						};
						(window as unknown as Record<string, unknown>).__openRemoveRead = (pending = false) => {
							removeReadTarget = 'discover';
							removeReadPending = pending;
							removeReadItem = { id: 501, title: 'Dune', author: 'Frank Herbert', source: 'manual' };
						};
						(window as unknown as Record<string, unknown>).__setRemoveReadPending = (pending: boolean) => {
							removeReadPending = pending;
						};
						(window as unknown as Record<string, unknown>).__closeRemoveRead = () => {
							removeReadItem = null;
							removeReadPending = false;
						};
						(window as unknown as Record<string, unknown>).__getRemoveReadState = () => ({
							targetStatus: removeReadTarget,
							confirmCalls: removeReadConfirmCalls,
							closeCalls: removeReadCloseCalls
						});
					</script>

					<header>
						<PopoverDialog
							bind:open={profileOpen}
							topLayer
							panelId="test-profile-panel"
							triggerLabel="Open profile menu"
							dialogLabel="Profile"
						>
							{#snippet trigger()}
								<span>Profile</span>
							{/snippet}
							{#snippet children({ close })}
								<a id="account-link" href="#account">Account settings</a>
								<LogoutMenuForm
									profileId="reader-1"
									pending={isPending('logout')}
									onSubmit={submitLogout(close)}
								/>
							{/snippet}
						</PopoverDialog>
					</header>

					<section>
						<h2 id="shortlist-heading" tabindex="-1">Your shortlist.</h2>
						{#each shortlistCards as card (card.id)}
							<article data-book-card={card.id}>
								<button
									type="button"
									id={\`open-mark-read-\${card.id}\`}
									data-card-mark-read={card.id}
									onclick={() => openMarkRead(card)}
								>Mark Read {card.title}</button>
								<button
									type="button"
									id={\`open-librarr-\${card.id}\`}
									onclick={() => openLibrarr()}
								>Find in Librarr</button>
							</article>
						{/each}
					</section>

					{#if markReadBook}
						<ModalDialog
							open={Boolean(markReadBook)}
							ariaLabelledby="mark-read-title"
							opener={markReadOpener}
							fallback={resolveMarkReadFallback}
							onClose={closeMarkRead}
						>
							<h2 id="mark-read-title">Mark Read: {markReadBook.title}</h2>
							<button type="button" id="mark-read-close" data-modal-initial-focus onclick={closeMarkRead}>Close</button>
							<form method="POST" action="?/markRead" use:enhance={submitMarkRead(markReadBook.id)}>
								{#if markReadError}<p id="mark-read-error" role="alert">{markReadError}</p>{/if}
								<button
									type="submit"
									id="mark-read-submit"
									aria-disabled={isPending(\`shortlist-read-\${markReadBook.id}\`)}
									aria-busy={isPending(\`shortlist-read-\${markReadBook.id}\`)}
								>Mark Read</button>
							</form>
						</ModalDialog>
					{/if}

					{#if realMarkReadBook}
						<MarkReadModal
							book={realMarkReadBook as never}
							bind:error={realMarkReadError}
							{isPending}
							submitMarkRead={submitRealMarkRead}
							motionDuration={() => 0}
							onClose={() => {
								realMarkReadBook = null;
								realMarkReadError = '';
							}}
						/>
					{/if}

					<RemoveReadModal
						item={removeReadItem}
						bind:targetStatus={removeReadTarget}
						pending={removeReadPending}
						onClose={() => {
							removeReadCloseCalls += 1;
							removeReadItem = null;
						}}
						onConfirm={() => {
							removeReadConfirmCalls += 1;
						}}
					/>

					{#if librarrOpen}
						<ModalDialog
							open={librarrOpen}
							ariaLabelledby="librarr-title"
							opener={librarrOpener}
							onClose={closeLibrarr}
						>
							<h2 id="librarr-title">Find a book to add</h2>
							<button type="button" id="librarr-close" data-modal-initial-focus onclick={closeLibrarr}>Close</button>
							{#if librarrError}<p id="librarr-error" role="alert">{librarrError}</p>{/if}
							<button
								type="button"
								id="librarr-bulk-add"
								aria-disabled={librarrAddingKey !== null || librarrBulkAdding || librarrMatches.every((m) => librarrAdded.has(m.id))}
								aria-busy={librarrBulkAdding}
								onclick={(event) => {
									if (librarrAddingKey !== null || librarrBulkAdding || librarrMatches.every((m) => librarrAdded.has(m.id))) {
										event.preventDefault();
										return;
									}
									void addBulkLibrarr();
								}}
							>Add high-confidence matches</button>
						</ModalDialog>
					{/if}

					<select id="reading-history-source-filter"><option value="all">All sources</option></select>
					<div
						id="history-list"
						onfocusout={() => {
							setTimeout(() => {
								if (document.activeElement === document.body) {
									blurToBodyCount += 1;
								}
							}, 0);
						}}
					>
						{#each sortedItems as item (item.id)}
							<article data-book-id={item.id}>
								<h3>{item.title}</h3>
								<input
									id={\`read-date-\${item.id}\`}
									type="date"
									value={readDateDrafts[item.id] ?? item.read_at ?? ''}
									readonly={pendingReadDateIds.has(item.id)}
									aria-busy={pendingReadDateIds.has(item.id)}
									oninput={(event) => {
										if (pendingReadDateIds.has(item.id)) return;
										readDateDrafts = {
											...readDateDrafts,
											[item.id]: (event.currentTarget as HTMLInputElement).value
										};
									}}
								/>
								<button
									type="button"
									id={\`save-date-\${item.id}\`}
									data-save-read-date={item.id}
									aria-disabled={pendingReadDateIds.has(item.id)}
									aria-busy={pendingReadDateIds.has(item.id)}
									onclick={(event) => {
										if (pendingReadDateIds.has(item.id)) {
											event.preventDefault();
											return;
										}
										void saveReadHistoryDate(item);
									}}
								>Save date</button>
								{#if item.read_at}
									<button
										type="button"
										id={\`clear-date-\${item.id}\`}
										data-clear-read-date={item.id}
										aria-disabled={pendingReadDateIds.has(item.id)}
										aria-busy={pendingReadDateIds.has(item.id)}
										onclick={(event) => {
											if (pendingReadDateIds.has(item.id)) {
												event.preventDefault();
												return;
											}
											void saveReadHistoryDate(item, null);
										}}
									>Clear date</button>
								{/if}
							</article>
						{/each}
					</div>
					<output id="order-out">{sortedItems.map((i) => i.id).join(',')}:{blurToBodyCount}:{saveCallCount}</output>
					<output id="dialog-out">{markReadRequests}:{markReadError}|{librarrAttemptedIds.join(',')}:{String(librarrBulkAdding)}|{logoutRequests}:{String(profileOpen)}:{logoutError}</output>
				`,
				'src/lib/__virtual_pending_harness_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import PendingHarness from './__virtual_PendingHarness.svelte';

					mount(PendingHarness, { target: document.getElementById('app')! });
					(window as unknown as { __flush: typeof flushSync }).__flush = flushSync;
				`
			}
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 30_000);

	afterAll(async () => {
		await session?.close();
	});

	it('keeps Save date, #read-date-${id}, and Clear date focused via keyboard across repeated Enter presses, 500 failure rollback, and retry', async () => {
		const initialOrder = await session.evaluate<string>(
			`document.getElementById('order-out').textContent ?? ''`
		);
		expect(initialOrder).toBe('1,2,3:0:0');

		// 1. Set undated book 3 to 2026-06-01, focus Save date, press Enter + repeated Enter while pending
		await session.evaluate(`
			(() => {
				const input = document.getElementById('read-date-3');
				input.value = '2026-06-01';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				document.getElementById('save-date-3').focus();
			})()
		`);
		await session.pressKey('Enter');
		await session.pressKey('Enter'); // Repeated activation while pending must be ignored!

		const inFlight200 = await session.evaluate<
			Promise<{
				activeId: string;
				focusVisible: boolean;
				ariaDisabled: string | null;
				ariaBusy: string | null;
				inputReadOnly: boolean;
				order: string;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			const saveBtn = document.getElementById('save-date-3');
			const input = document.getElementById('read-date-3');
			return {
				activeId: document.activeElement?.id ?? '',
				focusVisible: saveBtn.matches(':focus-visible'),
				ariaDisabled: saveBtn.getAttribute('aria-disabled'),
				ariaBusy: saveBtn.getAttribute('aria-busy'),
				inputReadOnly: input.readOnly,
				order: document.getElementById('order-out').textContent ?? ''
			};
		})()`);

		expect(inFlight200).toEqual({
			activeId: 'save-date-3',
			focusVisible: true,
			ariaDisabled: 'true',
			ariaBusy: 'true',
			inputReadOnly: true,
			order: '3,1,2:0:1'
		});

		const settled200 = await session.evaluate<
			Promise<{ activeId: string; ariaDisabled: string | null; order: string }>
		>(`(async () => {
			window.__resolveSave(200);
			await new Promise((r) => setTimeout(r, 20));
			const saveBtn = document.getElementById('save-date-3');
			return {
				activeId: document.activeElement?.id ?? '',
				ariaDisabled: saveBtn.getAttribute('aria-disabled'),
				order: document.getElementById('order-out').textContent ?? ''
			};
		})()`);

		expect(settled200).toEqual({
			activeId: 'save-date-3',
			ariaDisabled: 'false',
			order: '3,1,2:0:1'
		});

		// 2. Focus Clear date on book 3, press Enter -> optimistic clear unmounts Clear date and focuses #read-date-3;
		// then fail with 500 -> Clear date remounts, regains focus, and recovers pending state so retry via Enter succeeds!
		await session.evaluate(`document.getElementById('clear-date-3').focus()`);
		await session.pressKey('Enter');

		const clearRollback = await session.evaluate<
			Promise<{
				inFlightActiveId: string;
				rolledBackActiveId: string;
				rolledBackAriaDisabled: string | null;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			const inFlightActiveId = document.activeElement?.id ?? '';
			window.__resolveSave(500);
			await new Promise((r) => setTimeout(r, 20));
			const clearBtn = document.getElementById('clear-date-3');
			return {
				inFlightActiveId,
				rolledBackActiveId: document.activeElement?.id ?? '',
				rolledBackAriaDisabled: clearBtn?.getAttribute('aria-disabled') ?? null
			};
		})()`);

		expect(clearRollback).toEqual({
			inFlightActiveId: 'read-date-3',
			rolledBackActiveId: 'clear-date-3',
			rolledBackAriaDisabled: 'false'
		});

		// Immediate keyboard Enter retry on Clear date succeeds and leaves focus on #read-date-3
		await session.pressKey('Enter');
		const clearRetrySuccess = await session.evaluate<
			Promise<{ activeId: string; order: string }>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			window.__resolveSave(200);
			await new Promise((r) => setTimeout(r, 20));
			return {
				activeId: document.activeElement?.id ?? '',
				order: document.getElementById('order-out').textContent ?? ''
			};
		})()`);

		expect(clearRetrySuccess).toEqual({
			activeId: 'read-date-3',
			order: '1,2,3:0:3'
		});
	});

	it('preserves keyboard focus inside shared ModalDialog during Mark Read and Librarr bulk actions, blocks repeated Enter presses, and recovers cleanly after failure', async () => {
		// 1. Open Mark Read ModalDialog from card 101 via keyboard Enter
		await session.evaluate(`document.getElementById('open-mark-read-101').focus()`);
		await session.pressKey('Enter');
		await session.evaluate(`document.getElementById('mark-read-submit').focus()`);

		// Press Enter twice while pending: second press must be cancelled via per-form pending state + aria-disabled
		await session.pressKey('Enter');
		await session.pressKey('Enter');

		const markReadPending = await session.evaluate<
			Promise<{
				activeId: string;
				focusVisible: boolean;
				ariaDisabled: string | null;
				dialogOut: string;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			const submitBtn = document.getElementById('mark-read-submit');
			return {
				activeId: document.activeElement?.id ?? '',
				focusVisible: submitBtn.matches(':focus-visible'),
				ariaDisabled: submitBtn.getAttribute('aria-disabled'),
				dialogOut: document.getElementById('dialog-out').textContent ?? ''
			};
		})()`);

		expect(markReadPending.activeId).toBe('mark-read-submit');
		expect(markReadPending.focusVisible).toBe(true);
		expect(markReadPending.ariaDisabled).toBe('true');
		expect(markReadPending.dialogOut.startsWith('1:|')).toBe(true);

		// Fail first submission -> pending recovers to false, error alert renders, focus stays on Mark Read submit (NOT Close or BODY)
		const markReadAfterFailure = await session.evaluate<
			Promise<{
				activeId: string;
				ariaDisabled: string | null;
				errorText: string;
			}>
		>(`(async () => {
			window.__resolveFormAction({
				type: 'failure',
				status: 500,
				data: { message: 'Database busy, try again.' }
			});
			await new Promise((r) => setTimeout(r, 20));
			const submitBtn = document.getElementById('mark-read-submit');
			return {
				activeId: document.activeElement?.id ?? '',
				ariaDisabled: submitBtn.getAttribute('aria-disabled'),
				errorText: document.getElementById('mark-read-error')?.textContent ?? ''
			};
		})()`);

		expect(markReadAfterFailure).toEqual({
			activeId: 'mark-read-submit',
			ariaDisabled: 'false',
			errorText: 'Database busy, try again.'
		});

		// Retry via keyboard Enter -> succeeds, unmounts card 101 + ModalDialog, and restores fallback focus to card 102
		await session.pressKey('Enter');
		const markReadAfterRetry = await session.evaluate<
			Promise<{ activeId: string; dialogOpen: boolean }>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			window.__resolveFormAction({
				type: 'success',
				status: 200,
				data: { message: 'Marked Read.' }
			});
			await new Promise((r) => setTimeout(r, 20));
			return {
				activeId: document.activeElement?.id ?? '',
				dialogOpen: Boolean(document.querySelector('dialog'))
			};
		})()`);

		expect(markReadAfterRetry).toEqual({
			activeId: 'open-mark-read-102',
			dialogOpen: false
		});

		// 2. Open Librarr ModalDialog from card 102, test bulk Add partial failure + retry of ONLY remaining match
		await session.evaluate(`document.getElementById('open-librarr-102').focus()`);
		await session.pressKey('Enter');
		await session.evaluate(`document.getElementById('librarr-bulk-add').focus()`);

		// Press Enter twice -> second press ignored while librarrBulkAdding is true
		await session.pressKey('Enter');
		await session.pressKey('Enter');

		const librarrPartialFailure = await session.evaluate<
			Promise<{
				inFlightActiveId: string;
				afterFailActiveId: string;
				afterFailAriaDisabled: string | null;
				errorText: string;
				dialogOut: string;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			const inFlightActiveId = document.activeElement?.id ?? '';
			// Match A succeeds, Match B fails
			window.__resolveLibrarrItem(true);
			await new Promise((r) => setTimeout(r, 10));
			window.__resolveLibrarrItem(false);
			await new Promise((r) => setTimeout(r, 20));
			const bulkBtn = document.getElementById('librarr-bulk-add');
			return {
				inFlightActiveId,
				afterFailActiveId: document.activeElement?.id ?? '',
				afterFailAriaDisabled: bulkBtn.getAttribute('aria-disabled'),
				errorText: document.getElementById('librarr-error')?.textContent ?? '',
				dialogOut: document.getElementById('dialog-out').textContent ?? ''
			};
		})()`);

		expect(librarrPartialFailure.inFlightActiveId).toBe('librarr-bulk-add');
		expect(librarrPartialFailure.afterFailActiveId).toBe('librarr-bulk-add');
		expect(librarrPartialFailure.afterFailAriaDisabled).toBe('false');
		expect(librarrPartialFailure.errorText).toBe('1 match could not be added.');
		expect(librarrPartialFailure.dialogOut).toContain('|match-a,match-b:false|');

		// Retry via Enter -> sends ONLY match-b (not match-a again), closes ModalDialog, and restores focus to pre-captured opener!
		await session.pressKey('Enter');
		const librarrRetrySuccess = await session.evaluate<
			Promise<{ activeId: string; dialogOpen: boolean; dialogOut: string }>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			window.__resolveLibrarrItem(true);
			await new Promise((r) => setTimeout(r, 20));
			return {
				activeId: document.activeElement?.id ?? '',
				dialogOpen: Boolean(document.querySelector('dialog')),
				dialogOut: document.getElementById('dialog-out').textContent ?? ''
			};
		})()`);

		expect(librarrRetrySuccess.activeId).toBe('open-librarr-102');
		expect(librarrRetrySuccess.dialogOpen).toBe(false);
		expect(librarrRetrySuccess.dialogOut).toContain('|match-a,match-b,match-b:false|');
	});

	it('keeps shared PopoverDialog open and Sign out focused while logout is pending, blocks repeated Enter presses, and restores trigger focus on failure', async () => {
		await session.evaluate(`
			(() => {
				const trigger = document.querySelector('[data-popover-root] > button');
				trigger.focus();
			})()
		`);
		// Open PopoverDialog via keyboard Enter, then focus Sign out
		await session.pressKey('Enter');
		await session.evaluate(`
			(() => {
				const signOutBtn = document.querySelector('#test-profile-panel button[type="submit"]');
				signOutBtn.focus();
			})()
		`);

		// Press Enter twice while pending -> PopoverDialog stays open, Sign out keeps focus, duplicate submit cancelled
		await session.pressKey('Enter');
		await session.pressKey('Enter');

		const whileLogoutPending = await session.evaluate<
			Promise<{
				popoverOpen: boolean;
				signOutFocused: boolean;
				focusVisible: boolean;
				ariaDisabled: string | null;
				dialogOut: string;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			const signOutBtn = document.querySelector('#test-profile-panel button[type="submit"]');
			return {
				popoverOpen: !document.getElementById('test-profile-panel').hidden,
				signOutFocused: document.activeElement === signOutBtn,
				focusVisible: signOutBtn.matches(':focus-visible'),
				ariaDisabled: signOutBtn.getAttribute('aria-disabled'),
				dialogOut: document.getElementById('dialog-out').textContent ?? ''
			};
		})()`);

		expect(whileLogoutPending.popoverOpen).toBe(true);
		expect(whileLogoutPending.signOutFocused).toBe(true);
		expect(whileLogoutPending.focusVisible).toBe(true);
		expect(whileLogoutPending.ariaDisabled).toBe('true');
		expect(whileLogoutPending.dialogOut.endsWith('|1:true:')).toBe(true);

		// Fail logout -> PopoverDialog closes via close(true), restoring focus to Profile trigger, and recovers pending=false
		const afterLogoutFailure = await session.evaluate<
			Promise<{
				popoverOpen: boolean;
				triggerFocused: boolean;
				signOutAriaDisabled: string | null;
				dialogOut: string;
			}>
		>(`(async () => {
			window.__resolveFormAction({
				type: 'error',
				status: 500,
				error: { message: 'Session service unavailable.' }
			});
			await new Promise((r) => setTimeout(r, 20));
			const trigger = document.querySelector('[data-popover-root] > button');
			const signOutBtn = document.querySelector('#test-profile-panel button[type="submit"]');
			return {
				popoverOpen: !document.getElementById('test-profile-panel').hidden,
				triggerFocused: document.activeElement === trigger,
				signOutAriaDisabled: signOutBtn.getAttribute('aria-disabled'),
				dialogOut: document.getElementById('dialog-out').textContent ?? ''
			};
		})()`);

		expect(afterLogoutFailure.popoverOpen).toBe(false);
		expect(afterLogoutFailure.triggerFocused).toBe(true);
		expect(afterLogoutFailure.signOutAriaDisabled).toBe('false');
		expect(afterLogoutFailure.dialogOut.endsWith('|1:false:Session service unavailable.')).toBe(true);

		// Reopen via keyboard Enter on the already-focused Profile trigger and retry Sign out -> succeeds!
		await session.pressKey('Enter');
		await session.evaluate(`
			document.querySelector('#test-profile-panel button[type="submit"]').focus()
		`);
		await session.pressKey('Enter');
		const afterLogoutRetry = await session.evaluate<Promise<string>>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			window.__resolveFormAction({
				type: 'redirect',
				status: 303,
				location: '/login?manual=1'
			});
			await new Promise((r) => setTimeout(r, 20));
			return document.getElementById('dialog-out').textContent ?? '';
		})()`);

		expect(afterLogoutRetry.endsWith('|2:false:Session service unavailable.')).toBe(true);
	});

	it('keeps focus inside MarkReadModal on Clear date, keeps RemoveReadModal controls focusable via aria-disabled while pending, and falls back when date clear unmounts a filtered card', async () => {
		// 1. MarkReadModal Clear date focuses #mark-read-date and clears date validation errors instead of dropping to BODY
		await session.evaluate(`
			(() => {
				window.__openRealMarkRead();
				window.__flush();
				const input = document.getElementById('mark-read-date');
				input.value = '202605';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				document.querySelector('dialog[aria-labelledby="mark-read-title"] button[type="submit"]').click();
				window.__flush();
			})()
		`);

		const beforeClearMarkRead = await session.evaluate<{
			ariaInvalid: string | null;
			errorText: string;
			activeId: string;
		}>(`
			(() => {
				const input = document.getElementById('mark-read-date');
				return {
					ariaInvalid: input?.getAttribute('aria-invalid') ?? null,
					errorText: document.getElementById('mark-read-date-error')?.textContent?.trim() ?? '',
					activeId: document.activeElement?.id ?? ''
				};
			})()
		`);
		expect(beforeClearMarkRead.ariaInvalid).toBe('true');
		expect(beforeClearMarkRead.errorText).toContain('YYYY-MM-DD');
		expect(beforeClearMarkRead.activeId).toBe('mark-read-date');

		await session.evaluate(`
			(() => {
				const clearBtn = Array.from(
					document.querySelectorAll('dialog[aria-labelledby="mark-read-title"] button')
				).find((b) => b.textContent?.trim() === 'Clear date');
				clearBtn.focus();
			})()
		`);
		await session.pressKey('Enter');

		const afterClearMarkRead = await session.evaluate<{
			activeId: string;
			value: string;
			ariaInvalid: string | null;
			hasErrorAlert: boolean;
		}>(`
			(() => {
				window.__flush();
				const input = document.getElementById('mark-read-date');
				return {
					activeId: document.activeElement?.id ?? '',
					value: input?.value ?? '',
					ariaInvalid: input?.getAttribute('aria-invalid') ?? null,
					hasErrorAlert: Boolean(document.getElementById('mark-read-error'))
				};
			})()
		`);
		expect(afterClearMarkRead).toEqual({
			activeId: 'mark-read-date',
			value: '',
			ariaInvalid: null,
			hasErrorAlert: false
		});

		await session.evaluate(`
			(() => {
				window.__closeRealMarkRead();
				window.__flush();
			})()
		`);

		// 2. RemoveReadModal keeps focus and Tab cycle while pending=true without native disabled, blocking clicks and RadioGroup selection changes
		await session.evaluate(`
			(() => {
				window.__openRemoveRead(false);
				window.__flush();
				document.querySelector('#remove-read-dialog [data-remove-read-submit]').focus();
				window.__setRemoveReadPending(true);
				window.__flush();
			})()
		`);

		await session.pressKey('Enter');
		const confirmWhilePending = await session.evaluate<{
			confirmFocused: boolean;
			anyNativeDisabled: boolean;
			confirmAriaDisabled: string | null;
			closeAriaDisabled: string | null;
			radioAriaDisabled: (string | null)[];
			state: { targetStatus: string; confirmCalls: number; closeCalls: number };
		}>(`
			(() => {
				const dialog = document.getElementById('remove-read-dialog');
				const confirmBtn = dialog.querySelector('[data-remove-read-submit]');
				const radios = Array.from(dialog.querySelectorAll('[role="radio"]'));
				return {
					confirmFocused: document.activeElement === confirmBtn,
					anyNativeDisabled: dialog.querySelectorAll(':disabled').length > 0,
					confirmAriaDisabled: confirmBtn?.getAttribute('aria-disabled') ?? null,
					closeAriaDisabled: dialog.querySelector('[aria-label="Close Remove from read dialog"]')?.getAttribute('aria-disabled') ?? null,
					radioAriaDisabled: radios.map((r) => r.getAttribute('aria-disabled')),
					state: window.__getRemoveReadState()
				};
			})()
		`);
		expect(confirmWhilePending).toEqual({
			confirmFocused: true,
			anyNativeDisabled: false,
			confirmAriaDisabled: 'true',
			closeAriaDisabled: 'true',
			radioAriaDisabled: ['true', 'true'],
			state: { targetStatus: 'discover', confirmCalls: 0, closeCalls: 0 }
		});

		// ArrowRight on RadioGroup while pending moves roving focus without changing targetStatus (selectOnMove={!pending})
		await session.evaluate(`
			(() => {
				const activeRadio = document.querySelector('#remove-read-dialog [role="radio"][aria-checked="true"]');
				activeRadio.focus();
				activeRadio.dispatchEvent(
					new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true })
				);
				window.__flush();
			})()
		`);
		await session.pressKey(' ');
		const radioAfterPendingKeys = await session.evaluate<{
			focusedInsideDialog: boolean;
			state: { targetStatus: string; confirmCalls: number; closeCalls: number };
		}>(`
			(() => {
				const dialog = document.getElementById('remove-read-dialog');
				return {
					focusedInsideDialog: dialog.contains(document.activeElement),
					state: window.__getRemoveReadState()
				};
			})()
		`);
		expect(radioAfterPendingKeys.focusedInsideDialog).toBe(true);
		expect(radioAfterPendingKeys.state.targetStatus).toBe('discover');

		// Tab from confirm wraps cleanly inside #remove-read-dialog while pending
		await session.evaluate(
			`document.querySelector('#remove-read-dialog [data-remove-read-submit]').focus()`
		);
		await session.pressKey('Tab');
		const tabWrappedInsideRemoveModal = await session.evaluate<boolean>(`
			document.getElementById('remove-read-dialog').contains(document.activeElement)
		`);
		expect(tabWrappedInsideRemoveModal).toBe(true);

		await session.evaluate(`
			(() => {
				window.__closeRemoveRead();
				window.__flush();
			})()
		`);

		// 3. Clearing a date when filtered so the edited card unmounts moves focus to adjacent #read-date-${nextId} instead of BODY
		await session.evaluate(`
			(() => {
				window.__setDatedOnlyFilter(true);
				window.__flush();
				document.getElementById('clear-date-1').focus();
			})()
		`);
		await session.pressKey('Enter');
		const filteredUnmountFocus = await session.evaluate<
			Promise<{ inFlightActiveId: string; settledActiveId: string }>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			const inFlightActiveId = document.activeElement?.id ?? '';
			window.__resolveSave(200);
			await new Promise((r) => setTimeout(r, 20));
			const settledActiveId = document.activeElement?.id ?? '';
			window.__setDatedOnlyFilter(false);
			window.__flush();
			return { inFlightActiveId, settledActiveId };
		})()`);
		expect(filteredUnmountFocus).toEqual({
			inFlightActiveId: 'read-date-2',
			settledActiveId: 'read-date-2'
		});
	});
});

describe('+page.svelte and layout.css narrowed pending-focus guardrails', () => {
	it('avoids transient native disabled bindings on pending controls, preserves static disabled attributes, and avoids global .btn focus-ring overrides', () => {
		const pageSource = readFileSync(
			fileURLToPath(new URL('../routes/+page.svelte', import.meta.url)),
			'utf8'
		);
		const readerComponentSources = [
			'./components/reader/ReadingHistoryPanel.svelte',
			'./components/reader/SettingsView.svelte',
			'./components/reader/SourcesView.svelte',
			'./components/reader/MarkReadModal.svelte',
			'./components/reader/RemoveReadModal.svelte',
			'./components/reader/LibrarrModal.svelte'
		].map((path) =>
			readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')
		);
		const appSource = [pageSource, ...readerComponentSources].join('\n');
		const layoutCss = readFileSync(
			fileURLToPath(new URL('../routes/layout.css', import.meta.url)),
			'utf8'
		);

		const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
		const hasNativeDisabledExpr = (expr: string) =>
			new RegExp(`(?:^|[^-a-zA-Z0-9_])disabled=\\{\\s*${escapeRegExp(expr)}`).test(appSource);

		for (const transientExpr of [
			'decisionsLoading',
			'llmCatalogLoading',
			'pendingReadDateIds.has(item.id)',
			'isPending(undoBanner.key)',
			'isPending("shortlist-bulk")',
			'isPending(`import-${book.id}`)',
			'isPending(`save-${book.id}`)',
			'isPending(`pass-${book.id}`)',
			'isPending(`shortlist-read-${markReadBook.id}`)',
			'isPending("sync")',
			'isPending("toggle-default")',
			'isPending(`toggle-source-${source.id}`)',
			'isPending(`edit-source-${source.id}`)',
			'isPending(`source-filters-${source.id}`)',
			'isPending("source-schedule")',
			'isPending("source")',
			'isPending("opml-import")',
			'isPending("toggle-evidence-rotation")',
			'isPending("compact-storage")',
			'isPending("toggle-retention")',
			'isPending("create-backup")',
			'isPending("clear-nyt-key")',
			'isPending("clear-librarything-key")',
			'isPending("librarr")',
			'isPending("embeddings")',
			'isPending("rebuild-embeddings")',
			'isPending("google-books")',
			'isPending("llm-rerank")',
			'isPending("digest-settings")',
			'digestPreviewLoading',
			'isPending(`digest-test-${channel}`)',
			'isPending("digest-run")',
			'isPending(`digest-retry-${delivery.channel}`)',
			'librarrAddingKey !== null || librarrBulkAdding',
			'pending'
		]) {
			expect(hasNativeDisabledExpr(transientExpr), `${transientExpr} must use aria-disabled`).toBe(
				false
			);
		}

		// Static unavailable controls retain native disabled= attributes
		expect(hasNativeDisabledExpr('restoreFenced')).toBe(true);
		expect(hasNativeDisabledExpr('catalogAudit.active')).toBe(true);
		expect(hasNativeDisabledExpr('!isBookRestorable(book)')).toBe(true);
		expect(appSource).toContain('disabled={catalogAudit.active && catalogAudit.mode === "full"}');
		expect(appSource).toContain('disabled={!selectedCatalogProvider}');
		expect(appSource).toContain(
			'disabled={!canTestDigestChannel(digestSettings, digestDraft, channel)}'
		);
		expect(appSource).toContain('disabled={!canRunDigestNow(digestSettings, digestDraft)}');

		// layout.css keeps pending aria-disabled affordance without global .btn focus-ring restyling
		expect(layoutCss).toContain(":where(.btn, .btn-icon, [data-pending-trigger])[aria-disabled='true']");
		expect(layoutCss).not.toContain(
			':where(.btn, .btn-icon, [data-pending-trigger]):not(:disabled):focus-visible'
		);
	});
});
