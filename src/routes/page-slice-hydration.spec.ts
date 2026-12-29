import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	compileSvelteClientBundle,
} from '#lib/components/svelte-dom-test-harness.js';

describe('+page.svelte interactive slice retention, refill, home reset, and status genres', () => {
	let session: CdpBrowserSession;
	let bundle: { js: string; css: string };

	beforeAll(async () => {
		bundle = await compileSvelteClientBundle({
			entryFile: '__virtual__/page-slice-entry.js',
			files: {
				'__virtual__/PageHost.svelte': `
					<script>
						import Page from '../src/routes/+page.svelte';
						let { initialData } = $props();
						let currentData = $state(initialData);
						export function setData(next) {
							currentData = next;
						}
					</script>
					<Page data={currentData} form={null} />
				`,
				'__virtual__/page-slice-entry.js': `
					import { mount, unmount, flushSync } from 'svelte';
					import { page } from '$app/state';
					import PageHost from './PageHost.svelte';

					let mounted = null;
					const fetchQueue = [];
					const fetchLog = [];
					const actionLog = [];
					const actionGateQueue = [];

					globalThis.__bookwardEnhance = (formElement, submitFn) => {
						const onSubmit = async (event) => {
							event.preventDefault();
							const submitter = event.submitter ?? null;
							const formData = new FormData(formElement);
							actionLog.push({
								action: formElement.getAttribute('action') || '?/decide',
								status: formData.get('status'),
								id: formData.get('id'),
								run_id: formData.get('run_id'),
							});
							const controller = new AbortController();
							let cancelled = false;
							const callback = submitFn
								? submitFn({
										action: new URL(formElement.getAttribute('action') || '?/decide', window.location.href),
										formData,
										formElement,
										controller,
										submitter,
										cancel: () => {
											cancelled = true;
										},
									})
								: null;
							if (cancelled || typeof callback !== 'function') return;
							if (window.__holdNextAction) {
								await new Promise((resolve) => actionGateQueue.push(resolve));
							}
							await callback({
								result: { type: 'success', status: 200, data: {} },
								update: async () => {},
							});
						};
						formElement.addEventListener('submit', onSubmit);
						return {
							destroy() {
								formElement.removeEventListener('submit', onSubmit);
							},
						};
					};

					const originalFetch = window.fetch.bind(window);
					window.fetch = (input, init) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
						if (url.startsWith('/api/recommendations')) {
							fetchLog.push(url);
							const handler = fetchQueue.shift();
							if (handler) return handler(url, init);
							return Promise.resolve(
								new Response(
									JSON.stringify({ items: [], has_more: false, recommendation_run_id: '' }),
									{ status: 200, headers: { 'content-type': 'application/json' } },
								),
							);
						}
						if (url.startsWith('/api/events')) {
							return Promise.resolve(
								new Response(JSON.stringify({ recorded: 0 }), {
									status: 200,
									headers: { 'content-type': 'application/json' },
								}),
							);
						}
						if (url.startsWith('/api/jobs/') && typeof window.__mockJobHandler === 'function') {
							return window.__mockJobHandler(url, init);
						}
						return originalFetch(input, init);
					};

					function makeBook({
						id,
						status = 'recommended',
						title,
						author = 'Archive Author',
						genres = ['Fantasy'],
						score = 88,
						recommendation_run_id,
						defer_until = null,
					}) {
						return {
							id,
							defer_until,
							recommendation_run_id:
								recommendation_run_id !== undefined
									? recommendation_run_id
									: status === 'recommended'
										? 'run-12345678'
										: '',
							title,
							author,
							cover_url: '',
							source_url: '',
							source_id: 1,
							source_name: 'Archive Source',
							source_enabled: true,
							quality_status: 'accepted',
							published_on: '2026-10-01',
							published_kind: 'day',
							synopsis: 'An intricate speculative novel.',
							genres,
							score,
							status,
							rationale: ['Strong match'],
							evidence: null,
						};
					}

					function createBaseData(overrides = {}) {
						return {
							user: {
								user_id: 'user-1',
								profile_id: 'profile-1',
								username: 'reader',
								display_name: 'Reader',
								role: 'admin',
							},
							recommendation_run_id: 'run-12345678',
							books: [],
							recommendations_has_more: false,
							recommendation_genres: ['Fantasy', 'Mystery', 'Science Fiction'],
							decisions: [],
							decisions_has_more: false,
							decision_genres: ['Fantasy', 'History', 'Mystery'],
							decision_slice: null,
							history: [],
							readCount: 4,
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
							sources: [{ id: 1, label: 'Archive Source', url: 'https://example.test/feed', enabled: 1, lifecycle: 'permanent' }],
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
								embedding_model: 'local-hash-v1',
								embedding_url: '',
								embedding_api_key_set: false,
								nyt_api_key_set: false,
								librarr_url: '',
								librarr_api_key_set: false,
								librarr_media_type: 'audiobook',
								source_sync_interval_hours: 24,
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
								api_tokens: [],
							},
							...overrides,
						};
					}

					window.__harness = {
						makeBook,
						fetchLog,
						actionLog,
						clearLogs() {
							fetchLog.length = 0;
							actionLog.length = 0;
							fetchQueue.length = 0;
							actionGateQueue.length = 0;
							window.__holdNextAction = false;
						},
						enqueueDeferredFetch() {
							let resolveResponse;
							const gate = new Promise((resolve) => {
								resolveResponse = resolve;
							});
							fetchQueue.push(() =>
								gate.then(
									(payload) =>
										new Response(JSON.stringify(payload), {
											status: 200,
											headers: { 'content-type': 'application/json' },
										}),
								),
							);
							return (payload) => resolveResponse(payload);
						},
						releaseNextAction() {
							const next = actionGateQueue.shift();
							if (next) next();
						},
						mountScenario(initialUrl, overrides = {}) {
							if (mounted) {
								unmount(mounted);
								mounted = null;
							}
							const target = document.getElementById('app');
							target.innerHTML = '';
							window.history.replaceState({}, '', initialUrl);
							page.url = new URL(initialUrl, 'http://bookward.test');
							page.shallow = null;
							mounted = mount(PageHost, {
								target,
								props: {
									initialData: createBaseData(overrides),
								},
							});
							flushSync();
						},
						updateData(overrides = {}) {
							if (!mounted) throw new Error('Scenario not mounted');
							mounted.setData(createBaseData(overrides));
							flushSync();
						},
						visibleCardTitles() {
							return [...document.querySelectorAll('[data-view="recommendations"] article h2')].map((el) =>
								el.textContent.trim(),
							);
						},
						liveStatusTexts() {
							return [...document.querySelectorAll('[role="status"]')].map((el) => el.textContent.trim()).filter(Boolean);
						},
						typeSearch(ariaLabel, value) {
							const input = document.querySelector(\`input[aria-label="\${ariaLabel}"]\`);
							if (!input) throw new Error('Missing search input: ' + ariaLabel);
							input.value = value;
							input.dispatchEvent(new Event('input', { bubbles: true }));
							flushSync();
						},
						selectGenre(srSuffix, value) {
							const selects = [...document.querySelectorAll('select')];
							const select = selects.find((el) => el.closest('label')?.textContent?.includes(srSuffix)) ?? selects[0];
							if (!select) throw new Error('Missing genre select');
							select.value = value;
							select.dispatchEvent(new Event('change', { bubbles: true }));
							flushSync();
						},
						genreOptions() {
							const selects = [...document.querySelectorAll('[data-view="recommendations"] select')];
							const select = selects.find((el) => {
								const label = el.id
									? document.querySelector(\`label[for="\${CSS.escape(el.id)}"]\`)
									: el.closest('label');
								return label?.textContent?.trim().startsWith('Genre');
							});
							if (!select) return [];
							return [...select.querySelectorAll('option')].map((o) => o.textContent.trim());
						},
					};
				`,
			},
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 45_000);

	afterAll(async () => {
		await session?.close();
	});

	it('keeps committed server slices mounted across FILTER_DEBOUNCE_MS and in-flight fetches in Discover and Past decisions', async () => {
		const discoverResult = await session.evaluate<{
			initialTitles: string[];
			afterFirstSearchTitles: string[];
			duringDebounceTitles: string[];
			duringDebounceUpdatingBanner: boolean;
			duringInFlightTitles: string[];
			afterRefinedTitles: string[];
			fetchLog: string[];
		}>(`(async () => {
			const h = window.__harness;
			h.clearLogs();
			const overviewBooks = Array.from({ length: 10 }, (_, idx) =>
				h.makeBook({ id: idx + 1, title: 'Overview Book ' + (idx + 1), genres: ['Fantasy'] }),
			);
			h.mountScenario('/', {
				books: overviewBooks,
				recommendations_has_more: true,
			});
			const initialTitles = h.visibleCardTitles();

			// First filtered query resolves to 2 deep-catalog matches not in overviewBooks.
			const resolveFirst = h.enqueueDeferredFetch();
			h.typeSearch('Search recommendations', 'pir');
			await new Promise((r) => setTimeout(r, 210));
			resolveFirst({
				items: [
					h.makeBook({ id: 201, title: 'Piranesi', genres: ['Fantasy'] }),
					h.makeBook({ id: 202, title: 'Pirate Latitudes', genres: ['Mystery'] }),
				],
				has_more: false,
				recommendation_run_id: 'run-87654321',
			});
			await new Promise((r) => setTimeout(r, 20));
			const afterFirstSearchTitles = h.visibleCardTitles();

			// Refine query to "piran": across the 180ms debounce window AND while fetch is in flight,
			// the committed ['Piranesi', 'Pirate Latitudes'] slice must stay mounted (never reverting to Overview Book 1..8).
			const resolveSecond = h.enqueueDeferredFetch();
			h.typeSearch('Search recommendations', 'piran');
			const duringDebounceTitles = h.visibleCardTitles();
			const duringDebounceUpdatingBanner = document.body.textContent.includes('Updating recommendations');

			await new Promise((r) => setTimeout(r, 210));
			const duringInFlightTitles = h.visibleCardTitles();

			resolveSecond({
				items: [h.makeBook({ id: 201, title: 'Piranesi', genres: ['Fantasy'] })],
				has_more: false,
				recommendation_run_id: 'run-99999999',
			});
			await new Promise((r) => setTimeout(r, 20));
			const afterRefinedTitles = h.visibleCardTitles();

			return {
				initialTitles,
				afterFirstSearchTitles,
				duringDebounceTitles,
				duringDebounceUpdatingBanner,
				duringInFlightTitles,
				afterRefinedTitles,
				fetchLog: [...h.fetchLog],
			};
		})()`);

		expect(discoverResult.initialTitles).toHaveLength(8);
		expect(discoverResult.afterFirstSearchTitles).toEqual(['Piranesi', 'Pirate Latitudes']);
		expect(discoverResult.duringDebounceTitles).toEqual(['Piranesi', 'Pirate Latitudes']);
		expect(discoverResult.duringDebounceUpdatingBanner).toBe(true);
		expect(discoverResult.duringInFlightTitles).toEqual(['Piranesi', 'Pirate Latitudes']);
		expect(discoverResult.afterRefinedTitles).toEqual(['Piranesi']);
		expect(discoverResult.fetchLog).toEqual([
			'/api/recommendations?status=recommended&limit=8&offset=0&seed_run_id=run-12345678&search=pir',
			'/api/recommendations?status=recommended&limit=8&offset=0&seed_run_id=run-12345678&search=piran',
		]);

		// Now verify the same guarantee in Past decisions hydrated from ?view=decisions&filter=waiting
		const decisionsResult = await session.evaluate<{
			initialTitles: string[];
			duringDebounceTitles: string[];
			duringInFlightTitles: string[];
			afterResolvedTitles: string[];
			fetchLog: string[];
		}>(`(async () => {
			const h = window.__harness;
			h.clearLogs();
			const hydratedItems = [
				h.makeBook({ id: 301, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Archive One', genres: ['Fantasy'] }),
				h.makeBook({ id: 302, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Archive Two', genres: ['Fantasy'] }),
			];
			h.mountScenario('/?view=decisions&filter=waiting', {
				decisions: [
					h.makeBook({ id: 401, status: 'rejected', title: 'Overview Rejected Book', genres: ['History'] }),
				],
				decision_slice: {
					status: 'waiting',
					items: hydratedItems,
					has_more: true,
				},
			});
			const initialTitles = h.visibleCardTitles();

			const resolveDecisionSearch = h.enqueueDeferredFetch();
			h.typeSearch('Search past decisions', 'archive two');
			const duringDebounceTitles = h.visibleCardTitles();

			await new Promise((r) => setTimeout(r, 210));
			const duringInFlightTitles = h.visibleCardTitles();

			resolveDecisionSearch({
				items: [hydratedItems[1]],
				has_more: false,
				recommendation_run_id: '',
			});
			await new Promise((r) => setTimeout(r, 20));
			const afterResolvedTitles = h.visibleCardTitles();

			return {
				initialTitles,
				duringDebounceTitles,
				duringInFlightTitles,
				afterResolvedTitles,
				fetchLog: [...h.fetchLog],
			};
		})()`);

		expect(decisionsResult.initialTitles).toEqual(['Deferred Archive One', 'Deferred Archive Two']);
		expect(decisionsResult.duringDebounceTitles).toEqual(['Deferred Archive One', 'Deferred Archive Two']);
		expect(decisionsResult.duringInFlightTitles).toEqual(['Deferred Archive One', 'Deferred Archive Two']);
		expect(decisionsResult.afterResolvedTitles).toEqual(['Deferred Archive Two']);
		expect(decisionsResult.fetchLog).toEqual([
			'/api/recommendations?status=waiting&limit=24&offset=0&search=archive+two',
		]);
	});

	it('auto-refills page 1 when triage or restore empties visible cards with has_more=true without empty-card + Load-more or zero-match notices', async () => {
		const refillResult = await session.evaluate<{
			discoverBeforeTriageHasLoadMore: boolean;
			discoverOptimisticEmptyHasLoadMore: boolean;
			discoverOptimisticEmptyHasEmptyCard: boolean;
			discoverLiveDuringRefill: string[];
			discoverRefilledTitles: string[];
			discoverFetchLog: string[];
			decisionOptimisticHasLoadMore: boolean;
			decisionOptimisticHasNoDeferred: boolean;
			decisionLiveDuringRefill: string[];
			decisionRefilledTitles: string[];
			decisionFetchLog: string[];
			wakeButtonVisibleText: string;
			wakeButtonAriaLabel: string | null;
			rescheduleButtonVisibleText: string;
			rescheduleButtonAriaLabel: string | null;
		}>(`(async () => {
			const h = window.__harness;
			h.clearLogs();

			// Keep IntersectionObserver idle so we specifically test triage-to-empty refill
			// rather than viewport scroll-sentinel prefetching before triage occurs.
			const RealIO = window.IntersectionObserver;
			window.IntersectionObserver = class {
				observe() {}
				unobserve() {}
				disconnect() {}
			};

			try {
				// 1. Discover page-one triage refill (filtered slice with has_more: true)
				h.mountScenario('/', {
					books: [h.makeBook({ id: 500, status: 'recommended', title: 'Overview Seed' })],
					recommendations_has_more: true,
				});
				const resolveInitialFilter = h.enqueueDeferredFetch();
				h.typeSearch('Search recommendations', 'dune');
				await new Promise((r) => setTimeout(r, 210));
				resolveInitialFilter({
					items: [h.makeBook({ id: 501, status: 'recommended', title: 'Last Visible Pick' })],
					has_more: true,
					recommendation_run_id: 'run-filter501',
				});
				await new Promise((r) => setTimeout(r, 20));
				const discoverBeforeTriageHasLoadMore = [...document.querySelectorAll('button')].some((b) =>
					b.textContent.includes('Load more'),
				);

				h.fetchLog.length = 0;
				window.__holdNextAction = true;
				const resolveDiscoverRefill = h.enqueueDeferredFetch();
				const passButton = document.querySelector('button[aria-label="Pass on Last Visible Pick"]');
				passButton.click();
				await new Promise((r) => setTimeout(r, 15));

				// While mutation is optimistic & refill is pending:
				// - No empty-state card ("No books match these filters" / "You are all caught up")
				// - No "Load more" button paired with 0 cards
				// - No zero-match live region announcement
				const discoverOptimisticEmptyHasLoadMore = [...document.querySelectorAll('button')].some((b) =>
					b.textContent.includes('Load more'),
				);
				const discoverOptimisticEmptyHasEmptyCard =
					document.body.textContent.includes('You are all caught up') ||
					document.body.textContent.includes('No books match these filters');
				const discoverLiveDuringRefill = h.liveStatusTexts();

				// Commit the action -> triggers offset=0 refill request
				window.__holdNextAction = false;
				h.releaseNextAction();
				await new Promise((r) => setTimeout(r, 25));

				resolveDiscoverRefill({
					items: [h.makeBook({ id: 502, status: 'recommended', title: 'Fresh Refill Pick' })],
					has_more: false,
					recommendation_run_id: 'run-refill123',
				});
				await new Promise((r) => setTimeout(r, 25));
				const discoverRefilledTitles = h.visibleCardTitles();
				const discoverFetchLog = [...h.fetchLog];

				// 2. Past decisions (Waiting) page-one restore refill
				h.clearLogs();
				window.__holdNextAction = true;
				h.mountScenario('/?view=decisions&filter=waiting', {
					decision_slice: {
						status: 'waiting',
						items: [h.makeBook({ id: 601, status: 'maybe_later', defer_until: '2199-01-01', title: 'Only Deferred Pick' })],
						has_more: true,
					},
				});
				const resolveDecisionRefill = h.enqueueDeferredFetch();
				const restoreButton = document.querySelector('button[aria-label="Wake now: Only Deferred Pick"]');
				const rescheduleButton = document.querySelector('button[data-card-action="reschedule"]');
				const wakeButtonVisibleText = (restoreButton?.innerText ?? '').replace(/\s+/g, ' ').trim();
				const wakeButtonAriaLabel = restoreButton?.getAttribute('aria-label') ?? null;
				const rescheduleButtonVisibleText = (rescheduleButton?.innerText ?? '').replace(/\s+/g, ' ').trim();
				const rescheduleButtonAriaLabel = rescheduleButton?.getAttribute('aria-label') ?? null;
				restoreButton.click();
				await new Promise((r) => setTimeout(r, 15));

				const decisionOptimisticHasLoadMore = [...document.querySelectorAll('button')].some((b) =>
					b.textContent.includes('Load more decisions'),
				);
				const decisionOptimisticHasNoDeferred = document.body.textContent.includes('No books are waiting');
				const decisionLiveDuringRefill = h.liveStatusTexts();

				window.__holdNextAction = false;
				h.releaseNextAction();
				await new Promise((r) => setTimeout(r, 25));

				resolveDecisionRefill({
					items: [h.makeBook({ id: 602, status: 'maybe_later', defer_until: '2199-01-01', title: 'Second Page Deferred Pick' })],
					has_more: false,
					recommendation_run_id: '',
				});
				await new Promise((r) => setTimeout(r, 25));
				const decisionRefilledTitles = h.visibleCardTitles();
				const decisionFetchLog = [...h.fetchLog];

				return {
					discoverBeforeTriageHasLoadMore,
					discoverOptimisticEmptyHasLoadMore,
					discoverOptimisticEmptyHasEmptyCard,
					discoverLiveDuringRefill,
					discoverRefilledTitles,
					discoverFetchLog,
					decisionOptimisticHasLoadMore,
					decisionOptimisticHasNoDeferred,
					decisionLiveDuringRefill,
					decisionRefilledTitles,
					decisionFetchLog,
					wakeButtonVisibleText,
					wakeButtonAriaLabel,
					rescheduleButtonVisibleText,
					rescheduleButtonAriaLabel,
				};
			} finally {
				window.IntersectionObserver = RealIO;
			}
		})()`);

		expect(refillResult.discoverBeforeTriageHasLoadMore).toBe(true);
		expect(refillResult.discoverOptimisticEmptyHasLoadMore).toBe(false);
		expect(refillResult.discoverOptimisticEmptyHasEmptyCard).toBe(false);
		expect(
			refillResult.discoverLiveDuringRefill.some((text) =>
				text.toLowerCase().includes('no recommendations'),
			),
		).toBe(false);
		expect(refillResult.discoverFetchLog).toEqual([
			'/api/recommendations?status=recommended&limit=8&offset=0&seed_run_id=run-filter501&search=dune',
		]);
		expect(refillResult.discoverRefilledTitles).toEqual(['Fresh Refill Pick']);

		expect(refillResult.decisionOptimisticHasLoadMore).toBe(false);
		expect(refillResult.decisionOptimisticHasNoDeferred).toBe(false);
		expect(refillResult.wakeButtonVisibleText).toBe('Wake now');
		expect(refillResult.wakeButtonAriaLabel).toBe('Wake now: Only Deferred Pick');
		expect(refillResult.wakeButtonAriaLabel?.startsWith(refillResult.wakeButtonVisibleText)).toBe(true);
		expect(refillResult.rescheduleButtonVisibleText).toBe('Change date');
		expect(refillResult.rescheduleButtonAriaLabel).toBe('Change date for Only Deferred Pick');
		expect(refillResult.rescheduleButtonAriaLabel?.startsWith(refillResult.rescheduleButtonVisibleText)).toBe(true);
		expect(
			refillResult.decisionLiveDuringRefill.some((text) =>
				text.toLowerCase().includes('no books are waiting'),
			),
		).toBe(false);
		expect(refillResult.decisionFetchLog).toEqual([
			'/api/recommendations?status=waiting&limit=24&offset=0',
		]);
		expect(refillResult.decisionRefilledTitles).toEqual(['Second Page Deferred Pick']);
	});

	it('clears discoverSearch and discoverGenre on Bookward home and reconciles in-flight Restore mutations across no-run Past decisions archive pagination', async () => {
		const homeAndArchive = await session.evaluate<{
			filteredTitles: string[];
			afterHomeSearchValue: string;
			afterHomeGenreValue: string;
			afterHomeTitlesCount: number;
			archiveFetchUrls: string[];
			decisionsTitlesAfterStalePage: string[];
			shortlistTitlesAfterRestore: string[];
			shortlistHasRunInputs: boolean;
		}>(`(async () => {
			const h = window.__harness;
			h.clearLogs();
			const overviewBooks = Array.from({ length: 12 }, (_, idx) =>
				h.makeBook({ id: 700 + idx, title: 'Default Pick ' + (idx + 1), genres: ['Fantasy'] }),
			);
			h.mountScenario('/', {
				books: overviewBooks,
				recommendations_has_more: true,
				decisions: [
					h.makeBook({ id: 801, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Page One', genres: ['Fantasy'] }),
					h.makeBook({ id: 802, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Restored In Flight', genres: ['History'] }),
				],
				decisions_has_more: true,
			});

			const resolveFiltered = h.enqueueDeferredFetch();
			h.typeSearch('Search recommendations', 'nebula');
			h.selectGenre('for books', 'Mystery');
			await new Promise((r) => setTimeout(r, 210));
			resolveFiltered({
				items: [h.makeBook({ id: 799, title: 'Nebula Mystery', genres: ['Mystery'] })],
				has_more: false,
				recommendation_run_id: 'run-home1234',
			});
			await new Promise((r) => setTimeout(r, 20));
			const filteredTitles = h.visibleCardTitles();

			// Click Bookward home link -> invokes onHomeClick -> goHome -> resets discoverSearch, discoverGenre, and 8-card page
			const homeLink = document.querySelector('a[aria-label="Bookward home"]');
			homeLink.click();
			await new Promise((r) => setTimeout(r, 20));

			const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
			const genreSelect = document.querySelector('[data-view="recommendations"] select');
			const afterHomeSearchValue = searchInput.value;
			const afterHomeGenreValue = genreSelect.value;
			const afterHomeTitlesCount = h.visibleCardTitles().length;

			// Navigate to History -> Waiting (no-run archive fetch)
			h.clearLogs();
			const resolveWaiting = h.enqueueDeferredFetch();
			const historyBtn = [...document.querySelectorAll('nav[aria-label="Primary navigation"] button')].find((b) =>
				b.textContent.includes('History'),
			);
			historyBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			const waitingBtn = [...document.querySelectorAll('section[aria-label="History filters"] button')].find((b) =>
				b.textContent.trim() === 'Waiting',
			);
			waitingBtn.click();
			resolveWaiting({
				items: [
					h.makeBook({ id: 801, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Page One', genres: ['Fantasy'] }),
					h.makeBook({ id: 802, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Restored In Flight', genres: ['History'] }),
				],
				has_more: true,
				recommendation_run_id: '',
			});
			await new Promise((r) => setTimeout(r, 30));

			// Start Load more decisions (in-flight archive page), commit Restore on book 802 while archive fetch is still pending,
			// then resolve stale archive page that still includes book 802 as maybe_later + new book 803.
			const resolveArchivePageTwo = h.enqueueDeferredFetch();
			const loadMoreDecisionsBtn = [...document.querySelectorAll('[data-pagination-footer] button')].find((b) =>
				b.textContent.includes('Load more decisions'),
			);
			loadMoreDecisionsBtn.click();
			await new Promise((r) => setTimeout(r, 15));

			const restoreCard802 = document.querySelector('[data-book-card="802"]');
			const restoreBtn = [...restoreCard802.querySelectorAll('button')].find((b) =>
				b.textContent.includes('Shortlist') || b.textContent.includes('Restore'),
			);
			restoreBtn.click();
			await new Promise((r) => setTimeout(r, 25));

			resolveArchivePageTwo({
				items: [
					h.makeBook({ id: 802, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Restored In Flight', genres: ['History'] }),
					h.makeBook({ id: 803, status: 'maybe_later', defer_until: '2199-01-01', title: 'Deferred Page Two', genres: ['Mystery'] }),
				],
				has_more: false,
				recommendation_run_id: '',
			});
			await new Promise((r) => setTimeout(r, 30));
			const decisionsTitlesAfterStalePage = h.visibleCardTitles();
			const archiveFetchUrls = [...h.fetchLog];

			// Switch to Shortlist and confirm restored card 802 is present without any hidden run_id input
			const shortlistBtn = [...document.querySelectorAll('nav[aria-label="Primary navigation"] button')].find((b) =>
				b.textContent.includes('Shortlist'),
			);
			shortlistBtn.click();
			await new Promise((r) => setTimeout(r, 25));
			const shortlistTitlesAfterRestore = h.visibleCardTitles();
			const shortlistHasRunInputs = document.querySelectorAll('input[name="run_id"]').length > 0;

			return {
				filteredTitles,
				afterHomeSearchValue,
				afterHomeGenreValue,
				afterHomeTitlesCount,
				archiveFetchUrls,
				decisionsTitlesAfterStalePage,
				shortlistTitlesAfterRestore,
				shortlistHasRunInputs,
			};
		})()`);

		expect(homeAndArchive.filteredTitles).toEqual(['Nebula Mystery']);
		expect(homeAndArchive.afterHomeSearchValue).toBe('');
		expect(homeAndArchive.afterHomeGenreValue).toBe('');
		expect(homeAndArchive.afterHomeTitlesCount).toBe(8);
		expect(homeAndArchive.archiveFetchUrls).toEqual([
			'/api/recommendations?status=waiting&limit=24&offset=0',
			'/api/recommendations?status=waiting&limit=24&offset=2',
		]);
		expect(homeAndArchive.decisionsTitlesAfterStalePage).toEqual([
			'Deferred Page One',
			'Deferred Page Two',
		]);
		expect(homeAndArchive.shortlistTitlesAfterRestore).toContain(
			'Deferred Restored In Flight',
		);
		expect(homeAndArchive.shortlistHasRunInputs).toBe(false);
	});

	it('advances cleanly across a mixed page, a page with no new exposures, and an exact-full final page while attributing triage actions only to the exposing run', async () => {
		const continuation = await session.evaluate<{
			fetchLog: string[];
			afterMixedTitles: string[];
			afterMixedHasLoadMore: boolean;
			afterNoExposureTitles: string[];
			afterNoExposureHasLoadMore: boolean;
			afterExactFinalTitlesCount: number;
			afterExactFinalHasLoadMore: boolean;
			shortlistTitles: string[];
			shortlistHasRunInputs: boolean;
			actionLog: Array<{
				action: string;
				status: string | null;
				id: string | null;
				run_id: string | null;
			}>;
		}>(`(async () => {
			const h = window.__harness;
			h.clearLogs();

			const RealIO = window.IntersectionObserver;
			window.IntersectionObserver = class {
				observe() {}
				unobserve() {}
				disconnect() {}
			};

			try {
				const ssrBooks = Array.from({ length: 8 }, (_, idx) =>
					h.makeBook({
						id: 901 + idx,
						status: 'recommended',
						title: 'SSR Pick ' + (idx + 1),
						recommendation_run_id: 'run-ssr-0001',
					}),
				);
				h.mountScenario('/', {
					recommendation_run_id: 'run-ssr-0001',
					books: ssrBooks,
					recommendations_has_more: true,
				});

				// 1) Mixed page at offset=8: 3 recommended (run-mixed-0002) + 2 saved + 1 imported (run_id=""), has_more=true
				const resolveMixed = h.enqueueDeferredFetch();
				const clickLoadMore = () => {
					const btn = [...document.querySelectorAll('button')].find((b) =>
						b.textContent.includes('Load more'),
					);
					if (btn) btn.click();
				};
				clickLoadMore();
				resolveMixed({
					items: [
						h.makeBook({ id: 921, status: 'recommended', title: 'Mixed Pick 1', recommendation_run_id: 'run-mixed-0002' }),
						h.makeBook({ id: 922, status: 'recommended', title: 'Mixed Pick 2', recommendation_run_id: 'run-mixed-0002' }),
						h.makeBook({ id: 923, status: 'recommended', title: 'Mixed Pick 3', recommendation_run_id: 'run-mixed-0002' }),
						h.makeBook({ id: 924, status: 'saved', title: 'Mixed Shortlist 1', recommendation_run_id: '' }),
						h.makeBook({ id: 925, status: 'saved', title: 'Mixed Shortlist 2', recommendation_run_id: '' }),
						h.makeBook({ id: 926, status: 'imported', title: 'Mixed Waitlist 1', recommendation_run_id: '' }),
					],
					has_more: true,
					recommendation_run_id: 'run-mixed-0002',
				});
				await new Promise((r) => setTimeout(r, 25));
				const afterMixedTitles = h.visibleCardTitles();
				const afterMixedHasLoadMore = [...document.querySelectorAll('button')].some((b) =>
					b.textContent.includes('Load more'),
				);

				// 2) Page with no new exposures at offset=14 (8 + 6): 2 saved/imported items, has_more=true, recommendation_run_id=""
				const resolveNoExposure = h.enqueueDeferredFetch();
				clickLoadMore();
				resolveNoExposure({
					items: [
						h.makeBook({ id: 931, status: 'saved', title: 'No-Exposure Shortlist 1', recommendation_run_id: '' }),
						h.makeBook({ id: 932, status: 'imported', title: 'No-Exposure Waitlist 2', recommendation_run_id: '' }),
					],
					has_more: true,
					recommendation_run_id: '',
				});
				await new Promise((r) => setTimeout(r, 25));
				const afterNoExposureTitles = h.visibleCardTitles();
				const afterNoExposureHasLoadMore = [...document.querySelectorAll('button')].some((b) =>
					b.textContent.includes('Load more'),
				);

				// 3) Exact-full final page at offset=16 (14 + 2): 8 recommended items (run-final-0003) == limit=8, has_more=false
				const resolveExactFinal = h.enqueueDeferredFetch();
				clickLoadMore();
				resolveExactFinal({
					items: Array.from({ length: 8 }, (_, idx) =>
						h.makeBook({
							id: 941 + idx,
							status: 'recommended',
							title: 'Final Pick ' + (idx + 1),
							recommendation_run_id: 'run-final-0003',
						}),
					),
					has_more: false,
					recommendation_run_id: 'run-final-0003',
				});
				await new Promise((r) => setTimeout(r, 25));
				const afterExactFinalTitlesCount = h.visibleCardTitles().length;
				const afterExactFinalHasLoadMore = [...document.querySelectorAll('button')].some((b) =>
					b.textContent.includes('Load more'),
				);

				// 4) Submit triage actions across SSR Run 1, Mixed Run 2, and Exact-Full Terminal Run 3 cards
				document.querySelector('button[aria-label="Shortlist: SSR Pick 1 by Archive Author"]').click();
				await new Promise((r) => setTimeout(r, 20));
				document.querySelector('button[aria-label="Pass on Mixed Pick 1"]').click();
				await new Promise((r) => setTimeout(r, 20));
				document.querySelector('button[aria-label="Shortlist: Final Pick 1 by Archive Author"]').click();
				await new Promise((r) => setTimeout(r, 20));

				// 5) Defer SSR Pick 2, navigate to History -> Return to Discover -> navigate back to Discover and shortlist it:
				//    its recommendation_run_id was cleared when it left Discover, so re-triaging does not blame run-ssr-0001!
				document.querySelector('[data-book-card="902"] [data-card-action="snooze"]').click();
				await new Promise((r) => setTimeout(r, 20));
				const historyNav = [...document.querySelectorAll('nav[aria-label="Primary navigation"] button')].find((b) =>
					b.textContent.includes('History'),
				);
				historyNav.click();
				await new Promise((r) => setTimeout(r, 20));
				document.querySelector('[data-book-card="902"] [data-card-action="restore"]').click();
				await new Promise((r) => setTimeout(r, 20));

				// Check Shortlist view: non-Discover cards from mixed & zero-exposure pages have NO hidden run_id inputs
				const shortlistNav = [...document.querySelectorAll('nav[aria-label="Primary navigation"] button')].find((b) =>
					b.textContent.includes('Shortlist'),
				);
				shortlistNav.click();
				await new Promise((r) => setTimeout(r, 20));
				const shortlistTitles = h.visibleCardTitles();
				const shortlistHasRunInputs =
					document.querySelectorAll('[data-view="recommendations"] input[name="run_id"]').length > 0;

				// Navigate back to Discover and shortlist the restored SSR Pick 2 -> run_id is null
				const discoverNav = [...document.querySelectorAll('nav[aria-label="Primary navigation"] button')].find((b) =>
					b.textContent.includes('Discover'),
				);
				discoverNav.click();
				await new Promise((r) => setTimeout(r, 20));
				document.querySelector('button[aria-label="Shortlist: SSR Pick 2 by Archive Author"]').click();
				await new Promise((r) => setTimeout(r, 20));

				return {
					fetchLog: [...h.fetchLog],
					afterMixedTitles,
					afterMixedHasLoadMore,
					afterNoExposureTitles,
					afterNoExposureHasLoadMore,
					afterExactFinalTitlesCount,
					afterExactFinalHasLoadMore,
					shortlistTitles,
					shortlistHasRunInputs,
					actionLog: [...h.actionLog],
				};
			} finally {
				window.IntersectionObserver = RealIO;
			}
		})()`);

		expect(continuation.fetchLog).toEqual([
			'/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-ssr-0001',
			'/api/recommendations?status=recommended&limit=8&offset=14&seed_run_id=run-ssr-0001',
			'/api/recommendations?status=recommended&limit=8&offset=16&seed_run_id=run-ssr-0001',
		]);
		expect(continuation.afterMixedTitles).toHaveLength(11);
		expect(continuation.afterMixedHasLoadMore).toBe(true);
		expect(continuation.afterNoExposureTitles).toHaveLength(11);
		expect(continuation.afterNoExposureHasLoadMore).toBe(true);
		expect(continuation.afterExactFinalTitlesCount).toBe(19);
		expect(continuation.afterExactFinalHasLoadMore).toBe(false);
		expect(continuation.shortlistTitles).toEqual(
			expect.arrayContaining([
				'Mixed Shortlist 1',
				'Mixed Waitlist 1',
				'No-Exposure Shortlist 1',
			]),
		);
		expect(continuation.shortlistHasRunInputs).toBe(false);
		expect(continuation.actionLog).toEqual([
			{ action: '?/decide', status: 'saved', id: '901', run_id: 'run-ssr-0001' },
			{ action: '?/decide', status: 'rejected', id: '921', run_id: 'run-mixed-0002' },
			{ action: '?/decide', status: 'saved', id: '941', run_id: 'run-final-0003' },
			{ action: '?/decide', status: 'maybe_later', id: '902', run_id: 'run-ssr-0001' },
			{ action: '?/decide', status: 'recommended', id: '902', run_id: null },
			{ action: '?/decide', status: 'saved', id: '902', run_id: null },
		]);
	});

	it('retains prior Discover genres on untracked metadata reloads, starts cold-start runs when recommendedCandidateCount exceeds zero, and runs one personalization pass on sequential refreshes', async () => {
		const outcome = await session.evaluate<{
			initialGenres: string[];
			afterUntrackedReloadGenres: string[];
			afterUnhydratedGenres: string[];
			afterEmptyPollFetches: string[];
			afterCandidatePollFetches: string[];
			afterCandidatePollTitles: string[];
			afterSyncRefreshFetches: string[];
			afterSyncRefreshTitles: string[];
			afterJobRefreshFetches: string[];
			afterJobRefreshTitles: string[];
		}>(`(async () => {
			const h = window.__harness;
			h.clearLogs();

			// 1) Initial tracked Discover SSR load with deep-catalog genres ('Mystery', 'Science Fiction')
			//    not present on the visible card ('Fantasy' only).
			h.mountScenario('/', {
				recommendation_run_id: 'run-initial-1',
				books: [
					h.makeBook({
						id: 1,
						title: 'Top Fantasy Pick',
						genres: ['Fantasy'],
						recommendation_run_id: 'run-initial-1',
					}),
				],
				recommendations_has_more: true,
				recommendation_genres: ['Fantasy', 'Mystery', 'Science Fiction'],
				recommendedCandidateCount: 25,
				hydrated: { discover: true, saved: false, decisions: false, history: false },
			});
			const initialGenres = h.genreOptions();

			// Untracked metadata-only reload (view=sources -> books: [], recommendation_run_id: '', recommendation_genres: [])
			h.updateData({
				recommendation_run_id: '',
				books: [],
				recommendations_has_more: false,
				recommendation_genres: [],
				recommendedCandidateCount: 25,
				hydrated: { discover: true, saved: false, decisions: false, history: false },
			});
			const afterUntrackedReloadGenres = h.genreOptions();

			// Navigating to an unhydrated Discover payload clears workspaceRecommendationGenres cleanly
			h.updateData({
				recommendation_run_id: '',
				books: [],
				recommendations_has_more: false,
				recommendation_genres: [],
				recommendedCandidateCount: 25,
				hydrated: { discover: false, saved: false, decisions: false, history: false },
			});
			const afterUnhydratedGenres = h.genreOptions();

			// 2) Cold-start empty Discover session: polling with recommendedCandidateCount: 0 stays idle,
			//    then recommendedCandidateCount: 2 triggers a single tracked GET /api/recommendations run.
			h.clearLogs();
			h.mountScenario('/', {
				recommendation_run_id: '',
				books: [],
				recommendations_has_more: false,
				recommendation_genres: [],
				recommendedCandidateCount: 0,
				hydrated: { discover: true, saved: false, decisions: false, history: false },
			});
			await new Promise((r) => setTimeout(r, 20));
			h.updateData({
				recommendation_run_id: '',
				books: [],
				recommendations_has_more: false,
				recommendation_genres: [],
				recommendedCandidateCount: 0,
				hydrated: { discover: true, saved: false, decisions: false, history: false },
			});
			await new Promise((r) => setTimeout(r, 20));
			const afterEmptyPollFetches = [...h.fetchLog];

			const resolveColdStart = h.enqueueDeferredFetch();
			h.updateData({
				recommendation_run_id: '',
				books: [],
				recommendations_has_more: false,
				recommendation_genres: [],
				recommendedCandidateCount: 2,
				hydrated: { discover: true, saved: false, decisions: false, history: false },
			});
			await new Promise((r) => setTimeout(r, 20));
			resolveColdStart({
				items: [
					h.makeBook({
						id: 501,
						title: 'Newly Scored Book',
						genres: ['Science Fiction'],
						recommendation_run_id: 'run-cold-start',
					}),
				],
				has_more: false,
				recommendation_run_id: 'run-cold-start',
			});
			await new Promise((r) => setTimeout(r, 25));
			const afterCandidatePollFetches = [...h.fetchLog];
			const afterCandidatePollTitles = h.visibleCardTitles();

			// 3) Sequential Discover refresh via setPending("sync") on an empty session transitioning
			//    to recommendedCandidateCount > 0 during refreshAll() executes ONE personalization pass.
			h.clearLogs();
			h.mountScenario('/', {
				recommendation_run_id: '',
				books: [],
				recommendations_has_more: false,
				recommendation_genres: [],
				recommendedCandidateCount: 0,
				hydrated: { discover: true, saved: false, decisions: false, history: false },
			});
			await new Promise((r) => setTimeout(r, 20));
			window.__mockRefreshAll = async () => {
				h.updateData({
					recommendation_run_id: '',
					books: [],
					recommendations_has_more: false,
					recommendation_genres: [],
					recommendedCandidateCount: 3,
					hydrated: { discover: true, saved: false, decisions: false, history: false },
				});
			};
			const resolveSyncRun = h.enqueueDeferredFetch();
			const syncForm = document.querySelector('form[action="?/runSync"]');
			syncForm.requestSubmit();
			await new Promise((r) => setTimeout(r, 30));
			resolveSyncRun({
				items: [
					h.makeBook({
						id: 601,
						title: 'Single Pass Sync Pick',
						genres: ['Mystery'],
						recommendation_run_id: 'run-sync-single',
					}),
				],
				has_more: false,
				recommendation_run_id: 'run-sync-single',
			});
			await new Promise((r) => setTimeout(r, 30));
			window.__mockRefreshAll = undefined;
			const afterSyncRefreshFetches = [...h.fetchLog];
			const afterSyncRefreshTitles = h.visibleCardTitles();

			// 4) Settled score job via actionJobCoordinator.refreshDiscoverWorkspace on an empty session
			//    transitioning to recommendedCandidateCount > 0 during refreshAll() executes ONE personalization pass.
			h.clearLogs();
			const scoreJobId = '11111111-1111-4111-8111-111111111111';
			let notifyJobPolled;
			const jobPolled = new Promise((r) => {
				notifyJobPolled = r;
			});
			window.__mockJobHandler = () => {
				notifyJobPolled?.();
				return Promise.resolve(
					new Response(
						JSON.stringify({ id: scoreJobId, kind: 'score', status: 'completed' }),
						{ status: 200, headers: { 'content-type': 'application/json' } },
					),
				);
			};
			window.__mockRefreshAll = async () => {
				h.updateData({
					recommendation_run_id: '',
					books: [],
					recommendations_has_more: false,
					recommendation_genres: [],
					recommendedCandidateCount: 4,
					overviewJobs: {
						active: false,
						sync: false,
						score: false,
						source_ids: [],
						job_ids: [],
						entries: [],
					},
					hydrated: { discover: true, saved: false, decisions: false, history: false },
				});
			};
			const resolveJobRun = h.enqueueDeferredFetch();
			h.mountScenario('/', {
				recommendation_run_id: '',
				books: [],
				recommendations_has_more: false,
				recommendation_genres: [],
				recommendedCandidateCount: 0,
				overviewJobs: {
					active: true,
					sync: false,
					score: true,
					source_ids: [],
					job_ids: [scoreJobId],
					entries: [{ id: scoreJobId, kind: 'score', source_id: null }],
				},
				hydrated: { discover: true, saved: false, decisions: false, history: false },
			});
			await jobPolled;
			await new Promise((r) => setTimeout(r, 30));
			resolveJobRun({
				items: [
					h.makeBook({
						id: 701,
						title: 'Single Pass Job Pick',
						genres: ['Fantasy'],
						recommendation_run_id: 'run-job-single',
					}),
				],
				has_more: false,
				recommendation_run_id: 'run-job-single',
			});
			await new Promise((r) => setTimeout(r, 40));
			window.__mockJobHandler = undefined;
			window.__mockRefreshAll = undefined;
			const afterJobRefreshFetches = [...h.fetchLog];
			const afterJobRefreshTitles = h.visibleCardTitles();

			return {
				initialGenres,
				afterUntrackedReloadGenres,
				afterUnhydratedGenres,
				afterEmptyPollFetches,
				afterCandidatePollFetches,
				afterCandidatePollTitles,
				afterSyncRefreshFetches,
				afterSyncRefreshTitles,
				afterJobRefreshFetches,
				afterJobRefreshTitles,
			};
		})()`);

		expect(outcome.initialGenres).toEqual(['All genres', 'Fantasy', 'Mystery', 'Science Fiction']);
		expect(outcome.afterUntrackedReloadGenres).toEqual([
			'All genres',
			'Fantasy',
			'Mystery',
			'Science Fiction',
		]);
		expect(outcome.afterUnhydratedGenres).toEqual([]);
		expect(outcome.afterEmptyPollFetches).toEqual([]);
		expect(outcome.afterCandidatePollFetches).toEqual([
			'/api/recommendations?status=recommended&limit=24&offset=0',
		]);
		expect(outcome.afterCandidatePollTitles).toEqual(['Newly Scored Book']);
		expect(outcome.afterSyncRefreshFetches).toEqual([
			'/api/recommendations?status=recommended&limit=24&offset=0',
		]);
		expect(outcome.afterSyncRefreshTitles).toEqual(['Single Pass Sync Pick']);
		expect(outcome.afterJobRefreshFetches).toEqual([
			'/api/recommendations?status=recommended&limit=24&offset=0',
		]);
		expect(outcome.afterJobRefreshTitles).toEqual(['Single Pass Job Pick']);
	});
});
