import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import {
	captureReadHistoryDateFocus,
	reconcilePendingFocusAfterUpdate,
	reconcileReadHistoryDateFocus,
	type PendingFocusDocumentLike,
	type PendingFocusableElementLike
} from './pending-focus';
import { CdpBrowserSession, compileSvelteClientBundle } from './components/svelte-dom-test-harness';

function createMockElement(options: {
	tagName?: string;
	disabled?: boolean;
	isConnected?: boolean;
	open?: boolean;
	parentElement?: PendingFocusableElementLike['parentElement'];
	attrs?: Record<string, string>;
} = {}) {
	const attrs = new Map<string, string>(Object.entries(options.attrs ?? {}));
	if (options.disabled) attrs.set('disabled', '');
	const el: PendingFocusableElementLike & { open?: boolean } = {
		tagName: options.tagName ?? 'BUTTON',
		disabled: options.disabled ?? false,
		isConnected: options.isConnected ?? true,
		open: options.open,
		parentElement: options.parentElement ?? null,
		focus: vi.fn((_opts?: { preventScroll?: boolean }) => {
			currentDoc.activeElement = el;
		}),
		hasAttribute: (name: string) => attrs.has(name),
		getAttribute: (name: string) => attrs.get(name) ?? null,
		closest: () => null
	};
	return el;
}

let currentDoc: PendingFocusDocumentLike & {
	elements: Map<string, PendingFocusableElementLike>;
};

function setupMockDoc() {
	const body = { tagName: 'BODY' };
	const documentElement = { tagName: 'HTML' };
	const elements = new Map<string, PendingFocusableElementLike>();
	currentDoc = {
		activeElement: body,
		body,
		documentElement,
		elements,
		querySelector: (selector: string) => elements.get(selector) ?? null
	};
	return currentDoc;
}

describe('reconcilePendingFocusAfterUpdate', () => {
	it('restores submitter focus when focus dropped to document.body during SvelteKit update', () => {
		const doc = setupMockDoc();
		const submitter = createMockElement();
		doc.activeElement = doc.body;

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter,
			hadFocus: true
		});

		expect(submitter.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(submitter);
	});

	it('does not move focus if the user already focused another usable connected control in flight', () => {
		const doc = setupMockDoc();
		const submitter = createMockElement();
		const searchInput = createMockElement({ tagName: 'INPUT' });
		doc.activeElement = searchInput;

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter,
			hadFocus: true
		});

		expect(submitter.focus).not.toHaveBeenCalled();
		expect(doc.activeElement).toBe(searchInput);
	});

	it('focuses the parent <summary> when enhanceSourceEdit closes <details> on success, and keeps Save source on error', () => {
		const doc = setupMockDoc();
		const details = {
			tagName: 'DETAILS',
			open: false,
			parentElement: null
		};
		const summary = createMockElement({
			tagName: 'SUMMARY',
			parentElement: details
		});
		const form = {
			tagName: 'FORM',
			parentElement: details
		};
		const saveSourceBtn = createMockElement({
			tagName: 'BUTTON',
			parentElement: form
		});

		// Closed <details> on success -> Save source is inside closed details -> focuses <summary>
		doc.activeElement = saveSourceBtn;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: saveSourceBtn,
			hadFocus: true,
			fallback: () => summary
		});
		expect(summary.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(summary);

		// Open <details> on validation error -> Save source remains usable
		details.open = true;
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: saveSourceBtn,
			hadFocus: true,
			fallback: () => summary
		});
		expect(saveSourceBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(saveSourceBtn);

		// Unmounted zero-match confirm button falls back to persistent submitter in the same form
		const zeroMatchConfirmBtn = createMockElement({
			tagName: 'BUTTON',
			isConnected: false
		});
		const primarySubmitBtn = createMockElement({
			tagName: 'BUTTON',
			isConnected: true
		});
		doc.activeElement = doc.body;
		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: zeroMatchConfirmBtn,
			hadFocus: true,
			fallback: () => primarySubmitBtn
		});
		expect(primarySubmitBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(primarySubmitBtn);
	});

	it('focuses an enabled sibling audit button during incremental audit and falls back to #catalog-audit-settings on full audit lock', () => {
		const doc = setupMockDoc();
		const incrementalBtn = createMockElement({ disabled: true });
		const fullSweepBtn = createMockElement({ disabled: false });
		const auditSection = createMockElement({ tagName: 'SECTION' });

		doc.elements.set('#catalog-audit-settings button:not(:disabled)', fullSweepBtn);
		doc.elements.set('#catalog-audit-settings', auditSection);
		doc.activeElement = incrementalBtn;

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: incrementalBtn,
			hadFocus: true,
			fallback: ['#catalog-audit-settings button:not(:disabled)', '#catalog-audit-settings']
		});
		expect(fullSweepBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(fullSweepBtn);

		// Full sweep locks all buttons inside #catalog-audit-settings -> falls back to #catalog-audit-settings
		const lockedFullBtn = createMockElement({ disabled: true });
		doc.elements.delete('#catalog-audit-settings button:not(:disabled)');
		doc.activeElement = doc.body;

		reconcilePendingFocusAfterUpdate({
			doc,
			submitter: lockedFullBtn,
			hadFocus: true,
			fallback: ['#catalog-audit-settings button:not(:disabled)', '#catalog-audit-settings']
		});
		expect(auditSection.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(auditSection);
	});

	it('reconciles Read History date input and Save date focus when cards move', () => {
		const doc = setupMockDoc();
		const dateInput = createMockElement({ tagName: 'INPUT' });
		const saveBtn = createMockElement({ tagName: 'BUTTON' });
		doc.elements.set('#read-date-42', dateInput);
		doc.elements.set('[data-save-read-date="42"]', saveBtn);

		doc.activeElement = saveBtn;
		const captured = captureReadHistoryDateFocus(doc, 42);
		expect(captured).toBe('save');

		// Simulate DOM reorder dropping activeElement to body
		doc.activeElement = doc.body;
		reconcileReadHistoryDateFocus({
			doc,
			itemId: 42,
			targetKind: captured
		});
		expect(saveBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(saveBtn);
	});
});

describe('saveReadHistoryDate focus retention across sortReadingHistory in real Chromium DOM', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const pageStateSource = readFileSync(
			fileURLToPath(new URL('./page-state.ts', import.meta.url)),
			'utf8'
		);
		const pendingFocusSource = readFileSync(
			fileURLToPath(new URL('./pending-focus.ts', import.meta.url)),
			'utf8'
		);

		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/__virtual_history_entry.ts',
			files: {
				'src/lib/page-state.ts': pageStateSource,
				'src/lib/pending-focus.ts': pendingFocusSource,
				'src/lib/__virtual_HistoryDateHost.svelte': `
					<script lang="ts">
						import { tick } from 'svelte';
						import { sortReadingHistory, type ReadingHistoryItem } from './page-state';
						import {
							captureReadHistoryDateFocus,
							reconcileReadHistoryDateFocus
						} from './pending-focus';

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
						let nextStatus = $state(200);
						let blurToBodyCount = $state(0);

						const sortedItems = $derived(sortReadingHistory(readingHistory, 'recent', false));

						let resolver: (() => void) | null = null;
						(window as unknown as {
							__resolveSave: (status: number) => void;
						}).__resolveSave = (status: number) => {
							nextStatus = status;
							resolver?.();
						};

						async function saveReadHistoryDate(item: ReadingHistoryItem) {
							if (pendingReadDateIds.has(item.id)) return;
							const nextReadAt = (readDateDrafts[item.id] ?? item.read_at ?? '').trim() || null;
							const focusTargetKind = captureReadHistoryDateFocus(document, item.id);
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
										targetKind: focusTargetKind
									});
								});
							}
							try {
								await new Promise<void>((resolve) => {
									resolver = resolve;
								});
								if (nextStatus >= 400) {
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
										targetKind: focusTargetKind
									});
								}
							}
						}
					</script>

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
							</article>
						{/each}
					</div>
					<output id="order-out">{sortedItems.map((i) => i.id).join(',')}:{blurToBodyCount}</output>
				`,
				'src/lib/__virtual_history_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import HistoryDateHost from './__virtual_HistoryDateHost.svelte';

					mount(HistoryDateHost, { target: document.getElementById('app')! });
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

	it('keeps Save date and #read-date-${id} focused in flight and after 200 and 500 responses across chronological card reordering', async () => {
		// Initially sorted: 1 (2026-05-10), 2 (2025-01-15), 3 (undated)
		const initialOrder = await session.evaluate<string>(
			`document.getElementById('order-out').textContent ?? ''`
		);
		expect(initialOrder).toBe('1,2,3:0');

		// 1. Set undated book 3 to 2026-06-01 (moves from last to first!), focus Save date, click
		const inFlight200 = await session.evaluate<
			Promise<{
				activeId: string;
				ariaDisabled: string | null;
				ariaBusy: string | null;
				inputReadOnly: boolean;
				order: string;
			}>
		>(`(async () => {
			const input = document.getElementById('read-date-3');
			input.value = '2026-06-01';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const saveBtn = document.getElementById('save-date-3');
			saveBtn.focus();
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			return {
				activeId: document.activeElement?.id ?? '',
				ariaDisabled: saveBtn.getAttribute('aria-disabled'),
				ariaBusy: saveBtn.getAttribute('aria-busy'),
				inputReadOnly: input.readOnly,
				order: document.getElementById('order-out').textContent ?? ''
			};
		})()`);

		expect(inFlight200.activeId).toBe('save-date-3');
		expect(inFlight200.ariaDisabled).toBe('true');
		expect(inFlight200.ariaBusy).toBe('true');
		expect(inFlight200.inputReadOnly).toBe(true);
		expect(inFlight200.order.startsWith('3,1,2:')).toBe(true);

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

		expect(settled200.activeId).toBe('save-date-3');
		expect(settled200.ariaDisabled).toBe('false');
		expect(settled200.order).toBe('3,1,2:0');

		// 2. Focus #read-date-2 directly, change date to 2026-07-01 (moves 2 to top), then fail with 500 (rolls back to 3,1,2)
		const settled500 = await session.evaluate<
			Promise<{
				inFlightActiveId: string;
				inFlightOrder: string;
				settledActiveId: string;
				settledOrder: string;
				inputReadOnlyAfter: boolean;
			}>
		>(`(async () => {
			const input = document.getElementById('read-date-2');
			input.focus();
			input.value = '2026-07-01';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			// Trigger save while focus is on #read-date-2
			document.getElementById('save-date-2').click();
			await new Promise((r) => setTimeout(r, 20));
			const inFlightActiveId = document.activeElement?.id ?? '';
			const inFlightOrder = document.getElementById('order-out').textContent ?? '';
			window.__resolveSave(500);
			await new Promise((r) => setTimeout(r, 20));
			return {
				inFlightActiveId,
				inFlightOrder,
				settledActiveId: document.activeElement?.id ?? '',
				settledOrder: document.getElementById('order-out').textContent ?? '',
				inputReadOnlyAfter: input.readOnly
			};
		})()`);

		expect(settled500.inFlightActiveId).toBe('read-date-2');
		expect(settled500.inFlightOrder.startsWith('2,3,1:')).toBe(true);
		expect(settled500.settledActiveId).toBe('read-date-2');
		expect(settled500.settledOrder).toBe('3,1,2:0');
		expect(settled500.inputReadOnlyAfter).toBe(false);
	});
});

describe('+page.svelte persistent pending attribute guardrails', () => {
	it('avoids transient native disabled bindings on persistent pending controls while preserving static disabled attributes', () => {
		const pageSource = readFileSync(
			fileURLToPath(new URL('../routes/+page.svelte', import.meta.url)),
			'utf8'
		);

		// Persistent async flags must not drive native disabled= attributes (while aria-disabled= is expected)
		const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
		const hasNativeDisabledExpr = (expr: string) =>
			new RegExp(`(?:^|[^-a-zA-Z0-9_])disabled=\\{\\s*${escapeRegExp(expr)}`).test(pageSource);

		expect(hasNativeDisabledExpr('decisionsLoading')).toBe(false);
		expect(hasNativeDisabledExpr('llmCatalogLoading')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("sync")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("toggle-default")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending(`toggle-source-${source.id}`)')).toBe(false);
		expect(hasNativeDisabledExpr('isPending(`edit-source-${source.id}`)')).toBe(false);
		expect(hasNativeDisabledExpr('isPending(`source-filters-${source.id}`)')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("source-schedule")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("source")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("opml-import")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("toggle-evidence-rotation")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("compact-storage")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("toggle-retention")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("create-backup")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("librarr")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("embeddings")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("rebuild-embeddings")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("google-books")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("llm-rerank")')).toBe(false);
		expect(hasNativeDisabledExpr('isPending("digest-settings")')).toBe(false);
		expect(hasNativeDisabledExpr('librarrAddingKey !== null || librarrBulkAdding')).toBe(false);

		// Static unavailable controls must retain native disabled= attributes
		expect(hasNativeDisabledExpr('restoreFenced')).toBe(true);
		expect(hasNativeDisabledExpr('catalogAudit.active')).toBe(true);
		expect(pageSource).toContain('disabled={catalogAudit.active && catalogAudit.mode === "full"}');
		expect(pageSource).toContain('disabled={!selectedCatalogProvider}');
		expect(pageSource).toContain('disabled={!canTestDigestChannel(digestSettings, digestDraft, channel)}');
		expect(pageSource).toContain('disabled={!canRunDigestNow(digestSettings, digestDraft)}');
	});
});
