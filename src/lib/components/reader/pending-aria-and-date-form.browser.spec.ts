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

						let librarrOpen = $state(true);
						let searchTrigger = $state(1);
						const cacheKey = {};
						const sessionKey = {};
						const book = { id: 77, title: 'Piranesi', author: 'Susanna Clarke' };

						let lastError = $state('');
						let lastSuccess = $state('');
						(window as unknown as Record<string, unknown>).__getAnnouncements = () => ({
							lastError,
							lastSuccess,
						});
					</script>

					<main>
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
							}}
							announceActionError={(msg) => {
								lastError = msg;
							}}
						/>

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
					let resolvePut: ((ok: boolean) => void) | null = null;

					(window as unknown as Record<string, unknown>).__readerHarness = {
						getPutRequests: () => putRequests,
						getDownloadRequests: () => downloadRequests,
						resolvePut: (ok = true) => resolvePut?.(ok),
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
								JSON.stringify({ scores: [{ id: 4, algorithm_score: 91.2 }] }),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						if (url.includes('/api/reading-history/') && method === 'PUT') {
							const parsedBody = init?.body ? JSON.parse(String(init.body)) : null;
							putRequests.push({ url, body: parsedBody });
							const ok = await new Promise<boolean>((r) => {
								resolvePut = r;
							});
							if (!ok) {
								return new Response(JSON.stringify({ message: 'Date save failed.' }), {
									status: 500,
									headers: { 'content-type': 'application/json' },
								});
							}
							return new Response(
								JSON.stringify({
									item: { id: 4, read_at: parsedBody?.read_at ?? null, source: 'manual' },
								}),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						if (url.includes('/api/reading-history')) {
							return new Response(
								JSON.stringify({
									items: [
										{
											id: 4,
											title: 'The Left Hand of Darkness',
											author: 'Ursula K. Le Guin',
											rating: 5,
											source: 'manual',
											read_at: '2026-03-15',
											created_at: '2026-03-15T00:00:00Z',
											algorithm_score: 91.2,
											algorithm_explanation: [],
											rank_score: null,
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

		const bulkSelector =
			'dialog[open] button[aria-disabled][onclick], dialog[open] .preset-tonal-primary button[type="button"]';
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
				bulkBtn.setAttribute('data-test-bulk-add', '1');
				// Clicking both sibling Add buttons during waitlistPending must not dispatch downloads
				bulkBtn.click();
				itemBtn.click();
				await new Promise((r) => setTimeout(r, 15));
				return {
					bulkAriaDisabled: bulkBtn.getAttribute('aria-disabled'),
					bulkAriaBusy: bulkBtn.getAttribute('aria-busy'),
					itemAriaDisabled: itemBtn.getAttribute('aria-disabled'),
					itemAriaBusy: itemBtn.getAttribute('aria-busy'),
					downloadCountAfterBlockedClicks: window.__readerHarness.getDownloadRequests().length,
				};
			})()
		`);
		void bulkSelector;

		expect(inFlightAttrs).toEqual({
			bulkAriaDisabled: 'true',
			bulkAriaBusy: 'false',
			itemAriaDisabled: 'true',
			itemAriaBusy: 'false',
			downloadCountAfterBlockedClicks: 0
		});

		expect(await getAxNodeProps('button[data-test-bulk-add="1"]')).toEqual({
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

		expect(await getAxNodeProps('button[data-test-bulk-add="1"]')).toEqual({
			role: 'button',
			disabled: false,
			busy: false,
			readonly: false
		});
		expect(await getAxNodeProps(firstResultAddSelector)).toEqual({
			role: 'button',
			disabled: false,
			busy: false,
			readonly: false
		});

		await session.evaluate(`
			(() => {
				document.querySelector('dialog[open] button[aria-label="Close Librarr search"]').click();
				window.__flush();
			})()
		`);
	});

	it('ignores Enter on unchanged #read-date-${id}, submits modified draft via Enter with one PUT, and exposes AX readonly: true and disabled: false while saving', async () => {
		await session.evaluate(`
			(async () => {
				for (let i = 0; i < 50; i++) {
					if (document.getElementById('read-date-4')) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				document.getElementById('read-date-4').focus();
			})()
		`);

		// 1. Unchanged input: pressing Enter dispatches zero PUT requests and never activates Clear date
		await session.pressKey('Enter');
		const unchangedCheck = await session.evaluate<{
			putCount: number;
			clearBtnPresent: boolean;
			inputValue: string;
			activeId: string;
		}>(`
			(async () => {
				await new Promise((r) => setTimeout(r, 25));
				const input = document.getElementById('read-date-4');
				return {
					putCount: window.__readerHarness.getPutRequests().length,
					clearBtnPresent: Boolean(document.querySelector('[data-clear-read-date="4"]')),
					inputValue: input.value,
					activeId: document.activeElement?.id ?? '',
				};
			})()
		`);
		expect(unchangedCheck).toEqual({
			putCount: 0,
			clearBtnPresent: true,
			inputValue: '2026-03-15',
			activeId: 'read-date-4'
		});

		// 2. Modified draft: pressing Enter inside #read-date-4 dispatches exactly one PUT and keeps focus
		await session.evaluate(`
			(() => {
				const input = document.getElementById('read-date-4');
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
			clearBtnType: string | null;
			activeId: string;
		}>(`
			(async () => {
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const input = document.getElementById('read-date-4');
				const saveBtn = document.querySelector('[data-save-read-date="4"]');
				const clearBtn = document.querySelector('[data-clear-read-date="4"]');
				return {
					puts: window.__readerHarness.getPutRequests(),
					ariaDisabledAttr: input.getAttribute('aria-disabled'),
					ariaBusyAttr: input.getAttribute('aria-busy'),
					readOnlyProp: input.readOnly,
					saveBtnType: saveBtn?.getAttribute('type') ?? null,
					clearBtnType: clearBtn?.getAttribute('type') ?? null,
					activeId: document.activeElement?.id ?? '',
				};
			})()
		`);

		expect(inFlightDateState).toEqual({
			puts: [{ url: '/api/reading-history/4', body: { read_at: '2026-04-20', timezone: 'UTC' } }],
			ariaDisabledAttr: null,
			ariaBusyAttr: 'true',
			readOnlyProp: true,
			saveBtnType: 'submit',
			clearBtnType: 'button',
			activeId: 'read-date-4'
		});

		expect(await getAxNodeProps('#read-date-4')).toEqual({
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

		expect(await getAxNodeProps('#read-date-4')).toEqual({
			role: 'textbox',
			disabled: false,
			busy: false,
			readonly: false
		});
		const afterSettleActiveId = await session.evaluate<string>(
			`document.activeElement?.id ?? ''`
		);
		expect(afterSettleActiveId).toBe('read-date-4');
	});
});
