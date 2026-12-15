import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, compileSvelteClientBundle } from '../svelte-dom-test-harness';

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

		// 4. Collapse and re-expand the taste summary panel
		const afterCollapse = await session.evaluate<{
			collapsedExpanded: string | null;
			bodyHidden: boolean;
			reopenedExpanded: string | null;
			bodyRestored: boolean;
		}>(`(async () => {
			const toggle = document.getElementById('reading-history-taste-toggle');
			toggle.click();
			await new Promise((r) => setTimeout(r, 30));
			const collapsedExpanded = toggle.getAttribute('aria-expanded');
			const bodyHidden = !document.getElementById('reading-history-taste-summary-body');

			toggle.click();
			await new Promise((r) => setTimeout(r, 30));
			return {
				collapsedExpanded,
				bodyHidden,
				reopenedExpanded: toggle.getAttribute('aria-expanded'),
				bodyRestored: Boolean(document.getElementById('reading-history-taste-summary-body')),
			};
		})()`);

		expect(afterCollapse.collapsedExpanded).toBe('false');
		expect(afterCollapse.bodyHidden).toBe(true);
		expect(afterCollapse.reopenedExpanded).toBe('true');
		expect(afterCollapse.bodyRestored).toBe(true);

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
			const star5 = document.querySelector('[data-rating-star="history-4-5"]');
			star5.click();
			await new Promise((r) => setTimeout(r, 50));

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
});
