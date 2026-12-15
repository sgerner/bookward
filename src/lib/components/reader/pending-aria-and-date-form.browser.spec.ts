import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, compileSvelteClientBundle } from '../svelte-dom-test-harness';

describe('LibrarrModal waitlist sibling Add ARIA states and ReadingHistoryPanel inline date form in Chromium AXTree', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_reader_pending_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_ReaderPendingHost.svelte': `
					<script lang="ts">
						import LibrarrModal from './LibrarrModal.svelte';
						import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';
						import { getOrCreateReadingHistoryCacheEntry } from './shared-rating-session.js';

						let librarrOpen = $state(true);
						let searchTrigger = $state(1);
						const initialCacheKey = {};
						let cacheKey = $state.raw<object>(initialCacheKey);
						const sessionKey = {};
						let panelMounted = $state(true);
						const book = { id: 77, title: 'Piranesi', author: 'Susanna Clarke' };

						let lastError = $state('');
						let lastSuccess = $state('');
						let announcements = $state<Array<{ type: 'success' | 'error'; msg: string }>>([]);
						(window as unknown as Record<string, unknown>).__getAnnouncements = () => ({
							lastError,
							lastSuccess,
							announcements: announcements.map((entry) => ({
								type: entry.type,
								msg: entry.msg,
							})),
						});
						(window as unknown as Record<string, unknown>).__panelControls = {
							getInitialCacheKey: () => initialCacheKey,
							getCurrentCacheKey: () => cacheKey,
							switchCacheKey: () => {
								const nextKey = {};
								cacheKey = nextKey;
								return nextKey;
							},
							setPanelMounted: (mounted: boolean) => {
								panelMounted = mounted;
							},
							getCachedItems: (key: object) => getOrCreateReadingHistoryCacheEntry(key).items,
							clearAnnouncements: () => {
								lastError = '';
								lastSuccess = '';
								announcements = [];
							},
						};
					</script>

					<main>
						{#if panelMounted}
							<ReadingHistoryPanel
								{cacheKey}
								{sessionKey}
								isOpen={true}
								serverHistory={[]}
								decisionsSearch=""
								browserTimeZone="UTC"
								profileHeaders={{}}
								announceActionSuccess={(msg) => {
									lastSuccess = msg;
									announcements = [...announcements, { type: 'success', msg }];
								}}
								announceActionError={(msg) => {
									lastError = msg;
									announcements = [...announcements, { type: 'error', msg }];
								}}
							/>
						{/if}

						<LibrarrModal
							bind:open={librarrOpen}
							{book}
							{searchTrigger}
							configuredMediaType="ebook"
							profileHeaders={{}}
							getRunId={() => 'run-77'}
							recordBookEvent={() => {}}
							announceActionSuccess={(msg) => {
								lastSuccess = msg;
							}}
							motionDuration={() => 0}
							motionDelay={() => 0}
							onClose={() => {
								librarrOpen = false;
							}}
						/>
					</main>
				`,
				'src/lib/components/reader/__virtual_reader_pending_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import Host from './__virtual_ReaderPendingHost.svelte';

					const putRequests: Array<{ url: string; body: unknown }> = [];
					const downloadRequests: Array<{ url: string; body: unknown }> = [];
					const pendingPuts: Array<(ok: boolean) => void> = [];
					let historyFetchCount = 0;

					(window as unknown as Record<string, unknown>).__readerHarness = {
						getPutRequests: () => putRequests,
						getDownloadRequests: () => downloadRequests,
						getPendingPutCount: () => pendingPuts.length,
						resolvePut: (ok = true, index = 0) => {
							const resolver = pendingPuts.splice(index, 1)[0];
							resolver?.(ok);
						},
					};

					window.fetch = async (input, init) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						const method = (init?.method ?? 'GET').toUpperCase();

						if (url.includes('/api/librarr/search/stream')) {
							return new Response('', { status: 404 });
						}
						if (url.includes('/api/librarr/search')) {
							return new Response(
								JSON.stringify({
									results: [
										{
											id: 'hc-1',
											title: 'Piranesi (Deluxe Edition)',
											author: 'Susanna Clarke',
											format: 'ebook',
											score: 96,
										},
										{
											id: 'hc-2',
											title: 'Piranesi (Standard Edition)',
											author: 'Susanna Clarke',
											format: 'ebook',
											score: 92,
										},
									],
								}),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						if (url.includes('/api/librarr/download')) {
							downloadRequests.push({
								url,
								body: init?.body ? JSON.parse(String(init.body)) : null,
							});
							return new Response(JSON.stringify({ candidate: { id: 77, status: 'imported' } }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.includes('/api/reading-history/scores')) {
							return new Response(
								JSON.stringify({
									scores: [{ id: 4, algorithm_score: 91.2, algorithm_explanation: [], metadata_confidence: null }],
								}),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						if (url.includes('/api/reading-history/') && method === 'PUT') {
							const parsedBody = init?.body ? JSON.parse(String(init.body)) : null;
							putRequests.push({ url, body: parsedBody });
							const ok = await new Promise<boolean>((r) => {
								pendingPuts.push(r);
							});
							if (!ok) {
								const message =
									parsedBody && 'review' in parsedBody ? 'Review save failed.' : 'Date save failed.';
								return new Response(JSON.stringify({ message }), {
									status: 500,
									headers: { 'content-type': 'application/json' },
								});
							}
							const itemPatch: Record<string, unknown> = { id: 4, source: 'manual' };
							if (parsedBody && 'read_at' in parsedBody) {
								itemPatch.read_at = parsedBody.read_at ?? null;
							}
							if (parsedBody && 'review' in parsedBody) {
								itemPatch.review = parsedBody.review ?? '';
							}
							if (url.includes('/completions/')) {
								const completion = {
									id: 401,
									read_at: parsedBody?.read_at ?? null,
									rating: parsedBody?.rating ?? 5,
									review: parsedBody?.review ?? '',
									created_at: '2026-03-15T00:00:00Z',
								};
								itemPatch.completions = [completion];
								return new Response(
									JSON.stringify({
										item: itemPatch,
										completion,
										job_id: null,
									}),
									{ status: 200, headers: { 'content-type': 'application/json' } },
								);
							}
							return new Response(
								JSON.stringify({
									item: itemPatch,
								}),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						if (url.includes('/api/reading-history')) {
							historyFetchCount += 1;
							const isSecondProfile = historyFetchCount > 1;
							return new Response(
								JSON.stringify({
									items: [
										{
											id: 4,
											title: isSecondProfile ? 'The Dispossessed' : 'The Left Hand of Darkness',
											author: 'Ursula K. Le Guin',
											rating: 5,
											source: 'manual',
											read_at: '2026-03-15',
											review: isSecondProfile ? 'Profile B review' : '',
											created_at: '2026-03-15T00:00:00Z',
											algorithm_score: 91.2,
											algorithm_explanation: [],
											rank_score: null,
											completions: [
												{
													id: 401,
													read_at: '2026-03-15',
													rating: 5,
													review: isSecondProfile ? 'Profile B review' : '',
													created_at: '2026-03-15T00:00:00Z',
												},
											],
										},
									],
								}),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
					};

					mount(Host, { target: document.getElementById('app')! });
					(window as unknown as Record<string, unknown>).__flush = flushSync;
				`
			}
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	async function getAxNodeProps(selector: string): Promise<{
		role: string;
		disabled: boolean;
		busy: boolean;
		readonly: boolean;
	}> {
		const doc = (await session.send('DOM.getDocument', { depth: 0 })) as {
			root: { nodeId: number };
		};
		const queried = (await session.send('DOM.querySelector', {
			nodeId: doc.root.nodeId,
			selector
		})) as { nodeId: number };
		if (!queried.nodeId) throw new Error(`Selector not found: ${selector}`);
		const ax = (await session.send('Accessibility.getPartialAXTree', {
			nodeId: queried.nodeId,
			fetchRelatives: false
		})) as {
			nodes?: Array<{
				ignored?: boolean;
				role?: { value?: string };
				properties?: Array<{ name?: string; value?: { value?: unknown } }>;
			}>;
		};
		const node = (ax.nodes ?? []).find((n) => !n.ignored) ?? (ax.nodes ?? [])[0];
		const propBool = (name: string) =>
			Boolean(node?.properties?.find((p) => p.name === name)?.value?.value);
		return {
			role: String(node?.role?.value ?? ''),
			disabled: propBool('disabled'),
			busy: propBool('busy'),
			readonly: propBool('readonly')
		};
	}

	it('exposes aria-disabled="true" and aria-busy="false" (AX disabled: true) on both sibling Add buttons in LibrarrModal while waitlistPending is true', async () => {
		await session.evaluate(`
			(async () => {
				for (let i = 0; i < 50; i++) {
					if (document.querySelector('dialog[open] article button')) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				let resolveWaitlist = null;
				window.__resolveWaitlist = () =>
					resolveWaitlist?.({
						result: {
							type: 'success',
							status: 200,
							data: { message: 'Book added to the Librarr wishlist.' },
						},
						apply: async () => {},
					});
				window.__mockFormAction = () =>
					new Promise((resolve) => {
						resolveWaitlist = resolve;
					});

				const waitlistBtn = document.querySelector(
					'dialog[open] button[aria-label="Add ebook to waitlist: Piranesi by Susanna Clarke"]',
				);
				waitlistBtn.focus();
				waitlistBtn.click();
				window.__flush();
			})()
		`);

		const bulkSelector = 'dialog[open] button[aria-label*="high-confidence matches to Librarr"]';
		const firstResultAddSelector =
			'dialog[open] article button[aria-label="Add Piranesi (Deluxe Edition) to Librarr"]';
		const waitlistBtnSelector =
			'dialog[open] button[aria-label="Add ebook to waitlist: Piranesi by Susanna Clarke"]';

		const inFlightAttrs = await session.evaluate<{
			bulkAriaDisabled: string | null;
			bulkAriaBusy: string | null;
			itemAriaDisabled: string | null;
			itemAriaBusy: string | null;
			downloadCountAfterBlockedClicks: number;
		}>(`
			(async () => {
				const dialog = document.querySelector('dialog[open]');
				const bulkBtn = [...dialog.querySelectorAll('button[type="button"]')].find((b) =>
					(b.textContent ?? '').includes('Add high-confidence matches'),
				);
				const itemBtn = dialog.querySelector(
					'article button[aria-label="Add Piranesi (Deluxe Edition) to Librarr"]',
				);
				// Clicking both sibling Add buttons during waitlistPending must not dispatch downloads
				bulkBtn.click();
				itemBtn.click();
				await new Promise((r) => setTimeout(r, 15));
				const currentDialog = document.querySelector('dialog[open]');
				const currentBulkBtn = [...currentDialog.querySelectorAll('button[type="button"]')].find((b) =>
					(b.textContent ?? '').includes('Add high-confidence matches'),
				);
				const currentItemBtn = currentDialog.querySelector(
					'article button[aria-label="Add Piranesi (Deluxe Edition) to Librarr"]',
				);
				return {
					bulkAriaDisabled: currentBulkBtn.getAttribute('aria-disabled'),
					bulkAriaBusy: currentBulkBtn.getAttribute('aria-busy'),
					itemAriaDisabled: currentItemBtn.getAttribute('aria-disabled'),
					itemAriaBusy: currentItemBtn.getAttribute('aria-busy'),
					downloadCountAfterBlockedClicks: window.__readerHarness.getDownloadRequests().length,
				};
			})()
		`);
		expect(inFlightAttrs).toEqual({
			bulkAriaDisabled: 'true',
			bulkAriaBusy: 'false',
			itemAriaDisabled: 'true',
			itemAriaBusy: 'false',
			downloadCountAfterBlockedClicks: 0
		});

		expect(await getAxNodeProps(bulkSelector)).toEqual({
			role: 'button',
			disabled: true,
			busy: false,
			readonly: false
		});
		expect(await getAxNodeProps(firstResultAddSelector)).toEqual({
			role: 'button',
			disabled: true,
			busy: false,
			readonly: false
		});
		expect(await getAxNodeProps(waitlistBtnSelector)).toEqual({
			role: 'button',
			disabled: true,
			busy: true,
			readonly: false
		});

		// Resolve waitlist request and close modal so ReadingHistoryPanel below is interactive
		await session.evaluate(`
			(async () => {
				window.__resolveWaitlist();
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
			})()
		`);
		expect(await session.evaluate<boolean>(
			`document.querySelector('dialog[open]') === null`,
		)).toBe(true);
	});

	it('submits modified completion date via Enter with one PUT and exposes AX readonly: true and disabled: false while saving', async () => {
		await session.evaluate(`
			(async () => {
				for (let i = 0; i < 50; i++) {
					if (document.querySelector('[data-read-history-toggle="4"]')) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				document.querySelector('[data-read-history-toggle="4"]').click();
				await new Promise((r) => setTimeout(r, 20));
				document.querySelector('[data-edit-completion="401"]').click();
				await new Promise((r) => setTimeout(r, 20));
				document.getElementById('edit-completion-date-4-401').focus();
			})()
		`);

		// Modified draft: pressing Enter inside #edit-completion-date-4-401 dispatches one PUT and exposes readonly + busy
		await session.evaluate(`
			(() => {
				const input = document.getElementById('edit-completion-date-4-401');
				input.value = '2026-04-20';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				input.focus();
			})()
		`);
		await session.pressKey('Enter');
		// Repeat Enter while pending must not dispatch a duplicate PUT
		await session.pressKey('Enter');

		const inFlightDateState = await session.evaluate<{
			puts: Array<{ url: string; body: unknown }>;
			ariaDisabledAttr: string | null;
			ariaBusyAttr: string | null;
			readOnlyProp: boolean;
			saveBtnType: string | null;
			cancelBtnType: string | null;
			activeId: string;
		}>(`
			(async () => {
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const input = document.getElementById('edit-completion-date-4-401');
				const saveBtn = document.querySelector('[data-save-edit-completion="401"]');
				const cancelBtn = document.querySelector('[data-cancel-edit-completion="401"]');
				return {
					puts: window.__readerHarness.getPutRequests(),
					ariaDisabledAttr: input.getAttribute('aria-disabled'),
					ariaBusyAttr: input.getAttribute('aria-busy'),
					readOnlyProp: input.readOnly,
					saveBtnType: saveBtn?.getAttribute('type') ?? null,
					cancelBtnType: cancelBtn?.getAttribute('type') ?? null,
					activeId: document.activeElement?.id ?? '',
				};
			})()
		`);

		expect(inFlightDateState).toEqual({
			puts: [{
				url: '/api/reading-history/4/completions/401',
				body: { read_at: '2026-04-20', rating: 5, review: '', timezone: 'UTC' }
			}],
			ariaDisabledAttr: null,
			ariaBusyAttr: 'true',
			readOnlyProp: true,
			saveBtnType: 'submit',
			cancelBtnType: 'button',
			activeId: 'edit-completion-date-4-401'
		});

		expect(await getAxNodeProps('#edit-completion-date-4-401')).toEqual({
			role: 'textbox',
			disabled: false,
			busy: true,
			readonly: true
		});

		await session.evaluate(`
			(async () => {
				window.__readerHarness.resolvePut(true);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();
			})()
		`);

		const afterSettleText = await session.evaluate<string>(
			`document.getElementById('read-history-panel-4')?.textContent ?? ''`
		);
		expect(afterSettleText).toContain('2026-04-20');
	});

	it('recovers focus to #read-review-${id} when Save review or Clear disables, handles validation and manual Tab, and isolates stale responses across cacheKey switches and unmount', async () => {
		// Open Reading details so the personal review form is visible
		await session.evaluate(`
			(async () => {
				const summary = document.querySelector('article details > summary');
				summary.click();
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
			})()
		`);

		// 1. Synchronous clear of an unsaved draft from Clear button moves focus to #read-review-4
		const afterUnsavedClear = await session.evaluate<{
			activeId: string;
			clearDisabled: boolean;
			value: string;
		}>(`
			(async () => {
				const textarea = document.getElementById('read-review-4');
				textarea.value = 'Unsaved draft note';
				textarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				const clearBtn = document.querySelector('[data-clear-read-review="4"]');
				clearBtn.focus();
				clearBtn.click();
				await new Promise((r) => setTimeout(r, 25));
				window.__flush();
				return {
					activeId: document.activeElement?.id ?? '',
					clearDisabled: clearBtn.disabled,
					value: textarea.value,
				};
			})()
		`);
		expect(afterUnsavedClear).toEqual({
			activeId: 'read-review-4',
			clearDisabled: true,
			value: ''
		});

		// 2. Length validation error moves focus to #read-review-4 with aria-invalid="true"
		const afterValidationError = await session.evaluate<{
			activeId: string;
			ariaInvalid: string | null;
		}>(`
			(async () => {
				const textarea = document.getElementById('read-review-4');
				textarea.value = 'a'.repeat(10001);
				textarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				const saveBtn = document.querySelector('[data-save-read-review="4"]');
				saveBtn.focus();
				saveBtn.click();
				await new Promise((r) => setTimeout(r, 25));
				window.__flush();
				return {
					activeId: document.activeElement?.id ?? '',
					ariaInvalid: textarea.getAttribute('aria-invalid'),
				};
			})()
		`);
		expect(afterValidationError).toEqual({
			activeId: 'read-review-4',
			ariaInvalid: 'true'
		});

		// 3. Saving review from Save review button moves focus to #read-review-4 when Save review disables
		const afterSaveFocus = await session.evaluate<{
			activeId: string;
			saveDisabled: boolean;
			value: string;
		}>(`
			(async () => {
				const textarea = document.getElementById('read-review-4');
				textarea.value = 'Brilliant winter worldbuilding.';
				textarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				const saveBtn = document.querySelector('[data-save-read-review="4"]');
				saveBtn.focus();
				saveBtn.click();
				await new Promise((r) => setTimeout(r, 20));
				window.__readerHarness.resolvePut(true);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();
				return {
					activeId: document.activeElement?.id ?? '',
					saveDisabled: saveBtn.disabled,
					value: textarea.value,
				};
			})()
		`);
		expect(afterSaveFocus).toEqual({
			activeId: 'read-review-4',
			saveDisabled: true,
			value: 'Brilliant winter worldbuilding.'
		});

		// 4. Clearing a saved review from Clear button moves focus to #read-review-4 when Clear disables
		const afterClearFocus = await session.evaluate<{
			activeId: string;
			clearDisabled: boolean;
			value: string;
		}>(`
			(async () => {
				const clearBtn = document.querySelector('[data-clear-read-review="4"]');
				clearBtn.focus();
				clearBtn.click();
				await new Promise((r) => setTimeout(r, 20));
				window.__readerHarness.resolvePut(true);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();
				const textarea = document.getElementById('read-review-4');
				return {
					activeId: document.activeElement?.id ?? '',
					clearDisabled: clearBtn.disabled,
					value: textarea.value,
				};
			})()
		`);
		expect(afterClearFocus).toEqual({
			activeId: 'read-review-4',
			clearDisabled: true,
			value: ''
		});

		// 5. Manual Tab to another focusable control while review save is in flight is respected
		const afterManualMove = await session.evaluate<{
			activeId: string;
		}>(`
			(async () => {
				const textarea = document.getElementById('read-review-4');
				textarea.value = 'Manual tab test review';
				textarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				const saveBtn = document.querySelector('[data-save-read-review="4"]');
				saveBtn.focus();
				saveBtn.click();
				await new Promise((r) => setTimeout(r, 20));
				// User manually moves focus to Read history toggle while request is in flight
				const toggle = document.querySelector('[data-read-history-toggle="4"]');
				toggle.focus();
				window.__readerHarness.resolvePut(true);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();
				return {
					activeId: document.activeElement?.getAttribute('data-read-history-toggle') ?? '',
				};
			})()
		`);
		expect(afterManualMove).toEqual({
			activeId: '4'
		});

		// 6. Stale response after cacheKey switch ignores new profile state, announcements, and pendingReadReviewIds
		const afterProfileSwitch = await session.evaluate<{
			newProfileReview: string;
			newProfileStillBusy: string | null;
			announcementsCount: number;
			oldProfileCachedReview: string;
			newProfileCachedReview: string;
		}>(`
			(async () => {
				const oldKey = window.__panelControls.getInitialCacheKey();
				const textarea = document.getElementById('read-review-4');
				textarea.value = 'Stale Profile A review';
				textarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				const saveBtn = document.querySelector('[data-save-read-review="4"]');
				saveBtn.focus();
				saveBtn.click();
				await new Promise((r) => setTimeout(r, 20));

				// Switch profile (new cacheKey) while Profile A's PUT is still in flight
				window.__panelControls.clearAnnouncements();
				const newKey = window.__panelControls.switchCacheKey();
				window.__flush();
				for (let i = 0; i < 50; i++) {
					if ((document.querySelector('article h2')?.textContent ?? '') === 'The Dispossessed') break;
					await new Promise((r) => setTimeout(r, 15));
				}

				// Expand details on Profile B and start a review save for the SAME item.id = 4
				document.querySelector('article details > summary').click();
				window.__flush();
				const profileBTextarea = document.getElementById('read-review-4');
				profileBTextarea.value = 'Profile B pending edit';
				profileBTextarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				document.querySelector('[data-save-read-review="4"]').click();
				await new Promise((r) => setTimeout(r, 20));

				// Resolve the STALE Profile A PUT (index 0) while Profile B's PUT (index 1) is still pending
				window.__readerHarness.resolvePut(true, 0);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();

				const result = {
					newProfileReview: document.getElementById('read-review-4').value,
					newProfileStillBusy: document.getElementById('read-review-4').getAttribute('aria-busy'),
					announcementsCount: window.__getAnnouncements().announcements.length,
					oldProfileCachedReview: window.__panelControls.getCachedItems(oldKey)[0]?.review ?? '',
					newProfileCachedReview: window.__panelControls.getCachedItems(newKey)[0]?.review ?? '',
				};

				// Now unmount panel while Profile B's PUT is still in flight, then resolve Profile B's PUT
				window.__panelControls.setPanelMounted(false);
				window.__flush();
				window.__readerHarness.resolvePut(true, 0);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();
				return result;
			})()
		`);
		expect(afterProfileSwitch).toEqual({
			newProfileReview: 'Profile B pending edit',
			newProfileStillBusy: 'true',
			announcementsCount: 0,
			oldProfileCachedReview: 'Stale Profile A review',
			newProfileCachedReview: 'Profile B review'
		});

		// 7. After unmount, resolving Profile B's in-flight PUT patches Profile B's cache entry and announces success
		const afterUnmount = await session.evaluate<{
			announcements: Array<{ type: 'success' | 'error'; msg: string }>;
			newProfileCachedReview: string;
		}>(`
			(() => {
				const newKey = window.__panelControls.getCurrentCacheKey();
				return {
					announcements: window.__getAnnouncements().announcements,
					newProfileCachedReview: window.__panelControls.getCachedItems(newKey)[0]?.review ?? '',
				};
			})()
		`);
		expect(afterUnmount).toEqual({
			announcements: [{ type: 'success', msg: 'Saved personal review for The Dispossessed.' }],
			newProfileCachedReview: 'Profile B pending edit'
		});

		// 8. Unmount-then-reject announces error, preserves draft, and displays inline alert on remount
		const afterUnmountReject = await session.evaluate<{
			announcements: Array<{ type: 'success' | 'error'; msg: string }>;
			cachedReviewAfterReject: string;
			remountedValue: string;
			remountedAriaInvalid: string | null;
			remountedAlertText: string;
			remountedAriaBusy: string | null;
		}>(`
			(async () => {
				const currentKey = window.__panelControls.getCurrentCacheKey();
				window.__panelControls.setPanelMounted(true);
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				document.querySelector('article details > summary').click();
				window.__flush();

				const textarea = document.getElementById('read-review-4');
				textarea.value = 'Draft that fails while unmounted';
				textarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();

				window.__panelControls.clearAnnouncements();
				document.querySelector('[data-save-read-review="4"]').click();
				await new Promise((r) => setTimeout(r, 20));

				window.__panelControls.setPanelMounted(false);
				window.__flush();

				window.__readerHarness.resolvePut(false, 0);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();

				const announcements = window.__getAnnouncements().announcements;
				const cachedReviewAfterReject = window.__panelControls.getCachedItems(currentKey)[0]?.review ?? '';

				window.__panelControls.setPanelMounted(true);
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				document.querySelector('article details > summary').click();
				window.__flush();

				const remountedTextarea = document.getElementById('read-review-4');
				const alertEl = document.querySelector('[data-read-review-field="4"] [role="alert"]');
				return {
					announcements,
					cachedReviewAfterReject,
					remountedValue: remountedTextarea.value,
					remountedAriaInvalid: remountedTextarea.getAttribute('aria-invalid'),
					remountedAlertText: (alertEl?.textContent ?? '').trim(),
					remountedAriaBusy: remountedTextarea.getAttribute('aria-busy'),
				};
			})()
		`);
		expect(afterUnmountReject).toEqual({
			announcements: [{ type: 'error', msg: 'Review save failed.' }],
			cachedReviewAfterReject: 'Profile B pending edit',
			remountedValue: 'Draft that fails while unmounted',
			remountedAriaInvalid: 'true',
			remountedAlertText: 'Review save failed.',
			remountedAriaBusy: 'false',
		});

		// 9. Unmount -> remount while in flight -> resolve -> unmount keeps committed review in cache (no revert)
		const afterRemountResolveUnmount = await session.evaluate<{
			inFlightRemountedValue: string;
			inFlightRemountedBusy: string | null;
			settledValue: string;
			settledBusy: string | null;
			announcements: Array<{ type: 'success' | 'error'; msg: string }>;
			cachedReviewAfterSecondUnmount: string;
		}>(`
			(async () => {
				const currentKey = window.__panelControls.getCurrentCacheKey();
				const textarea = document.getElementById('read-review-4');
				textarea.value = 'Committed while remounted';
				textarea.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();

				window.__panelControls.clearAnnouncements();
				document.querySelector('[data-save-read-review="4"]').click();
				await new Promise((r) => setTimeout(r, 20));

				window.__panelControls.setPanelMounted(false);
				window.__flush();
				window.__panelControls.setPanelMounted(true);
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				document.querySelector('article details > summary').click();
				window.__flush();

				const inFlightTextarea = document.getElementById('read-review-4');
				const inFlightRemountedValue = inFlightTextarea.value;
				const inFlightRemountedBusy = inFlightTextarea.getAttribute('aria-busy');

				window.__readerHarness.resolvePut(true, 0);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();

				const settledTextarea = document.getElementById('read-review-4');
				const settledValue = settledTextarea.value;
				const settledBusy = settledTextarea.getAttribute('aria-busy');
				const announcements = window.__getAnnouncements().announcements;

				window.__panelControls.setPanelMounted(false);
				window.__flush();

				return {
					inFlightRemountedValue,
					inFlightRemountedBusy,
					settledValue,
					settledBusy,
					announcements,
					cachedReviewAfterSecondUnmount: window.__panelControls.getCachedItems(currentKey)[0]?.review ?? '',
				};
			})()
		`);
		expect(afterRemountResolveUnmount).toEqual({
			inFlightRemountedValue: 'Committed while remounted',
			inFlightRemountedBusy: 'true',
			settledValue: 'Committed while remounted',
			settledBusy: 'false',
			announcements: [{ type: 'success', msg: 'Saved personal review for The Dispossessed.' }],
			cachedReviewAfterSecondUnmount: 'Committed while remounted',
		});

		// 10. Clearing a saved review and switching tabs before completion preserves the empty draft on remount
		const afterClearTabSwitch = await session.evaluate<{
			inFlightRemountedValue: string;
			inFlightRemountedBusy: string | null;
			settledValue: string;
			settledBusy: string | null;
			cachedReviewAfterClear: string;
			announcements: Array<{ type: 'success' | 'error'; msg: string }>;
		}>(`
			(async () => {
				const currentKey = window.__panelControls.getCurrentCacheKey();
				window.__panelControls.setPanelMounted(true);
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				document.querySelector('article details > summary').click();
				window.__flush();

				window.__panelControls.clearAnnouncements();
				document.querySelector('[data-clear-read-review="4"]').click();
				await new Promise((r) => setTimeout(r, 20));

				window.__panelControls.setPanelMounted(false);
				window.__flush();
				window.__panelControls.setPanelMounted(true);
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				document.querySelector('article details > summary').click();
				window.__flush();

				const inFlightTextarea = document.getElementById('read-review-4');
				const inFlightRemountedValue = inFlightTextarea.value;
				const inFlightRemountedBusy = inFlightTextarea.getAttribute('aria-busy');

				window.__readerHarness.resolvePut(true, 0);
				await new Promise((r) => setTimeout(r, 30));
				window.__flush();

				const settledTextarea = document.getElementById('read-review-4');
				return {
					inFlightRemountedValue,
					inFlightRemountedBusy,
					settledValue: settledTextarea.value,
					settledBusy: settledTextarea.getAttribute('aria-busy'),
					cachedReviewAfterClear: window.__panelControls.getCachedItems(currentKey)[0]?.review ?? '',
					announcements: window.__getAnnouncements().announcements,
				};
			})()
		`);
		expect(afterClearTabSwitch).toEqual({
			inFlightRemountedValue: '',
			inFlightRemountedBusy: 'true',
			settledValue: '',
			settledBusy: 'false',
			cachedReviewAfterClear: '',
			announcements: [{ type: 'success', msg: 'Cleared personal review for The Dispossessed.' }],
		});
	});
});
