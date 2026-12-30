import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, OPEN_BOOK_DETAILS, compileSvelteClientBundle } from '../svelte-dom-test-harness';

describe('ReadingHistoryPanel taste summary and star-bucket filter in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_taste_summary_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_TasteSummaryHost.svelte': `
					<script lang="ts">
						import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';

						const cacheKey = {};
						const sessionKey = {};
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
							announceActionSuccess={() => {}}
							announceActionError={() => {}}
						/>
					</main>
				`,
				'src/lib/components/reader/__virtual_taste_summary_entry.ts': `
					import { mount } from 'svelte';
					import Host from './__virtual_TasteSummaryHost.svelte';

					let historyGetCount = 0;
					const items = [
						{
							id: 1,
							title: 'The Left Hand of Darkness',
							author: 'Ursula K. Le Guin',
							additional_authors: '',
							rating: 5,
							read_at: '2026-02-14',
							source: 'manual',
							created_at: '2026-02-14T12:00:00Z',
							rank_score: null,
							algorithm_score: 96,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 2,
							title: 'The Dispossessed',
							author: 'Ursula K. Le Guin',
							additional_authors: '',
							rating: 4.75,
							read_at: '2025-11-08',
							source: 'manual',
							created_at: '2025-11-08T12:00:00Z',
							rank_score: null,
							algorithm_score: 94,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 3,
							title: 'Exhalation',
							author: 'Ted Chiang',
							additional_authors: '',
							rating: 4,
							read_at: '2025-05',
							source: 'goodreads_csv',
							created_at: '2025-05-01T12:00:00Z',
							rank_score: null,
							algorithm_score: 91,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 4,
							title: 'Piranesi',
							author: 'Susanna Clarke',
							additional_authors: '',
							rating: 3,
							read_at: '2024',
							source: 'goodreads_csv',
							created_at: '2026-01-01T12:00:00Z',
							rank_score: null,
							algorithm_score: 88,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 5,
							title: 'A Psalm for the Wild-Built',
							author: 'Becky Chambers',
							additional_authors: '',
							rating: null,
							read_at: null,
							source: 'manual',
							created_at: '2026-01-05T12:00:00Z',
							rank_score: null,
							algorithm_score: 85,
							algorithm_explanation: [],
							metadata_confidence: 1,
							completions: [
								{
									id: 501,
									read_at: null,
									rating: null,
									review: '',
									created_at: '2026-01-05T12:00:00Z',
								},
							],
						},
					];

					(window as unknown as Record<string, unknown>).__tasteHarness = {
						getHistoryGetCount: () => historyGetCount,
					};

					window.fetch = async (input, init) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						const method = (init?.method ?? 'GET').toUpperCase();

						if (url.includes('/api/reading-history/scores')) {
							return new Response(JSON.stringify({ scores: [] }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.includes('/api/reading-history') && method === 'GET') {
							historyGetCount += 1;
							return new Response(JSON.stringify({ items }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.includes('/api/reading-history/') && url.endsWith('/rating') && method === 'PUT') {
							const body = JSON.parse(String(init?.body ?? '{}'));
							return new Response(JSON.stringify({ rating: body.rating, source: 'manual' }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						const completionMatch = url.match(/\\/api\\/reading-history\\/(\\d+)\\/completions\\/(\\d+)$/);
						if (completionMatch && method === 'PUT') {
							const readId = Number(completionMatch[1]);
							const completionId = Number(completionMatch[2]);
							const body = JSON.parse(String(init?.body ?? '{}'));
							const target = items.find((entry) => entry.id === readId);
							const updatedCompletion = {
								id: completionId,
								read_at: body.read_at ?? null,
								rating: body.rating ?? null,
								review: body.review ?? '',
								created_at: target?.created_at ?? '2026-01-05T12:00:00Z',
							};
							return new Response(
								JSON.stringify({
									item: {
										...target,
										read_at: body.read_at ?? null,
										source: 'manual',
										completions: [updatedCompletion],
									},
									completion: updatedCompletion,
									job_id: null,
								}),
								{
									status: 200,
									headers: { 'content-type': 'application/json' },
								},
							);
						}
						if (url.includes('/api/reading-history/') && url.endsWith('/read-date') && method === 'PUT') {
							const body = JSON.parse(String(init?.body ?? '{}'));
							return new Response(JSON.stringify({ read_at: body.read_at, source: 'manual' }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						return new Response(JSON.stringify({ ok: true }), {
							status: 200,
							headers: { 'content-type': 'application/json' },
						});
					};

					mount(Host, { target: document.getElementById('app')! });
				`,
			},
		});

		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	it('synchronizes star-band buttons with #reading-history-rating-filter, filters by author and year, collapses, and updates live on inline edits without extra GETs', async () => {
		const initial = await session.evaluate<{
			stats: string;
			cardCount: number;
			getCount: number;
			clearVisible: boolean;
		}>(`(async () => {
			for (let i = 0; i < 40 && !document.querySelector('[data-taste-summary]'); i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			return {
				stats: document.querySelector('[data-taste-summary-stats]')?.textContent?.trim() ?? '',
				cardCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
				getCount: window.__tasteHarness.getHistoryGetCount(),
				clearVisible: Boolean(document.querySelector('[data-clear-taste-filters]')),
			};
		})()`);

		expect(initial.getCount).toBe(1);
		expect(initial.cardCount).toBe(5);
		expect(initial.stats).toContain('5 books read');
		expect(initial.stats).toContain('4 rated');
		expect(initial.stats).toContain('4.2 avg');
		expect(initial.stats).toContain('75% positive');
		expect(initial.clearVisible).toBe(false);

		// 1. Click 5★ star band -> updates #reading-history-rating-filter, sets aria-pressed="true", filters cards
		const afterStarClick = await session.evaluate<{
			ariaPressed: string | null;
			selectValue: string | undefined;
			titles: Array<string | undefined>;
			clearVisible: boolean;
			band4Count: string;
		}>(`(async () => {
			const band5 = document.querySelector('[data-taste-rating-band="5"]');
			band5.click();
			await new Promise((r) => setTimeout(r, 30));
			const titles = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());
			return {
				ariaPressed: band5.getAttribute('aria-pressed'),
				selectValue: document.getElementById('reading-history-rating-filter')?.value,
				titles,
				clearVisible: Boolean(document.querySelector('[data-clear-taste-filters]')),
				band4Count: document.querySelector('[data-taste-rating-band="4"]')?.textContent?.trim() ?? '',
			};
		})()`);

		expect(afterStarClick.ariaPressed).toBe('true');
		expect(afterStarClick.selectValue).toBe('5');
		expect(afterStarClick.titles).toEqual(['The Left Hand of Darkness', 'The Dispossessed']);
		expect(afterStarClick.clearVisible).toBe(true);
		// Overview bars remain computed over full synchronized library
		expect(afterStarClick.band4Count).toContain('1');

		// 2. Changing #reading-history-rating-filter to "4" updates aria-pressed synchronization
		const afterSelectChange = await session.evaluate<{
			band5Pressed: string | null;
			band4Pressed: string | null;
			titles: Array<string | undefined>;
		}>(`(async () => {
			const select = document.getElementById('reading-history-rating-filter');
			select.value = '4';
			select.dispatchEvent(new Event('change', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 30));
			return {
				band5Pressed: document.querySelector('[data-taste-rating-band="5"]')?.getAttribute('aria-pressed'),
				band4Pressed: document.querySelector('[data-taste-rating-band="4"]')?.getAttribute('aria-pressed'),
				titles: Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim()),
			};
		})()`);

		expect(afterSelectChange.band5Pressed).toBe('false');
		expect(afterSelectChange.band4Pressed).toBe('true');
		expect(afterSelectChange.titles).toEqual(['Exhalation']);

		// Clear taste filters restores all 5 books
		const afterClear = await session.evaluate<{
			selectValue: string | undefined;
			cardCount: number;
			clearVisible: boolean;
		}>(`(async () => {
			document.querySelector('[data-clear-taste-filters]').click();
			await new Promise((r) => setTimeout(r, 30));
			return {
				selectValue: document.getElementById('reading-history-rating-filter')?.value,
				cardCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
				clearVisible: Boolean(document.querySelector('[data-clear-taste-filters]')),
			};
		})()`);

		expect(afterClear.selectValue).toBe('all');
		expect(afterClear.cardCount).toBe(5);
		expect(afterClear.clearVisible).toBe(false);

		// 3. Click Top author ("ursula k. le guin") and Year ("2025")
		const afterAuthorAndYear = await session.evaluate<{
			authorPressed: string | null;
			yearPressed: string | null;
			afterAuthorTitles: Array<string | undefined>;
			afterBothTitles: Array<string | undefined>;
			clearVisible: boolean;
			restoredCount: number;
		}>(`(async () => {
			const authorBtn = document.querySelector('[data-taste-author="ursula k. le guin"]');
			authorBtn.click();
			await new Promise((r) => setTimeout(r, 30));
			const afterAuthorTitles = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());

			const yearBtn = document.querySelector('[data-taste-year="2025"]');
			yearBtn.click();
			await new Promise((r) => setTimeout(r, 30));
			const afterBothTitles = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());

			const result = {
				authorPressed: authorBtn.getAttribute('aria-pressed'),
				yearPressed: yearBtn.getAttribute('aria-pressed'),
				afterAuthorTitles,
				afterBothTitles,
				clearVisible: Boolean(document.querySelector('[data-clear-taste-filters]')),
			};

			document.querySelector('[data-clear-taste-filters]').click();
			await new Promise((r) => setTimeout(r, 30));
			return {
				...result,
				restoredCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
			};
		})()`);

		expect(afterAuthorAndYear.authorPressed).toBe('true');
		expect(afterAuthorAndYear.yearPressed).toBe('true');
		expect(afterAuthorAndYear.afterAuthorTitles).toEqual(['The Left Hand of Darkness', 'The Dispossessed']);
		expect(afterAuthorAndYear.afterBothTitles).toEqual(['The Dispossessed']);
		expect(afterAuthorAndYear.clearVisible).toBe(true);
		expect(afterAuthorAndYear.restoredCount).toBe(5);

		// 4. Stats has its own tab, and a filter picked there leads back to the matching books
		const statsFlow = await session.evaluate<{
			booksFirst: boolean;
			statsShown: boolean;
			showLabel: string;
			booksShownAgain: boolean;
			activeId: string;
		}>(`(async () => {
			const stats = document.querySelector('[data-history-stats]');
			const books = document.querySelector('[data-history-books]');
			const booksFirst = !books.hidden && stats.hidden;
			document.getElementById('reading-history-tab-stats').click();
			await new Promise((r) => setTimeout(r, 30));
			const statsShown = books.hidden && !stats.hidden;
			document.querySelector('[data-taste-year="2025"]').click();
			await new Promise((r) => setTimeout(r, 30));
			const showButton = document.querySelector('[data-show-filtered-books]');
			const showLabel = showButton.textContent.replace(/\\s+/g, ' ').trim();
			showButton.click();
			await new Promise((r) => setTimeout(r, 30));
			const booksShownAgain = !books.hidden && stats.hidden;
			const activeId = document.activeElement?.id ?? '';
			document.querySelector('[data-clear-stats-filters]').click();
			await new Promise((r) => setTimeout(r, 30));
			return { booksFirst, statsShown, showLabel, booksShownAgain, activeId };
		})()`);
		expect(statsFlow).toMatchObject({
			booksFirst: true,
			statsShown: true,
			booksShownAgain: true,
			activeId: 'reading-history-tab-books',
		});
		expect(statsFlow.showLabel).toMatch(/^Show \d+ books?$/);

		// 5. Inline rating edit (book 4 Piranesi from 3 -> 5) and inline date edit (book 5 Undated -> 2026-03-01)
		// update summary immediately with zero extra GET /api/reading-history requests
		const afterInlineEdits = await session.evaluate<{
			stats: string;
			band5Text: string;
			band3Text: string;
			year2026Text: string;
			undatedExists: boolean;
			getCount: number;
		}>(`(async () => {
			${OPEN_BOOK_DETAILS}
			await openDetails(4);
			const star5 = document.querySelector('[data-rating-star="history-4-5"]');
			star5.click();
			await new Promise((r) => setTimeout(r, 50));

			await openDetails(5);
			document.querySelector('[data-read-history-toggle="5"]').click();
			await new Promise((r) => setTimeout(r, 20));
			document.querySelector('[data-edit-completion="501"]').click();
			await new Promise((r) => setTimeout(r, 20));
			const dateInput = document.getElementById('edit-completion-date-5-501');
			dateInput.value = '2026-03-01';
			dateInput.dispatchEvent(new Event('input', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 20));
			document.querySelector('[data-save-edit-completion="501"]').click();
			await new Promise((r) => setTimeout(r, 60));

			return {
				stats: document.querySelector('[data-taste-summary-stats]')?.textContent?.trim() ?? '',
				band5Text: document.querySelector('[data-taste-rating-band="5"]')?.textContent?.trim() ?? '',
				band3Text: document.querySelector('[data-taste-rating-band="3"]')?.textContent?.trim() ?? '',
				year2026Text: document.querySelector('[data-taste-year="2026"]')?.textContent?.trim() ?? '',
				undatedExists: Boolean(document.querySelector('[data-taste-year="undated"]')),
				getCount: window.__tasteHarness.getHistoryGetCount(),
			};
		})()`);

		expect(afterInlineEdits.getCount).toBe(1);
		expect(afterInlineEdits.stats).toContain('4.7 avg');
		expect(afterInlineEdits.stats).toContain('100% positive');
		expect(afterInlineEdits.band5Text).toContain('3');
		expect(afterInlineEdits.band3Text).toContain('0');
		expect(afterInlineEdits.year2026Text).toContain('2');
		expect(afterInlineEdits.undatedExists).toBe(false);
	});

	it('keeps Books filters, the Tools panel, tab panels and empty results consistent', async () => {
		const result = await session.evaluate<Record<string, unknown>>(`(async () => {
			const wait = () => new Promise((r) => setTimeout(r, 300));
			const q = (s) => document.querySelector(s);
			const click = async (s) => { q(s).click(); await wait(); };
			const rating = q('#reading-history-rating-filter');
			const setRating = async (value) => {
				rating.value = value;
				rating.dispatchEvent(new Event('change', { bubbles: true }));
				await wait();
			};

			// The earlier test leaves a book's details open.
			q('[data-book-details-close]')?.click();
			await wait();

			const tabPanels = [...document.querySelectorAll('[role="tablist"][aria-label="Reading history sections"] [role="tab"]')]
				.map((tab) => document.getElementById(tab.getAttribute('aria-controls'))?.getAttribute('aria-labelledby') === tab.id);

			await setRating('rated');
			await click('#reading-history-tab-stats');
			await click('[data-taste-year="2025"]');
			await click('#reading-history-tab-books');
			await click('[data-clear-stats-filters]');
			const ratingKept = rating.value;

			const tools = q('[data-reading-history-tools-toggle]');
			await click('[data-reading-history-tools-toggle]');
			await click('[data-reading-history-metadata-audit-toggle]');
			await click('[data-reading-history-missing-pill="any"]');
			await click('[data-reading-history-clear-missing-filter]');
			const openAfterShowAll = !!q('#reading-history-tools');
			await click('[data-reading-history-missing-pill="any"]');
			await click('[data-reading-history-tools-toggle]');
			await wait();
			const closed = tools.getAttribute('aria-expanded') === 'false' && !q('#reading-history-tools');

			await setRating('1');
			return {
				tabPanels,
				ratingKept,
				openAfterShowAll,
				closed,
				noMatches: !!q('[data-clear-filters]'),
				booksChallenges: !!q('[data-history-books] #reading-challenges-toggle'),
				challengeCopies: document.querySelectorAll('#reading-challenges-toggle').length,
			};
		})()`);
		expect(result).toEqual({
			tabPanels: [true, true],
			ratingKept: 'rated',
			openAfterShowAll: true,
			closed: true,
			noMatches: true,
			booksChallenges: false,
			challengeCopies: 1,
		});
	});
});

describe('ReadingHistoryPanel year-scoped taste stats, book length, and top genres in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_taste_year_scope_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_TasteYearScopeHost.svelte': `
					<script lang="ts">
						import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';

						const cacheKey = {};
						const sessionKey = {};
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
							announceActionSuccess={() => {}}
							announceActionError={() => {}}
						/>
					</main>
				`,
				'src/lib/components/reader/__virtual_taste_year_scope_entry.ts': `
					import { mount } from 'svelte';
					import Host from './__virtual_TasteYearScopeHost.svelte';

					let historyGetCount = 0;
					const items = [
						{
							id: 11,
							title: 'The Left Hand of Darkness',
							author: 'Ursula K. Le Guin',
							additional_authors: '',
							rating: 5,
							read_at: '2025-02-28',
							source: 'manual',
							created_at: '2025-02-28T12:00:00Z',
							page_count: 304,
							genres: ['Science Fiction', 'Classic Literature'],
							rank_score: null,
							algorithm_score: 96,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 12,
							title: 'Dune',
							author: 'Frank Herbert',
							additional_authors: '',
							rating: 4.5,
							read_at: '2025-06-12',
							source: 'manual',
							created_at: '2025-06-12T12:00:00Z',
							page_count: 688,
							genres: ['Science Fiction'],
							rank_score: null,
							algorithm_score: 94,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 13,
							title: 'Piranesi',
							author: 'Susanna Clarke',
							additional_authors: '',
							rating: 4,
							read_at: '2025-03-14',
							source: 'goodreads_csv',
							created_at: '2025-03-14T12:00:00Z',
							page_count: 245,
							genres: ['Fantasy'],
							rank_score: null,
							algorithm_score: 92,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 14,
							title: 'Wolf Hall',
							author: 'Hilary Mantel',
							additional_authors: '',
							rating: 4.5,
							read_at: '2024-09-10',
							source: 'goodreads_csv',
							created_at: '2024-09-10T12:00:00Z',
							page_count: 604,
							genres: ['Historical Fiction'],
							rank_score: null,
							algorithm_score: 90,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 15,
							title: 'Undated Essay Collection',
							author: 'Joan Didion',
							additional_authors: '',
							rating: null,
							read_at: null,
							source: 'manual',
							created_at: '2025-01-01T12:00:00Z',
							page_count: null,
							genres: [],
							rank_score: null,
							algorithm_score: 85,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
					];

					(window as unknown as Record<string, unknown>).__tasteYearHarness = {
						getHistoryGetCount: () => historyGetCount,
					};

					window.fetch = async (input, init) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						const method = (init?.method ?? 'GET').toUpperCase();
						if (url.includes('/api/reading-history/scores')) {
							return new Response(JSON.stringify({ scores: [] }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.includes('/api/reading-history') && method === 'GET') {
							historyGetCount += 1;
							return new Response(JSON.stringify({ items }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						return new Response(JSON.stringify({ ok: true }), {
							status: 200,
							headers: { 'content-type': 'application/json' },
						});
					};

					mount(Host, { target: document.getElementById('app')! });
				`,
			},
		});

		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	it('scopes header stats, lengths, genres, and authors to the selected year while keeping all years visible and supports length/genre filtering', async () => {
		const initial = await session.evaluate<{
			scope: string;
			stats: string;
			yearCount: number;
			getCount: number;
		}>(`(async () => {
			for (let i = 0; i < 40 && !document.querySelector('[data-taste-summary]'); i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			return {
				scope: document.querySelector('[data-taste-scope]')?.textContent?.trim() ?? '',
				stats: document.querySelector('[data-taste-summary-stats]')?.textContent?.trim() ?? '',
				yearCount: document.querySelectorAll('[data-taste-year]').length,
				getCount: window.__tasteYearHarness.getHistoryGetCount(),
			};
		})()`);

		expect(initial.getCount).toBe(1);
		expect(initial.scope).toBe('All time');
		expect(initial.stats).toContain('5 books read');
		expect(initial.stats).toContain('1,841 pages (4 of 5)');
		expect(initial.stats).toContain('460 avg pages');
		expect(initial.yearCount).toBe(3); // 2025, 2024, Undated

		// Select 2025 -> header & all breakdown sections update for 2025 while Books by year keeps all 3 rows
		const scoped2025 = await session.evaluate<{
			scope: string;
			stats: string;
			yearCount: number;
			longCount: string;
			genreKeys: string[];
			authorKeys: string[];
			titles: Array<string | undefined>;
			getCount: number;
		}>(`(async () => {
			document.querySelector('[data-taste-year="2025"]').click();
			await new Promise((r) => setTimeout(r, 30));
			return {
				scope: document.querySelector('[data-taste-scope]')?.textContent?.trim() ?? '',
				stats: document.querySelector('[data-taste-summary-stats]')?.textContent?.trim() ?? '',
				yearCount: document.querySelectorAll('[data-taste-year]').length,
				longCount: document.querySelector('[data-taste-length="long"]')?.textContent?.trim() ?? '',
				genreKeys: Array.from(document.querySelectorAll('[data-taste-genre]')).map((el) => el.getAttribute('data-taste-genre') ?? ''),
				authorKeys: Array.from(document.querySelectorAll('[data-taste-author]')).map((el) => el.getAttribute('data-taste-author') ?? ''),
				titles: Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim()),
				getCount: window.__tasteYearHarness.getHistoryGetCount(),
			};
		})()`);

		expect(scoped2025.getCount).toBe(1);
		expect(scoped2025.scope).toBe('2025');
		expect(scoped2025.stats).toContain('3 books read');
		expect(scoped2025.stats).toContain('1,237 pages');
		expect(scoped2025.stats).not.toContain('(3 of 3)');
		expect(scoped2025.stats).toContain('412 avg pages');
		expect(scoped2025.yearCount).toBe(3);
		expect(scoped2025.longCount).toContain('1');
		expect(scoped2025.genreKeys).toContain('science fiction');
		expect(scoped2025.genreKeys).not.toContain('historical fiction');
		expect(scoped2025.authorKeys).not.toContain('hilary mantel');
		expect(scoped2025.titles).toHaveLength(3);

		// Click Long (500p+) and Science Fiction inside 2025
		const filtered = await session.evaluate<{
			lengthPressed: string | null;
			genrePressed: string | null;
			titlesAfterLength: Array<string | undefined>;
			titlesAfterGenre: Array<string | undefined>;
			restoredScope: string;
			restoredCount: number;
		}>(`(async () => {
			const longBtn = document.querySelector('[data-taste-length="long"]');
			longBtn.click();
			await new Promise((r) => setTimeout(r, 30));
			const titlesAfterLength = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());

			const sciFiBtn = document.querySelector('[data-taste-genre="science fiction"]');
			sciFiBtn.click();
			await new Promise((r) => setTimeout(r, 30));
			const titlesAfterGenre = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());

			const lengthPressed = longBtn.getAttribute('aria-pressed');
			const genrePressed = sciFiBtn.getAttribute('aria-pressed');

			document.querySelector('[data-clear-taste-filters]').click();
			await new Promise((r) => setTimeout(r, 30));
			return {
				lengthPressed,
				genrePressed,
				titlesAfterLength,
				titlesAfterGenre,
				restoredScope: document.querySelector('[data-taste-scope]')?.textContent?.trim() ?? '',
				restoredCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
			};
		})()`);

		expect(filtered.lengthPressed).toBe('true');
		expect(filtered.genrePressed).toBe('true');
		expect(filtered.titlesAfterLength).toEqual(['Dune']);
		expect(filtered.titlesAfterGenre).toEqual(['Dune']);
		expect(filtered.restoredScope).toBe('All time');
		expect(filtered.restoredCount).toBe(5);
	});
});

describe('ReadingHistoryPanel genre ratings and interactive mood/pace cards in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_taste_mood_pace_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_TasteMoodPaceHost.svelte': `
					<script lang="ts">
						import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';

						const cacheKey = {};
						const sessionKey = {};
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
							announceActionSuccess={() => {}}
							announceActionError={() => {}}
						/>
					</main>
				`,
				'src/lib/components/reader/__virtual_taste_mood_pace_entry.ts': `
					import { mount } from 'svelte';
					import Host from './__virtual_TasteMoodPaceHost.svelte';

					const items = [
						{
							id: 1,
							title: 'The Left Hand of Darkness',
							author: 'Ursula K. Le Guin',
							additional_authors: '',
							rating: 5,
							read_at: '2026-02-14',
							page_count: 304,
							genres: ['Science Fiction'],
							book_format: 'print',
							moods: ['reflective', 'hopeful'],
							pace: 'slow',
							source: 'manual',
							created_at: '2026-02-14T12:00:00Z',
							rank_score: null,
							algorithm_score: 96,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 2,
							title: 'Project Hail Mary',
							author: 'Andy Weir',
							additional_authors: '',
							rating: 4,
							read_at: '2026-03-10',
							page_count: 496,
							genres: ['Science Fiction'],
							book_format: 'audiobook',
							moods: ['adventurous', 'hopeful'],
							pace: 'fast',
							source: 'manual',
							created_at: '2026-03-10T12:00:00Z',
							rank_score: null,
							algorithm_score: 92,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 3,
							title: 'Unrated Cozy Mystery',
							author: 'Cozy Author',
							additional_authors: '',
							rating: null,
							read_at: '2026-04-01',
							page_count: 240,
							genres: ['Mystery'],
							book_format: 'ebook',
							moods: ['relaxing'],
							pace: 'medium',
							source: 'manual',
							created_at: '2026-04-01T12:00:00Z',
							rank_score: null,
							algorithm_score: 85,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
					];

					window.fetch = async (input, init) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						const method = (init?.method ?? 'GET').toUpperCase();
						if (url.includes('/api/reading-history/scores')) {
							return new Response(JSON.stringify({ scores: [] }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.includes('/api/reading-history') && method === 'GET') {
							return new Response(JSON.stringify({ items }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						return new Response(JSON.stringify({ ok: true }), {
							status: 200,
							headers: { 'content-type': 'application/json' },
						});
					};

					mount(Host, { target: document.getElementById('app')! });
				`,
			},
		});

		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	it('renders genre mean ratings and synchronizes interactive mood and pace bars with existing filter pills', async () => {
		const initial = await session.evaluate<{
			sciFiText: string;
			mysteryText: string;
			hopefulText: string;
			relaxingText: string;
			slowText: string;
		}>(`(async () => {
			for (let i = 0; i < 40 && !document.querySelector('[data-taste-mood="hopeful"]'); i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			document.querySelector('[data-reading-history-more-filters]').click();
			await new Promise((r) => setTimeout(r, 30));
			return {
				sciFiText: document.querySelector('[data-taste-genre="science fiction"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
				mysteryText: document.querySelector('[data-taste-genre="mystery"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
				hopefulText: document.querySelector('[data-taste-mood="hopeful"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
				relaxingText: document.querySelector('[data-taste-mood="relaxing"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
				slowText: document.querySelector('[data-taste-pace-bucket="slow"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
			};
		})()`);

		expect(initial.sciFiText).toContain('2 · 4.5★');
		expect(initial.mysteryText).toContain('1 · Unrated');
		expect(initial.hopefulText).toContain('2 · 4.5★');
		expect(initial.relaxingText).toContain('1 · Unrated');
		expect(initial.slowText).toContain('1 · 5.0★');

		const afterFilters = await session.evaluate<{
			moodBarPressed: string | null;
			moodPillPressed: string | null;
			titlesAfterMood: Array<string | undefined>;
			paceBarPressed: string | null;
			pacePillPressed: string | null;
			titlesAfterPace: Array<string | undefined>;
			titlesAfterClear: Array<string | undefined>;
		}>(`(async () => {
			const hopefulBar = document.querySelector('[data-taste-mood="hopeful"]');
			hopefulBar.click();
			await new Promise((r) => setTimeout(r, 30));
			const moodBarPressed = hopefulBar.getAttribute('aria-pressed');
			const moodPillPressed = document.querySelector('[data-reading-history-mood-pill="hopeful"]')?.getAttribute('aria-pressed') ?? null;
			const titlesAfterMood = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());

			const slowBar = document.querySelector('[data-taste-pace-bucket="slow"]');
			slowBar.click();
			await new Promise((r) => setTimeout(r, 30));
			const paceBarPressed = slowBar.getAttribute('aria-pressed');
			const pacePillPressed = document.querySelector('[data-reading-history-pace-pill="slow"]')?.getAttribute('aria-pressed') ?? null;
			const titlesAfterPace = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());

			document.querySelector('[data-clear-taste-filters]').click();
			await new Promise((r) => setTimeout(r, 30));
			const titlesAfterClear = Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim());

			return {
				moodBarPressed,
				moodPillPressed,
				titlesAfterMood,
				paceBarPressed,
				pacePillPressed,
				titlesAfterPace,
				titlesAfterClear,
			};
		})()`);

		expect(afterFilters.moodBarPressed).toBe('true');
		expect(afterFilters.moodPillPressed).toBe('true');
		expect(afterFilters.titlesAfterMood).toHaveLength(2);
		expect(afterFilters.paceBarPressed).toBe('true');
		expect(afterFilters.pacePillPressed).toBe('true');
		expect(afterFilters.titlesAfterPace).toEqual(['The Left Hand of Darkness']);
		expect(afterFilters.titlesAfterClear).toHaveLength(3);
	});
});

describe('ReadingHistoryPanel World & translation coverage unread countries jump', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_unread_countries_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_UnreadCountriesHost.svelte': `
					<script lang="ts">
						import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';

						const cacheKey = {};
						const sessionKey = {};
						let jumpCount = $state(0);
					</script>

					<main>
						<div data-jump-count={jumpCount}></div>
						<ReadingHistoryPanel
							{cacheKey}
							{sessionKey}
							isOpen={true}
							serverHistory={[]}
							decisionsSearch=""
							browserTimeZone="UTC"
							profileHeaders={{}}
							announceActionSuccess={() => {}}
							announceActionError={() => {}}
							onDiscoverUnreadCountries={() => {
								jumpCount += 1;
							}}
						/>
					</main>
				`,
				'src/lib/components/reader/__virtual_unread_countries_entry.ts': `
					import { mount } from 'svelte';
					import Host from './__virtual_UnreadCountriesHost.svelte';

					const items = [
						{
							id: 1,
							title: 'The Memory Police',
							author: 'Yoko Ogawa',
							additional_authors: '',
							rating: 5,
							read_at: '2026-02-14',
							country: 'Japan',
							original_language: 'Japanese',
							translator: 'Stephen Snyder',
							source: 'manual',
							created_at: '2026-02-14T12:00:00Z',
							rank_score: null,
							algorithm_score: 96,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
					];

					window.fetch = async (input) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						if (url.includes('/api/reading-history/scores')) {
							return new Response(JSON.stringify({ scores: [] }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.includes('/api/reading-history')) {
							return new Response(JSON.stringify({ items }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						return new Response(JSON.stringify({ ok: true }), {
							status: 200,
							headers: { 'content-type': 'application/json' },
						});
					};

					mount(Host, { target: document.getElementById('app')! });
				`,
			},
		});

		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	it('renders Discover unread countries inside World & translation coverage and triggers onDiscoverUnreadCountries on click', async () => {
		const result = await session.evaluate<{
			buttonText: string;
			jumpCountBefore: string | null;
			jumpCountAfter: string | null;
		}>(`(async () => {
			for (let i = 0; i < 40 && !document.querySelector('[data-taste-world-coverage] [data-discover-unread-countries-btn]'); i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			const btn = document.querySelector('[data-taste-world-coverage] [data-discover-unread-countries-btn]');
			const jumpCountBefore = document.querySelector('[data-jump-count]')?.getAttribute('data-jump-count') ?? null;
			btn?.click();
			await new Promise((r) => setTimeout(r, 30));
			const jumpCountAfter = document.querySelector('[data-jump-count]')?.getAttribute('data-jump-count') ?? null;
			return {
				buttonText: btn?.textContent?.trim() ?? '',
				jumpCountBefore,
				jumpCountAfter,
			};
		})()`);

		expect(result.buttonText).toBe('Discover unread countries');
		expect(result.jumpCountBefore).toBe('0');
		expect(result.jumpCountAfter).toBe('1');
	});
});
