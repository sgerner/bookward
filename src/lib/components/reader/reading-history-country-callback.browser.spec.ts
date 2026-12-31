import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	OPEN_BOOK_DETAILS,
	compileSvelteClientBundle,
} from '../svelte-dom-test-harness';

describe('ReadingHistoryPanel onHistoryCountriesChanged notifications in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_country_callback_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_CountryCallbackHost.svelte': `
					<script lang="ts">
						import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';

						const cacheKey = {};
						const sessionKey = {};
						const countryEvents: Array<Array<{ id: number; country: string | null }>> = [];
						const announcements: Array<{ kind: string; message: string }> = [];

						(window as unknown as Record<string, unknown>).__countryCallbacks = {
							getCountryEvents: () => countryEvents.map((batch) => batch.map((entry) => ({ ...entry }))),
							clearCountryEvents: () => {
								countryEvents.length = 0;
							},
							getAnnouncements: () => announcements.map((entry) => ({ ...entry })),
						};
					</script>

					<main>
						<h1 data-view-heading tabindex="-1">Read history</h1>
						<ReadingHistoryPanel
							{cacheKey}
							{sessionKey}
							isOpen={true}
							serverHistory={[]}
							decisionsSearch=""
							browserTimeZone="UTC"
							profileHeaders={{}}
							announceActionSuccess={(message) => {
								announcements.push({ kind: 'success', message });
							}}
							announceActionError={(message) => {
								announcements.push({ kind: 'error', message });
							}}
							onHistoryCountriesChanged={(updates) => {
								countryEvents.push(updates.map((entry) => ({ ...entry })));
							}}
						/>
					</main>
				`,
				'src/lib/components/reader/__virtual_country_callback_entry.ts': `
					import { mount } from 'svelte';
					import Host from './__virtual_CountryCallbackHost.svelte';

					const items = [
						{
							id: 1,
							title: 'The Memory Police',
							author: 'Yoko Ogawa',
							additional_authors: '',
							rating: 5,
							read_at: '2026-02-14',
							source: 'manual',
							created_at: '2026-02-14T12:00:00Z',
							review: '',
							tags: [],
							country: null as string | null,
							original_language: 'Japanese' as string | null,
							exclude_from_recommendations: false,
							rank_score: null,
							algorithm_score: 50.0,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 2,
							title: 'Piranesi',
							author: 'Susanna Clarke',
							additional_authors: '',
							rating: 4.5,
							read_at: '2025-11-08',
							source: 'manual',
							created_at: '2025-11-08T12:00:00Z',
							review: '',
							tags: [],
							country: 'United Kingdom' as string | null,
							original_language: 'English' as string | null,
							exclude_from_recommendations: false,
							rank_score: null,
							algorithm_score: 50.0,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
					];

					window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
						const url = typeof input === 'string' ? input : input.toString();
						const method = (init?.method ?? 'GET').toUpperCase();

						if (url.startsWith('/api/reading-history/scores')) {
							return new Response(JSON.stringify({ scores: {} }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.startsWith('/api/reading-history/started-series')) {
							return new Response(JSON.stringify({ series: [] }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.startsWith('/api/reading-history/duplicates')) {
							return new Response(JSON.stringify({ groups: [] }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url === '/api/reading-history' && method === 'GET') {
							return new Response(JSON.stringify({ items }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url === '/api/reading-history/bulk-edit' && method === 'POST') {
							const body = JSON.parse(String(init?.body ?? '{}')) as {
								ids?: number[];
								country?: string | null;
								restore_items?: Array<{ id: number; country?: string | null }>;
							};
							if (Array.isArray(body.restore_items)) {
								const restored = body.restore_items.map((restore) => {
									const target = items.find((entry) => entry.id === restore.id)!;
									const previousCountry = target.country;
									if (Object.prototype.hasOwnProperty.call(restore, 'country')) {
										target.country = restore.country ?? null;
									}
									return {
										id: target.id,
										tags: target.tags,
										exclude_from_recommendations: target.exclude_from_recommendations,
										original_language: target.original_language,
										country: target.country,
										previous_country: previousCountry,
										source: target.source,
										changed: true,
									};
								});
								return new Response(
									JSON.stringify({ items: restored, updated: restored.length, capped_count: 0 }),
									{ status: 200, headers: { 'content-type': 'application/json' } },
								);
							}
							const targetIds = Array.isArray(body.ids) ? body.ids : [];
							const updatedItems = targetIds.map((id) => {
								const target = items.find((entry) => entry.id === id)!;
								const previousCountry = target.country;
								const changed = Object.prototype.hasOwnProperty.call(body, 'country')
									? target.country !== (body.country ?? null)
									: false;
								if (Object.prototype.hasOwnProperty.call(body, 'country')) {
									target.country = body.country ?? null;
								}
								return {
									id: target.id,
									tags: target.tags,
									exclude_from_recommendations: target.exclude_from_recommendations,
									original_language: target.original_language,
									country: target.country,
									previous_country: previousCountry,
									source: target.source,
									changed,
								};
							});
							return new Response(
								JSON.stringify({
									items: updatedItems,
									updated: updatedItems.filter((entry) => entry.changed).length,
									capped_count: 0,
								}),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						const match = url.match(/\\/api\\/reading-history\\/(\\d+)$/);
						if (match && method === 'PUT') {
							const id = Number(match[1]);
							const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
							const target = items.find((entry) => entry.id === id)!;
							if (Object.prototype.hasOwnProperty.call(body, 'country')) {
								target.country = (body.country as string | null) ?? null;
							}
							if (Object.prototype.hasOwnProperty.call(body, 'original_language')) {
								target.original_language = (body.original_language as string | null) ?? null;
							}
							return new Response(
								JSON.stringify({
									item: {
										id: target.id,
										country: target.country,
										original_language: target.original_language,
										source: target.source,
									},
								}),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						throw new Error('Unexpected fetch: ' + method + ' ' + url);
					};

					mount(Host, { target: document.getElementById('app')! });
				`,
			},
		});

		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
		await session.evaluate(`(async () => {
			for (let i = 0; i < 60 && document.querySelectorAll('section[aria-label="Read books"] article').length !== 2; i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
		})()`);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	it('notifies onHistoryCountriesChanged for single-read country edits, skips non-country edits, and notifies on bulk country edits and undo', async () => {
		const singleReadResult = await session.evaluate<{
			afterSet: Array<Array<{ id: number; country: string | null }>>;
			afterLanguageEdit: Array<Array<{ id: number; country: string | null }>>;
			afterClear: Array<Array<{ id: number; country: string | null }>>;
		}>(`(async () => {
			${OPEN_BOOK_DETAILS}
			const callbacks = window.__countryCallbacks;
			callbacks.clearCountryEvents();

			await openDetails(1);
			const countryInput = document.querySelector('[data-read-country-input="1"]');
			countryInput.value = 'Japan';
			countryInput.dispatchEvent(new Event('change', { bubbles: true }));
			for (let i = 0; i < 40 && callbacks.getCountryEvents().length < 1; i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			const afterSet = callbacks.getCountryEvents();

			// Non-country metadata edit should not trigger onHistoryCountriesChanged
			const languageInput = document.querySelector('[data-read-language-input="1"]');
			languageInput.value = 'French';
			languageInput.dispatchEvent(new Event('change', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 120));
			const afterLanguageEdit = callbacks.getCountryEvents();

			// Clearing country should notify with null
			countryInput.value = '';
			countryInput.dispatchEvent(new Event('change', { bubbles: true }));
			for (let i = 0; i < 40 && callbacks.getCountryEvents().length < 2; i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			const afterClear = callbacks.getCountryEvents();

			document.querySelector('[data-book-details-close]').click();
			return { afterSet, afterLanguageEdit, afterClear };
		})()`);

		expect(singleReadResult.afterSet).toEqual([[{ id: 1, country: 'Japan' }]]);
		expect(singleReadResult.afterLanguageEdit).toEqual([
			[{ id: 1, country: 'Japan' }],
		]);
		expect(singleReadResult.afterClear).toEqual([
			[{ id: 1, country: 'Japan' }],
			[{ id: 1, country: null }],
		]);

		const bulkResult = await session.evaluate<{
			afterBulkSet: Array<Array<{ id: number; country: string | null }>>;
			afterBulkUndo: Array<Array<{ id: number; country: string | null }>>;
		}>(`(async () => {
			const callbacks = window.__countryCallbacks;
			callbacks.clearCountryEvents();

			document.querySelector('[data-history-select-toggle]').click();
			await new Promise((r) => setTimeout(r, 25));
			document.querySelector('[data-history-select-checkbox="1"]').click();
			document.querySelector('[data-history-select-checkbox="2"]').click();
			await new Promise((r) => setTimeout(r, 25));

			const bulkInput = document.querySelector('[data-history-bulk-country-input]');
			bulkInput.value = 'Brazil';
			bulkInput.dispatchEvent(new Event('input', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 25));
			document.querySelector('[data-history-bulk-country-btn]').click();
			for (let i = 0; i < 40 && callbacks.getCountryEvents().length < 1; i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			const afterBulkSet = callbacks.getCountryEvents();

			document.querySelector('[data-history-bulk-undo-btn]').click();
			for (let i = 0; i < 40 && callbacks.getCountryEvents().length < 2; i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
			const afterBulkUndo = callbacks.getCountryEvents();

			return { afterBulkSet, afterBulkUndo };
		})()`);

		expect(bulkResult.afterBulkSet).toEqual([
			[
				{ id: 1, country: 'Brazil' },
				{ id: 2, country: 'Brazil' },
			],
		]);
		expect(bulkResult.afterBulkUndo).toEqual([
			[
				{ id: 1, country: 'Brazil' },
				{ id: 2, country: 'Brazil' },
			],
			[
				{ id: 1, country: null },
				{ id: 2, country: 'United Kingdom' },
			],
		]);
	});
});
