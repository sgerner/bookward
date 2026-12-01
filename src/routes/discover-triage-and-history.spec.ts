import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	compileSvelteClientBundle,
} from '#lib/components/svelte-dom-test-harness.js';

describe('+page.svelte interactive Discover auto-pagination, telemetry scoping, and History Read genre reset', () => {
	let browser: CdpBrowserSession;
	let bundle: { js: string; css: string };

	beforeAll(async () => {
		bundle = await compileSvelteClientBundle({
			entryFile: 'src/routes/__discover_triage_test_entry.svelte.ts',
			shims: {
				'$app/state': `
					export const page = {
						get url() {
							return new URL(typeof window !== 'undefined' ? window.location.href : 'http://bookward.test/');
						},
						shallow: null,
						params: {},
						route: { id: '/' },
						status: 200,
						error: null,
						data: {},
						form: null,
						state: {},
					};
				`,
				'$app/navigation': `
					export async function refreshAll() {}
					export async function goto(url, opts = {}) {
						if (typeof window !== 'undefined' && url) {
							const state = opts?.state ?? {};
							if (opts?.replace) {
								window.history.replaceState(state, '', String(url));
							} else {
								window.history.pushState(state, '', String(url));
							}
						}
					}
				`,
				'$app/forms': `
					export function enhance(formElement, submitFn) {
						const onSubmit = async (event) => {
							event.preventDefault();
							const submitter = event.submitter ?? null;
							const formData = new FormData(formElement);
							if (submitter && submitter.name && !formData.has(submitter.name)) {
								formData.set(submitter.name, submitter.value);
							}
							const actionUrl = new URL(
								formElement.getAttribute('action') || window.location.href,
								window.location.href,
							);
							const callback = submitFn
								? submitFn({
										action: actionUrl,
										formData,
										formElement,
										controller: new AbortController(),
										submitter,
										cancel: () => {},
									})
								: null;
							const handler = window.__mockFormSubmit;
							const result = handler
								? await handler(
										formElement.getAttribute('action') || '',
										Object.fromEntries(formData.entries()),
									)
								: { type: 'success', status: 200, data: { decisionId: 1 } };
							if (typeof callback === 'function') {
								await callback({
									formData,
									formElement,
									action: actionUrl,
									result,
									update: async (opts) => {
										if (opts?.invalidateAll !== false && typeof window.__mockFormUpdate === 'function') {
											await window.__mockFormUpdate(
												formElement.getAttribute('action') || '',
												Object.fromEntries(formData.entries()),
											);
										}
									},
								});
							}
						};
						formElement.addEventListener('submit', onSubmit);
						return {
							destroy() {
								formElement.removeEventListener('submit', onSubmit);
							},
						};
					}
					export async function applyAction() {}
					export function deserialize(text) {
						return JSON.parse(text);
					}
				`,
			},
			files: {
				'src/routes/__discover_triage_test_entry.svelte.ts': `
					import { mount, unmount } from 'svelte';
					import Page from './+page.svelte';

					let currentInstance: Record<string, unknown> | null = null;
					let reactiveState = $state<{ data: Record<string, unknown> }>({ data: {} });

					(window as unknown as Record<string, unknown>).__updatePageData = (
						updater: (prev: Record<string, unknown>) => Record<string, unknown>,
					) => {
						reactiveState.data = updater(reactiveState.data);
					};

					(window as unknown as Record<string, unknown>).__mountPage = (data: Record<string, unknown>) => {
						const target = document.getElementById('app')!;
						if (currentInstance) {
							unmount(currentInstance);
							currentInstance = null;
						}
						target.innerHTML = '';
						reactiveState.data = data;
						currentInstance = mount(Page, {
							target,
							props: {
								get data() {
									return reactiveState.data as never;
								},
								form: null,
							},
						});
					};
				`,
			},
		});
		browser = await CdpBrowserSession.launch({ width: 1280, height: 900 });
	});

	afterAll(async () => {
		await browser?.close();
	});

	it('auto-loads Discover page 2 after triaging all 8 page-1 cards without announcing a false empty state', async () => {
		await browser.loadBundle(bundle);

		const result = await browser.evaluate<{
			pageTwoFetchedUrls: string[];
			renderedTitlesAfterTriage: string[];
			falseEmptyObserved: boolean;
			observedStatuses: string[];
		}>(`
			(async () => {
				const makeBook = (id, title, overrides = {}) => ({
					id,
					recommendation_run_id: 'run-page-1',
					title,
					author: 'Author ' + id,
					synopsis: 'A richly detailed novel synopsis for ' + title + '.',
					cover_url: '',
					source_url: 'https://books.example/' + id,
					source_id: 1,
					source_name: 'Curated Source',
					source_enabled: true,
					quality_status: 'accepted',
					published_on: '2026-01-15',
					published_kind: 'published',
					genres: ['Science Fiction'],
					score: 95 - id * 0.5,
					metadata_confidence: 0.95,
					explanation: ['Matches your 5-star reads'],
					reason: 'Matches your 5-star reads',
					status: 'recommended',
					...overrides,
				});

				const pageOneBooks = Array.from({ length: 8 }, (_, idx) =>
					makeBook(idx + 1, 'Page One Book ' + (idx + 1)),
				);
				const pageTwoBooks = Array.from({ length: 4 }, (_, idx) =>
					makeBook(idx + 9, 'Page Two Book ' + (idx + 1), {
						recommendation_run_id: 'run-page-2',
					}),
				);

				const pageTwoFetchedUrls = [];
				const observedStatuses = [];
				let falseEmptyObserved = false;

				const checkFalseEmpty = () => {
					const text = document.body.textContent || '';
					if (
						text.includes('No recommendations yet.') ||
						text.includes('No books match these filters.')
					) {
						falseEmptyObserved = true;
					}
					for (const region of document.querySelectorAll('[role="status"]')) {
						const msg = (region.textContent || '').trim();
						if (msg && observedStatuses[observedStatuses.length - 1] !== msg) {
							observedStatuses.push(msg);
						}
						if (
							msg.includes('No recommendations yet.') ||
							msg.includes('No books match these filters.')
						) {
							falseEmptyObserved = true;
						}
					}
				};

				const domObserver = new MutationObserver(checkFalseEmpty);
				domObserver.observe(document.body, {
					childList: true,
					subtree: true,
					characterData: true,
				});

				let nextDecisionSeq = 100;
				window.__mockFormSubmit = async (_action, fields) => {
					await new Promise((r) => setTimeout(r, 5));
					const bookId = Number(fields.id);
					const nextStatus = String(fields.status || 'saved');
					return {
						type: 'success',
						status: 200,
						data: {
							decisionId: ++nextDecisionSeq,
							action: nextStatus,
							delta:
								Number.isInteger(bookId) && bookId > 0
									? { books: [{ id: bookId, status: nextStatus }] }
									: undefined,
						},
					};
				};
				window.__mockFormUpdate = async (action, fields) => {
					if (!action.includes('?/decide')) return;
					const bookId = Number(fields.id);
					const nextStatus = String(fields.status || 'saved');
					window.__updatePageData((prev) => ({
						...prev,
						books: prev.books.map((b) =>
							b.id === bookId ? { ...b, status: nextStatus, recommendation_run_id: '' } : b,
						),
					}));
				};

				window.fetch = async (input, _init) => {
					const url = typeof input === 'string' ? input : input.url;
					if (url.includes('/api/recommendations')) {
						pageTwoFetchedUrls.push(url);
						await new Promise((r) => setTimeout(r, 15));
						return new Response(
							JSON.stringify({
								items: pageTwoBooks,
								has_more: false,
								recommendation_run_id: 'run-page-2',
							}),
							{
								status: 200,
								headers: { 'content-type': 'application/json' },
							},
						);
					}
					return new Response(JSON.stringify({ accepted: 1 }), {
						status: 202,
						headers: { 'content-type': 'application/json' },
					});
				};

				window.history.replaceState({}, '', 'http://bookward.test/');
				window.__mountPage({
					user: { id: 'u1', username: 'reader', display_name: 'Reader', role: 'admin' },
					activeProfileId: 'default',
					engineOnline: true,
					recommendation_run_id: 'run-page-1',
					books: pageOneBooks,
					recommendations_has_more: true,
					recommendation_genres: ['Science Fiction'],
					decisions: [],
					decisions_has_more: false,
					decision_genres: [],
					history: [],
					readCount: 5,
					backupStatus: {
						enabled: false,
						interval_hours: 24,
						retention_count: 14,
						last_success_at: null,
						last_error: null,
						next_backup_at: null,
						backups: [],
					},
					digestReview: { requested: false, ids: [], books: [] },
					sources: [],
					profile: {
						goodreads_url: '',
						goodreads_rss_last_sync_at: '',
						goodreads_rss_last_status: '',
						goodreads_rss_last_attempt_at: '',
						goodreads_rss_last_error: '',
						default_source_enabled: 1,
						librar_url: '',
						librar_connected: 0,
						embedding_backend: 'local',
						embedding_model: 'hashing-768',
						embedding_url: '',
						embedding_api_key_set: false,
						nyt_api_key_set: false,
						librarr_url: '',
						librarr_api_key_set: false,
						librarr_media_type: 'audiobook',
						source_sync_interval_hours: 24,
						api_tokens: [],
						digest: {
							enabled: false,
							channels: [],
							day: 5,
							time: '14:00',
							timezone: 'UTC',
							minimum_score: 60,
							maximum_books: 5,
							only_new: true,
							app_url: '',
							discord_webhook_set: false,
							email_to: '',
							email_from: '',
							smtp_host: '',
							smtp_port: 587,
							smtp_security: 'starttls',
							smtp_username_set: false,
							smtp_password_set: false,
							last_period: '',
							last_delivery: null,
						},
						associations: {
							openlibrary_enabled: false,
							openlibrary_contact: '',
							librarything_enabled: false,
							librarything_api_key_set: false,
							google_books_api_key_set: false,
						},
						llm_rerank: {
							enabled: false,
							provider: '',
							api_url: '',
							api_key_set: false,
							model: '',
						},
					},
				});

				await new Promise((r) => setTimeout(r, 20));
				checkFalseEmpty();

				// Triage all 8 cards on page 1 one by one via the Shortlist submit button.
				for (let step = 0; step < 8; step++) {
					const shortlistButtons = Array.from(document.querySelectorAll('form[action="?/decide"] button[type="submit"]'))
						.filter((btn) => (btn.textContent || '').trim().includes('Shortlist'));
					if (shortlistButtons.length === 0) break;
					shortlistButtons[0].click();
					await new Promise((r) => setTimeout(r, 15));
					checkFalseEmpty();
				}

				// Wait for automatic page 2 fetch and debounce timers to settle.
				await new Promise((r) => setTimeout(r, 400));
				checkFalseEmpty();
				domObserver.disconnect();

				const renderedTitlesAfterTriage = Array.from(
					document.querySelectorAll('#main-content article h2'),
				).map((h) => (h.textContent || '').trim());

				return {
					pageTwoFetchedUrls,
					renderedTitlesAfterTriage,
					falseEmptyObserved,
					observedStatuses,
				};
			})()
		`);

		expect(result.pageTwoFetchedUrls.length).toBeGreaterThanOrEqual(1);
		expect(result.pageTwoFetchedUrls[0]).toContain('status=recommended');
		expect(result.pageTwoFetchedUrls[0]).toContain('limit=8');
		expect(result.renderedTitlesAfterTriage).toEqual([
			'Page Two Book 1',
			'Page Two Book 2',
			'Page Two Book 3',
			'Page Two Book 4',
		]);
		expect(result.falseEmptyObserved).toBe(false);
	});

	it('resets History genre selection on entering Read and emits zero visible events on Shortlist and History', async () => {
		await browser.loadBundle(bundle);
		await browser.send('Page.bringToFront');

		const result = await browser.evaluate<{
			filteredBeforeRead: string[];
			genreValueAfterRead: string;
			maybeLaterTitlesAfterRead: string[];
			passedTitlesAfterRead: string[];
			nonDiscoverVisibleEvents: unknown[];
			discoverVisibleEvents: Array<{ candidate_id: number; run_id?: string }>;
			shortlistRunInputs: number;
			historyRunInputs: number;
		}>(`
			(async () => {
				const telemetryEvents = [];

				window.fetch = async (input, init) => {
					const url = typeof input === 'string' ? input : input.url;
					if (url.includes('/api/telemetry') && init?.body) {
						const parsed = JSON.parse(String(init.body));
						telemetryEvents.push(...(parsed.events || []));
						return new Response(JSON.stringify({ accepted: parsed.events?.length || 0 }), {
							status: 202,
							headers: { 'content-type': 'application/json' },
						});
					}
					if (url.includes('/api/reading-history')) {
						return new Response(
							JSON.stringify({
								items: [
									{
										id: 1,
										title: 'Piranesi',
										author: 'Susanna Clarke',
										rating: 5,
										read_at: '2026-10-01',
										source: 'manual',
										created_at: '2026-10-01T12:00:00Z',
									},
								],
							}),
							{
								status: 200,
								headers: { 'content-type': 'application/json' },
							},
						);
					}
					if (url.includes('/api/recommendations')) {
						const reqUrl = new URL(url, 'http://bookward.test');
						const st = reqUrl.searchParams.get('status') || 'decisions';
						const gn = (reqUrl.searchParams.get('genre') || '').toLowerCase();
						const pool = [
							makeBook(30, 'Fantasy Deferred', 'maybe_later', ['Fantasy'], ''),
							makeBook(31, 'Cyberpunk Deferred', 'maybe_later', ['Cyberpunk'], ''),
							makeBook(32, 'Fantasy Passed', 'rejected', ['Fantasy'], ''),
							makeBook(33, 'Cyberpunk Passed', 'rejected', ['Cyberpunk'], ''),
						].filter((b) => {
							if (st === 'maybe_later' && b.status !== 'maybe_later') return false;
							if (st === 'rejected' && b.status !== 'rejected') return false;
							if (gn && !b.genres.some((g) => g.toLowerCase() === gn)) return false;
							return true;
						});
						return new Response(
							JSON.stringify({ items: pool, has_more: false, recommendation_run_id: '' }),
							{
								status: 200,
								headers: { 'content-type': 'application/json' },
							},
						);
					}
					return new Response('{}', {
						status: 200,
						headers: { 'content-type': 'application/json' },
					});
				};

				const makeBook = (id, title, status, genres, runId = '') => ({
					id,
					recommendation_run_id: runId,
					title,
					author: 'Writer ' + id,
					synopsis: 'Synopsis for ' + title,
					cover_url: '',
					source_url: 'https://books.example/' + id,
					source_id: 1,
					source_name: 'Curated Source',
					source_enabled: true,
					quality_status: 'accepted',
					published_on: '2026-02-01',
					published_kind: 'published',
					genres,
					score: 88,
					metadata_confidence: 0.92,
					explanation: ['Strong match'],
					reason: 'Strong match',
					status,
				});

				// 1. Mount directly in Shortlist (?view=saved) and then switch to History (?view=decisions).
				window.history.replaceState({}, '', 'http://bookward.test/?view=saved');
				window.__mountPage({
					user: { id: 'u1', username: 'reader', display_name: 'Reader', role: 'admin' },
					activeProfileId: 'default',
					engineOnline: true,
					recommendation_run_id: 'run-disc-99',
					books: [
						makeBook(10, 'Discover Card Alpha', 'recommended', ['Fantasy'], 'run-disc-99'),
						makeBook(20, 'Shortlist Card Beta', 'saved', ['Cyberpunk'], ''),
					],
					recommendations_has_more: false,
					recommendation_genres: ['Fantasy'],
					decisions: [
						makeBook(30, 'Fantasy Deferred', 'maybe_later', ['Fantasy'], ''),
						makeBook(31, 'Cyberpunk Deferred', 'maybe_later', ['Cyberpunk'], ''),
						makeBook(32, 'Fantasy Passed', 'rejected', ['Fantasy'], ''),
						makeBook(33, 'Cyberpunk Passed', 'rejected', ['Cyberpunk'], ''),
					],
					decisions_has_more: false,
					decision_genres: ['Cyberpunk', 'Fantasy'],
					history: [],
					readCount: 1,
					backupStatus: {
						enabled: false,
						interval_hours: 24,
						retention_count: 14,
						last_success_at: null,
						last_error: null,
						next_backup_at: null,
						backups: [],
					},
					digestReview: { requested: false, ids: [], books: [] },
					sources: [],
					profile: {
						goodreads_url: '',
						goodreads_rss_last_sync_at: '',
						goodreads_rss_last_status: '',
						goodreads_rss_last_attempt_at: '',
						goodreads_rss_last_error: '',
						default_source_enabled: 1,
						librar_url: '',
						librar_connected: 0,
						embedding_backend: 'local',
						embedding_model: 'hashing-768',
						embedding_url: '',
						embedding_api_key_set: false,
						nyt_api_key_set: false,
						librarr_url: '',
						librarr_api_key_set: false,
						librarr_media_type: 'audiobook',
						source_sync_interval_hours: 24,
						api_tokens: [],
						digest: {
							enabled: false,
							channels: [],
							day: 5,
							time: '14:00',
							timezone: 'UTC',
							minimum_score: 60,
							maximum_books: 5,
							only_new: true,
							app_url: '',
							discord_webhook_set: false,
							email_to: '',
							email_from: '',
							smtp_host: '',
							smtp_port: 587,
							smtp_security: 'starttls',
							smtp_username_set: false,
							smtp_password_set: false,
							last_period: '',
							last_delivery: null,
						},
						associations: {
							openlibrary_enabled: false,
							openlibrary_contact: '',
							librarything_enabled: false,
							librarything_api_key_set: false,
							google_books_api_key_set: false,
						},
						llm_rerank: {
							enabled: false,
							provider: '',
							api_url: '',
							api_key_set: false,
							model: '',
						},
					},
				});

				// Scroll Shortlist card into viewport and wait past 150ms telemetry flush window.
				await new Promise((r) => setTimeout(r, 50));
				document.querySelector('#main-content article')?.scrollIntoView({ block: 'center' });
				await new Promise((r) => setTimeout(r, 350));
				const shortlistRunInputs = document.querySelectorAll('input[name="run_id"]').length;

				// Switch to History via top nav button.
				const clickNavButton = (label) => {
					const btn = Array.from(document.querySelectorAll('header nav button, nav button'))
						.find((el) => (el.textContent || '').trim().startsWith(label));
					if (!btn) throw new Error('Nav button not found: ' + label);
					btn.click();
				};

				clickNavButton('History');
				await new Promise((r) => setTimeout(r, 50));
				document.querySelector('#main-content article')?.scrollIntoView({ block: 'center' });
				await new Promise((r) => setTimeout(r, 350));
				const historyRunInputs = document.querySelectorAll('input[name="run_id"]').length;

				const nonDiscoverVisibleEvents = telemetryEvents.filter(
					(ev) => ev.event_type === 'visible',
				);

				// Select "Fantasy" in History's Genre select while on History -> All decisions.
				const genreSelect = document.querySelector('#main-content select');
				if (!(genreSelect instanceof HTMLSelectElement)) {
					throw new Error('History genre select not found');
				}
				genreSelect.value = 'Fantasy';
				genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
				await new Promise((r) => setTimeout(r, 400));

				const filteredBeforeRead = Array.from(
					document.querySelectorAll('#main-content article h2'),
				).map((h) => (h.textContent || '').trim());

				// Switch History sub-filter to "Read" -> should immediately reset decisionsGenre to "".
				const clickHistoryChip = (prefix) => {
					const chip = Array.from(document.querySelectorAll('#main-content button'))
						.find((el) => (el.textContent || '').trim().startsWith(prefix));
					if (!chip) throw new Error('History filter chip not found: ' + prefix);
					chip.click();
				};

				clickHistoryChip('Read');
				await new Promise((r) => setTimeout(r, 100));

				// Now switch to "Maybe later" and "Passed": all genres should be visible!
				clickHistoryChip('Maybe later');
				await new Promise((r) => setTimeout(r, 250));
				const genreSelectAfter = document.querySelector('#main-content select');
				const genreValueAfterRead =
					genreSelectAfter instanceof HTMLSelectElement ? genreSelectAfter.value : 'missing';
				const maybeLaterTitlesAfterRead = Array.from(
					document.querySelectorAll('#main-content article h2'),
				).map((h) => (h.textContent || '').trim());

				clickHistoryChip('Passed');
				await new Promise((r) => setTimeout(r, 250));
				const passedTitlesAfterRead = Array.from(
					document.querySelectorAll('#main-content article h2'),
				).map((h) => (h.textContent || '').trim());

				// Finally switch to Discover, scroll card into viewport, and verify visible telemetry fires ONLY in Discover!
				clickNavButton('Discover');
				await new Promise((r) => setTimeout(r, 50));
				document.querySelector('#main-content article')?.scrollIntoView({ block: 'center' });
				await new Promise((r) => setTimeout(r, 400));
				const discoverVisibleEvents = telemetryEvents.filter(
					(ev) => ev.event_type === 'visible',
				);

				return {
					filteredBeforeRead,
					genreValueAfterRead,
					maybeLaterTitlesAfterRead,
					passedTitlesAfterRead,
					nonDiscoverVisibleEvents,
					discoverVisibleEvents,
					shortlistRunInputs,
					historyRunInputs,
				};
			})()
		`);

		expect(result.shortlistRunInputs).toBe(0);
		expect(result.historyRunInputs).toBe(0);
		expect(result.nonDiscoverVisibleEvents).toEqual([]);
		expect(result.filteredBeforeRead).toEqual(['Fantasy Deferred', 'Fantasy Passed']);
		expect(result.genreValueAfterRead).toBe('');
		expect(result.maybeLaterTitlesAfterRead).toEqual([
			'Fantasy Deferred',
			'Cyberpunk Deferred',
		]);
		expect(result.passedTitlesAfterRead).toEqual(['Fantasy Passed', 'Cyberpunk Passed']);
		expect(result.discoverVisibleEvents).toEqual([
			expect.objectContaining({
				candidate_id: 10,
				run_id: 'run-disc-99',
			}),
		]);
	});
});
