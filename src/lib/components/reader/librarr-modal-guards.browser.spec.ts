import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, compileSvelteClientBundle } from '../svelte-dom-test-harness';

describe('LibrarrModal dismissal guards during active handoffs and post-close announceActionError routing', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_librarr_guards_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_LibrarrGuardsHost.svelte': `
					<script lang="ts">
						import LibrarrModal from './LibrarrModal.svelte';

						let open = $state(false);
						let searchTrigger = $state(0);
						const book = { id: 88, title: 'Piranesi', author: 'Susanna Clarke' };
						let closeCalls = $state(0);
						const successAnnouncements: string[] = [];
						const errorAnnouncements: string[] = [];

						function openModal() {
							searchTrigger += 1;
							open = true;
						}

						function forceCloseModal() {
							open = false;
						}

						Object.assign(window, {
							__guardsHost: {
								openModal,
								forceCloseModal,
								isOpen: () => open,
								getCloseCalls: () => closeCalls,
								getSuccessAnnouncements: () => [...successAnnouncements],
								getErrorAnnouncements: () => [...errorAnnouncements],
								resetCounts: () => {
									closeCalls = 0;
									successAnnouncements.length = 0;
									errorAnnouncements.length = 0;
								},
							},
						});
					</script>

					<main id="main-content">
						<button id="open-btn" type="button" onclick={openModal}>Open Librarr</button>
					</main>

					{#if open}
						<LibrarrModal
							{open}
							{book}
							{searchTrigger}
							configuredMediaType="ebook"
							profileHeaders={{ 'x-bookward-profile': 'profile-1' }}
							getRunId={() => 'run-88'}
							isModalOpen={() => open}
							recordBookEvent={() => {}}
							announceActionSuccess={(msg) => successAnnouncements.push(msg)}
							announceActionError={(msg) => errorAnnouncements.push(msg)}
							motionDuration={() => 0}
							motionDelay={() => 0}
							onClose={() => {
								closeCalls += 1;
								open = false;
							}}
						/>
					{/if}
				`,
				'src/lib/components/reader/__virtual_librarr_guards_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import Host from './__virtual_LibrarrGuardsHost.svelte';

					let downloadResolvers: Array<(resp: Response) => void> = [];

					Object.assign(window, {
						__downloads: {
							count: () => downloadResolvers.length,
							resolveNext: (status: number, body: Record<string, unknown>) => {
								const next = downloadResolvers.shift();
								next?.(
									new Response(JSON.stringify(body), {
										status,
										headers: { 'content-type': 'application/json' },
									}),
								);
							},
							clear: () => {
								downloadResolvers = [];
							},
						},
					});

					window.fetch = async (input, init) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						if (url.includes('/api/librarr/handoffs')) {
							return new Response(
								JSON.stringify({ candidate_id: 88, handoffs: [], result_identities: [] }),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						if (url.includes('/api/librarr/search/stream')) {
							return new Response('', { status: 404 });
						}
						if (url.includes('/api/librarr/search') && url.includes('mp3')) {
							return new Response(
								JSON.stringify({ results: [{ id: 'nzb-1', title: 'Susanna.Clarke.-.Piranesi.2020MP3-64' }] }),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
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
							Object.assign(window, { __lastDownloadBody: JSON.parse(String(init?.body)) });
							return await new Promise<Response>((resolve) => {
								downloadResolvers.push(resolve);
							});
						}
						return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
					};

					mount(Host, { target: document.getElementById('app')! });
					(window as unknown as Record<string, unknown>).__flush = flushSync;
				`,
			},
		});

		session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	async function openAndWaitForResults() {
		await session.evaluate(`
			(async () => {
				window.__guardsHost.resetCounts();
				window.__downloads.clear();
				window.__guardsHost.openModal();
				window.__flush();
				for (let i = 0; i < 60; i++) {
					if (document.querySelector('dialog[open] article button[data-librarr-result-action]')) break;
					await new Promise((r) => setTimeout(r, 15));
				}
			})()
		`);
	}

	async function attemptAllUserDismissals(): Promise<{
		closeAriaDisabled: string | null;
		stillOpenAfterButton: boolean;
		stillOpenAfterBackdrop: boolean;
		stillOpenAfterEscape: boolean;
		closeCalls: number;
	}> {
		return await session.evaluate(`
			(async () => {
				const dialog = document.querySelector('dialog[open]');
				const closeBtn = dialog.querySelector('button[aria-label="Close Librarr search"]');
				const closeAriaDisabled = closeBtn.getAttribute('aria-disabled');

				// 1. Click header close button
				closeBtn.click();
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				const stillOpenAfterButton = Boolean(document.querySelector('dialog[open]'));

				// 2. Click backdrop (outside dialog bounding rect, with detail: 1)
				const rect = dialog.getBoundingClientRect();
				dialog.dispatchEvent(
					new MouseEvent('click', {
						bubbles: true,
						cancelable: true,
						detail: 1,
						clientX: Math.max(0, rect.left - 10),
						clientY: Math.max(0, rect.top - 10),
					}),
				);
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				const stillOpenAfterBackdrop = Boolean(document.querySelector('dialog[open]'));

				// 3. Dispatch native dialog cancel event (Escape key)
				dialog.dispatchEvent(new Event('cancel', { cancelable: true }));
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
				const stillOpenAfterEscape = Boolean(document.querySelector('dialog[open]'));

				return {
					closeAriaDisabled,
					stillOpenAfterButton,
					stillOpenAfterBackdrop,
					stillOpenAfterEscape,
					closeCalls: window.__guardsHost.getCloseCalls(),
				};
			})()
		`);
	}

	it('blocks user dismissal while waitlistPending is active and still closes programmatically on success', async () => {
		await openAndWaitForResults();

		await session.evaluate(`
			(async () => {
				let resolveWaitlist = null;
				window.__resolveWaitlist = (payload) => resolveWaitlist?.(payload);
				window.__mockFormAction = () =>
					new Promise((resolve) => {
						resolveWaitlist = resolve;
					});

				const waitlistBtn = document.querySelector('dialog[open] button[data-librarr-waitlist-submit]');
				waitlistBtn.click();
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));
			})()
		`);

		const blocked = await attemptAllUserDismissals();
		expect(blocked).toEqual({
			closeAriaDisabled: 'true',
			stillOpenAfterButton: true,
			stillOpenAfterBackdrop: true,
			stillOpenAfterEscape: true,
			closeCalls: 0,
		});

		const afterSuccess = await session.evaluate<{
			open: boolean;
			closeCalls: number;
			successes: string[];
		}>(`
			(async () => {
				window.__resolveWaitlist({
					result: {
						type: 'success',
						status: 200,
						data: { message: 'Book added to the Librarr wishlist.' },
					},
					apply: async () => {},
				});
				for (let i = 0; i < 30; i++) {
					if (!window.__guardsHost.isOpen()) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				return {
					open: window.__guardsHost.isOpen(),
					closeCalls: window.__guardsHost.getCloseCalls(),
					successes: window.__guardsHost.getSuccessAnnouncements(),
				};
			})()
		`);

		expect(afterSuccess.open).toBe(false);
		expect(afterSuccess.closeCalls).toBe(1);
		expect(afterSuccess.successes).toContain('Book added to the Librarr wishlist.');
	});

	it('blocks user dismissal while single download is active and still closes programmatically on success', async () => {
		await openAndWaitForResults();

		await session.evaluate(`
			(async () => {
				const addBtn = document.querySelector(
					'dialog[open] article button[aria-label="Add Piranesi (Deluxe Edition) to Librarr"]',
				);
				addBtn.click();
				window.__flush();
				for (let i = 0; i < 30; i++) {
					if (window.__downloads.count() === 1) break;
					await new Promise((r) => setTimeout(r, 15));
				}
			})()
		`);

		const blocked = await attemptAllUserDismissals();
		expect(blocked).toEqual({
			closeAriaDisabled: 'true',
			stillOpenAfterButton: true,
			stillOpenAfterBackdrop: true,
			stillOpenAfterEscape: true,
			closeCalls: 0,
		});

		const afterSuccess = await session.evaluate<{
			open: boolean;
			closeCalls: number;
			successes: string[];
		}>(`
			(async () => {
				window.__downloads.resolveNext(200, { candidate: { id: 88, status: 'imported' } });
				for (let i = 0; i < 30; i++) {
					if (!window.__guardsHost.isOpen()) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				return {
					open: window.__guardsHost.isOpen(),
					closeCalls: window.__guardsHost.getCloseCalls(),
					successes: window.__guardsHost.getSuccessAnnouncements(),
				};
			})()
		`);

		expect(afterSuccess.open).toBe(false);
		expect(afterSuccess.closeCalls).toBe(1);
		expect(afterSuccess.successes).toContain('Piranesi (Deluxe Edition) added to Librarr.');
	});

	it('ties an author-first release found with a reworded search to the opened book', async () => {
		const body = await session.evaluate<{ candidate_id?: number }>(`(async () => {
			const waitFor = async (predicate, label) => {
				const deadline = Date.now() + 2000;
				while (Date.now() < deadline) {
					if (predicate()) return;
					await new Promise((r) => setTimeout(r, 10));
				}
				throw new Error('Timed out waiting for ' + label);
			};
			window.__downloads.clear();
			window.__guardsHost.openModal();
			await waitFor(() => document.querySelectorAll('dialog[open] article').length === 2, 'first results');
			const input = document.querySelector('#librarr-search-query');
			input.value = 'piranesi clarke mp3';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			input.closest('form').requestSubmit();
			await waitFor(() => document.querySelectorAll('dialog[open] article').length === 1, 'reworded results');
			document.querySelector('dialog[open] article button').click();
			await waitFor(() => window.__downloads.count() === 1, 'download request');
			window.__downloads.resolveNext(200, { ok: true, candidate: { id: 88, status: 'imported' } });
			await waitFor(() => !window.__guardsHost.isOpen(), 'modal close');
			window.__guardsHost.resetCounts();
			return window.__lastDownloadBody;
		})()`);
		expect(body).toMatchObject({ candidate_id: 88 });
	});

	it('blocks user dismissal while bulk download is active and still closes programmatically on success', async () => {
		await openAndWaitForResults();

		await session.evaluate(`
			(async () => {
				const bulkBtn = document.querySelector(
					'dialog[open] button[aria-label="Add high-confidence matches to Librarr"]',
				);
				bulkBtn.click();
				window.__flush();
				for (let i = 0; i < 30; i++) {
					if (window.__downloads.count() === 1) break;
					await new Promise((r) => setTimeout(r, 15));
				}
			})()
		`);

		const blocked = await attemptAllUserDismissals();
		expect(blocked).toEqual({
			closeAriaDisabled: 'true',
			stillOpenAfterButton: true,
			stillOpenAfterBackdrop: true,
			stillOpenAfterEscape: true,
			closeCalls: 0,
		});

		const afterSuccess = await session.evaluate<{
			open: boolean;
			closeCalls: number;
			successes: string[];
		}>(`
			(async () => {
				window.__downloads.resolveNext(200, { candidate: { id: 88, status: 'imported' } });
				for (let i = 0; i < 30; i++) {
					if (window.__downloads.count() === 1) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				window.__downloads.resolveNext(200, { candidate: { id: 88, status: 'imported' } });
				for (let i = 0; i < 30; i++) {
					if (!window.__guardsHost.isOpen()) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				return {
					open: window.__guardsHost.isOpen(),
					closeCalls: window.__guardsHost.getCloseCalls(),
					successes: window.__guardsHost.getSuccessAnnouncements(),
				};
			})()
		`);

		expect(afterSuccess.open).toBe(false);
		expect(afterSuccess.closeCalls).toBe(1);
		expect(afterSuccess.successes).toContain('2 high-confidence matches added to Librarr.');
	});

	it('routes waitlist, single-download, and bulk-download failures to announceActionError when resolving after modal closes', async () => {
		// 1. Waitlist failure after modal unmounts
		await openAndWaitForResults();
		const waitlistErrors = await session.evaluate<string[]>(`
			(async () => {
				let resolveWaitlist = null;
				window.__mockFormAction = () =>
					new Promise((resolve) => {
						resolveWaitlist = resolve;
					});
				const waitlistBtn = document.querySelector('dialog[open] button[data-librarr-waitlist-submit]');
				waitlistBtn.click();
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));

				// Force unmount while waitlist request is in flight
				window.__guardsHost.forceCloseModal();
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));

				resolveWaitlist({
					result: {
						type: 'failure',
						status: 502,
						data: { message: 'Librarr waitlist backend unavailable.' },
					},
					apply: async () => {},
				});
				for (let i = 0; i < 30; i++) {
					if (window.__guardsHost.getErrorAnnouncements().length > 0) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				return window.__guardsHost.getErrorAnnouncements();
			})()
		`);
		expect(waitlistErrors).toEqual(['Librarr waitlist backend unavailable.']);

		// 2. Single-download failure after modal unmounts
		await openAndWaitForResults();
		const singleDownloadErrors = await session.evaluate<string[]>(`
			(async () => {
				const addBtn = document.querySelector(
					'dialog[open] article button[aria-label="Add Piranesi (Deluxe Edition) to Librarr"]',
				);
				addBtn.click();
				window.__flush();
				for (let i = 0; i < 30; i++) {
					if (window.__downloads.count() === 1) break;
					await new Promise((r) => setTimeout(r, 15));
				}

				window.__guardsHost.forceCloseModal();
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));

				window.__downloads.resolveNext(502, { message: 'Librarr download failed upstream.' });
				for (let i = 0; i < 30; i++) {
					if (window.__guardsHost.getErrorAnnouncements().length > 0) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				return window.__guardsHost.getErrorAnnouncements();
			})()
		`);
		expect(singleDownloadErrors).toEqual(['Librarr download failed upstream.']);

		// 3. Bulk-download failure after modal unmounts (must announce summary error once)
		await openAndWaitForResults();
		const bulkDownloadErrors = await session.evaluate<string[]>(`
			(async () => {
				const bulkBtn = document.querySelector(
					'dialog[open] button[aria-label="Add high-confidence matches to Librarr"]',
				);
				bulkBtn.click();
				window.__flush();
				for (let i = 0; i < 30; i++) {
					if (window.__downloads.count() === 1) break;
					await new Promise((r) => setTimeout(r, 15));
				}

				window.__guardsHost.forceCloseModal();
				window.__flush();
				await new Promise((r) => setTimeout(r, 15));

				window.__downloads.resolveNext(502, { message: 'First failed' });
				for (let i = 0; i < 30; i++) {
					if (window.__downloads.count() === 1) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				window.__downloads.resolveNext(502, { message: 'Second failed' });
				for (let i = 0; i < 30; i++) {
					if (window.__guardsHost.getErrorAnnouncements().length > 0) break;
					await new Promise((r) => setTimeout(r, 15));
				}
				await new Promise((r) => setTimeout(r, 30));
				return window.__guardsHost.getErrorAnnouncements();
			})()
		`);
		expect(bulkDownloadErrors).toEqual([
			'2 matches could not be added. Review the remaining results and try again.',
		]);
	});
});
