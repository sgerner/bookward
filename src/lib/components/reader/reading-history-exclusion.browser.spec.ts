import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, compileSvelteClientBundle } from '../svelte-dom-test-harness';

describe('ReadingHistoryPanel per-read recommendation exclusion in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/reader/__virtual_exclusion_entry.ts',
			files: {
				'src/lib/components/reader/__virtual_ExclusionHost.svelte': `
					<script lang="ts">
						import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';

						const cacheKey = {};
						const sessionKey = {};
						let mounted = $state(true);
						const announcements: Array<{ kind: string; message: string }> = [];
						const queuedJobs: string[] = [];

						(window as unknown as Record<string, unknown>).__exclusionCallbacks = {
							getAnnouncements: () => announcements.map((entry) => ({ ...entry })),
							getQueuedJobs: () => [...queuedJobs],
							setMounted: (next: boolean) => {
								mounted = next;
							},
						};
					</script>

					<main>
						<h1 data-view-heading tabindex="-1">Read history</h1>
						{#if mounted}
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
								onScoreJobQueued={(_key, payload) => {
									const jobId =
										payload && typeof payload === 'object' && 'job_id' in payload
											? String((payload as { job_id?: string | null }).job_id ?? '')
											: '';
									if (jobId) queuedJobs.push(jobId);
								}}
							/>
						{/if}
					</main>
				`,
				'src/lib/components/reader/__virtual_exclusion_entry.ts': `
					import { mount } from 'svelte';
					import Host from './__virtual_ExclusionHost.svelte';

					let failNextPut = false;
					let holdNextPut = false;
					let releaseHeldPut: (() => void) | null = null;
					let scoreFetchCount = 0;
					const putBodies: Array<{ url: string; body: Record<string, unknown> }> = [];

					const items = [
						{
							id: 1,
							title: 'Piranesi',
							author: 'Susanna Clarke',
							additional_authors: '',
							rating: 4.5,
							read_at: '2026-02-14',
							source: 'manual',
							created_at: '2026-02-14T12:00:00Z',
							review: 'Luminous labyrinth.',
							exclude_from_recommendations: false,
							rank_score: null,
							algorithm_score: 50.0,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 2,
							title: 'Sea of Tranquility',
							author: 'Emily St. John Mandel',
							additional_authors: '',
							rating: 5,
							read_at: '2025-11-08',
							source: 'manual',
							created_at: '2025-11-08T12:00:00Z',
							review: '',
							exclude_from_recommendations: true,
							rank_score: null,
							algorithm_score: 50.0,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
						{
							id: 3,
							title: 'The Fifth Season',
							author: 'N. K. Jemisin',
							additional_authors: '',
							rating: 5,
							read_at: '2025-05',
							source: 'goodreads_csv',
							created_at: '2025-05-01T12:00:00Z',
							review: '',
							exclude_from_recommendations: false,
							rank_score: null,
							algorithm_score: 50.0,
							algorithm_explanation: [],
							metadata_confidence: 1,
						},
					];

					(window as unknown as Record<string, unknown>).__exclusionHarness = {
						setFailNextPut: (value: boolean) => {
							failNextPut = value;
						},
						setHoldNextPut: (value: boolean) => {
							holdNextPut = value;
						},
						releaseHeldPut: () => {
							const fn = releaseHeldPut;
							releaseHeldPut = null;
							fn?.();
						},
						getPutBodies: () => putBodies,
						getScoreFetchCount: () => scoreFetchCount,
					};

					window.fetch = async (input, init) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						const method = (init?.method ?? 'GET').toUpperCase();

						if (url.includes('/api/reading-history/scores')) {
							scoreFetchCount += 1;
							return new Response(JSON.stringify({ scores: [] }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						if (url.endsWith('/api/reading-history') && method === 'GET') {
							return new Response(JSON.stringify({ items }), {
								status: 200,
								headers: { 'content-type': 'application/json' },
							});
						}
						const match = url.match(/\\/api\\/reading-history\\/(\\d+)$/);
						if (match && method === 'PUT') {
							const id = Number(match[1]);
							const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
							putBodies.push({ url, body });
							if (holdNextPut) {
								holdNextPut = false;
								await new Promise<void>((resolve) => {
									releaseHeldPut = resolve;
								});
							}
							if (failNextPut) {
								failNextPut = false;
								return new Response(
									JSON.stringify({ message: 'Engine temporarily unavailable.' }),
									{
										status: 503,
										headers: { 'content-type': 'application/json' },
									},
								);
							}
							const target = items.find((entry) => entry.id === id)!;
							const nextExcluded = Boolean(body.exclude_from_recommendations);
							target.exclude_from_recommendations = nextExcluded;
							return new Response(
								JSON.stringify({
									item: {
										id: target.id,
										exclude_from_recommendations: nextExcluded,
										source: target.source,
									},
									job_id: 'job-score-excl-' + id,
								}),
								{
									status: 200,
									headers: { 'content-type': 'application/json' },
								},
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
			for (let i = 0; i < 60 && document.querySelectorAll('section[aria-label="Read books"] article').length !== 3; i++) {
				await new Promise((r) => setTimeout(r, 25));
			}
		})()`);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	it('updates badge optimistically with aria-pressed/aria-busy, filters by recommendation status, and rolls back on failure', async () => {
		const initial = await session.evaluate<{
			card1Pressed: string | null;
			card1Badge: boolean;
			card2Pressed: string | null;
			card2Badge: boolean;
		}>(`({
			card1Pressed: document.querySelector('[data-exclude-recs-toggle="1"]')?.getAttribute('aria-pressed'),
			card1Badge: Boolean(document.querySelector('[data-excluded-recs-badge="1"]')),
			card2Pressed: document.querySelector('[data-exclude-recs-toggle="2"]')?.getAttribute('aria-pressed'),
			card2Badge: Boolean(document.querySelector('[data-excluded-recs-badge="2"]')),
		})`);
		expect(initial).toEqual({
			card1Pressed: 'false',
			card1Badge: false,
			card2Pressed: 'true',
			card2Badge: true,
		});

		// 1. Filter by Excluded from recs -> shows only Sea of Tranquility
		const excludedOnlyTitles = await session.evaluate<string[]>(`(async () => {
			const select = document.getElementById('reading-history-recommendations-filter');
			select.value = 'excluded';
			select.dispatchEvent(new Event('change', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 20));
			return Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim() ?? '');
		})()`);
		expect(excludedOnlyTitles).toEqual(['Sea of Tranquility']);

		// 2. Filter by Included in recs -> shows Piranesi and The Fifth Season
		const includedOnlyTitles = await session.evaluate<string[]>(`(async () => {
			const select = document.getElementById('reading-history-recommendations-filter');
			select.value = 'included';
			select.dispatchEvent(new Event('change', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 20));
			return Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim() ?? '');
		})()`);
		expect(includedOnlyTitles).toEqual(['Piranesi', 'The Fifth Season']);

		// Reset filter to all
		await session.evaluate(`(async () => {
			const select = document.getElementById('reading-history-recommendations-filter');
			select.value = 'all';
			select.dispatchEvent(new Event('change', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 20));
		})()`);

		// 3. Optimistic toggle with in-flight aria-busy on Piranesi (id=1)
		const inFlight = await session.evaluate<{
			pressed: string | null;
			busy: string | null;
			badgeVisible: boolean;
		}>(`(async () => {
			window.__exclusionHarness.setHoldNextPut(true);
			const btn = document.querySelector('[data-exclude-recs-toggle="1"]');
			btn.click();
			await new Promise((r) => setTimeout(r, 20));
			return {
				pressed: btn.getAttribute('aria-pressed'),
				busy: btn.getAttribute('aria-busy'),
				badgeVisible: Boolean(document.querySelector('[data-excluded-recs-badge="1"]')),
			};
		})()`);
		expect(inFlight).toEqual({
			pressed: 'true',
			busy: 'true',
			badgeVisible: true,
		});

		// Release PUT and verify settled state + score job queued
		const settled = await session.evaluate<{
			pressed: string | null;
			badgeVisible: boolean;
			queuedJobs: string[];
			lastAnnouncement: { kind: string; message: string } | undefined;
		}>(`(async () => {
			window.__exclusionHarness.releaseHeldPut();
			for (let i = 0; i < 40 && document.querySelector('[data-exclude-recs-toggle="1"]')?.getAttribute('aria-busy') === 'true'; i++) {
				await new Promise((r) => setTimeout(r, 20));
			}
			return {
				pressed: document.querySelector('[data-exclude-recs-toggle="1"]')?.getAttribute('aria-pressed'),
				badgeVisible: Boolean(document.querySelector('[data-excluded-recs-badge="1"]')),
				queuedJobs: window.__exclusionCallbacks.getQueuedJobs(),
				lastAnnouncement: window.__exclusionCallbacks.getAnnouncements().at(-1),
			};
		})()`);
		expect(settled).toEqual({
			pressed: 'true',
			badgeVisible: true,
			queuedJobs: ['job-score-excl-1'],
			lastAnnouncement: {
				kind: 'success',
				message: 'Excluded Piranesi from recommendations.',
			},
		});

		// 4. Failed toggle rolls back badge/aria-pressed and displays accessible role="alert" error
		const rolledBack = await session.evaluate<{
			pressed: string | null;
			badgeVisible: boolean;
			errorRole: string | null;
			errorText: string;
			lastAnnouncement: { kind: string; message: string } | undefined;
		}>(`(async () => {
			window.__exclusionHarness.setFailNextPut(true);
			document.querySelector('[data-exclude-recs-toggle="3"]').click();
			for (let i = 0; i < 40 && !document.querySelector('[data-exclude-recs-error="3"]'); i++) {
				await new Promise((r) => setTimeout(r, 20));
			}
			return {
				pressed: document.querySelector('[data-exclude-recs-toggle="3"]')?.getAttribute('aria-pressed'),
				badgeVisible: Boolean(document.querySelector('[data-excluded-recs-badge="3"]')),
				errorRole: document.querySelector('[data-exclude-recs-error="3"]')?.getAttribute('role'),
				errorText: document.querySelector('[data-exclude-recs-error="3"]')?.textContent?.trim() ?? '',
				lastAnnouncement: window.__exclusionCallbacks.getAnnouncements().at(-1),
			};
		})()`);
		expect(rolledBack).toEqual({
			pressed: 'false',
			badgeVisible: false,
			errorRole: 'alert',
			errorText: 'Engine temporarily unavailable.',
			lastAnnouncement: {
				kind: 'error',
				message: 'Engine temporarily unavailable.',
			},
		});
	});

	it('recovers focus to the adjacent toggle and then to #reading-history-recommendations-filter when filtered cards unmount', async () => {
		// Switch to Excluded filter: Piranesi (id=1) and Sea of Tranquility (id=2) are visible
		const adjacentFocus = await session.evaluate<{
			visibleTitlesBefore: string[];
			activeToggleAfterFirst: string | null;
			visibleTitlesAfterFirst: string[];
		}>(`(async () => {
			const select = document.getElementById('reading-history-recommendations-filter');
			select.value = 'excluded';
			select.dispatchEvent(new Event('change', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 20));
			const visibleTitlesBefore = Array.from(
				document.querySelectorAll('section[aria-label="Read books"] article h2')
			).map((el) => el.textContent?.trim() ?? '');

			const toggle1 = document.querySelector('[data-exclude-recs-toggle="1"]');
			toggle1.focus();
			toggle1.click();
			await new Promise((r) => setTimeout(r, 40));

			return {
				visibleTitlesBefore,
				activeToggleAfterFirst: document.activeElement?.getAttribute('data-exclude-recs-toggle') ?? null,
				visibleTitlesAfterFirst: Array.from(
					document.querySelectorAll('section[aria-label="Read books"] article h2')
				).map((el) => el.textContent?.trim() ?? ''),
			};
		})()`);

		expect(adjacentFocus).toEqual({
			visibleTitlesBefore: ['Piranesi', 'Sea of Tranquility'],
			activeToggleAfterFirst: '2',
			visibleTitlesAfterFirst: ['Sea of Tranquility'],
		});

		// Toggle the last remaining card (id=2): focus falls back to #reading-history-recommendations-filter
		const lastCardFocus = await session.evaluate<{
			activeElementId: string | null;
			visibleCount: number;
		}>(`(async () => {
			const toggle2 = document.querySelector('[data-exclude-recs-toggle="2"]');
			toggle2.focus();
			toggle2.click();
			await new Promise((r) => setTimeout(r, 40));
			return {
				activeElementId: document.activeElement?.id ?? null,
				visibleCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
			};
		})()`);

		expect(lastCardFocus).toEqual({
			activeElementId: 'reading-history-recommendations-filter',
			visibleCount: 0,
		});

		// Reset filter back to all
		await session.evaluate(`(async () => {
			const select = document.getElementById('reading-history-recommendations-filter');
			select.value = 'all';
			select.dispatchEvent(new Event('change', { bubbles: true }));
			await new Promise((r) => setTimeout(r, 20));
		})()`);
	});

	it('keeps exclusion saves, rescore tracking, pending state, score invalidation, and rollback errors alive across unmount and remount', async () => {
		const midFlightRemount = await session.evaluate<{
			busyAfterRemount: string | null;
			pressedAfterRemount: string | null;
			duplicateBlocked: boolean;
		}>(`(async () => {
			const putCountBefore = window.__exclusionHarness.getPutBodies().length;
			window.__exclusionHarness.setHoldNextPut(true);
			document.querySelector('[data-exclude-recs-toggle="1"]').click();
			await new Promise((r) => setTimeout(r, 20));

			// Unmount mid-save, then remount while still in flight
			window.__exclusionCallbacks.setMounted(false);
			await new Promise((r) => setTimeout(r, 20));
			window.__exclusionCallbacks.setMounted(true);
			for (let i = 0; i < 40 && !document.querySelector('[data-exclude-recs-toggle="1"]'); i++) {
				await new Promise((r) => setTimeout(r, 20));
			}

			const toggle = document.querySelector('[data-exclude-recs-toggle="1"]');
			const busyAfterRemount = toggle?.getAttribute('aria-busy') ?? null;
			const pressedAfterRemount = toggle?.getAttribute('aria-pressed') ?? null;
			toggle?.click();
			await new Promise((r) => setTimeout(r, 20));
			const duplicateBlocked = window.__exclusionHarness.getPutBodies().length === putCountBefore + 1;

			return { busyAfterRemount, pressedAfterRemount, duplicateBlocked };
		})()`);

		expect(midFlightRemount).toEqual({
			busyAfterRemount: 'true',
			pressedAfterRemount: 'true',
			duplicateBlocked: true,
		});

		// Unmount again and let the save finish while unmounted, then remount and verify score invalidation
		const unmountedCompletion = await session.evaluate<{
			queuedWhileUnmounted: boolean;
			lastAnnouncement: { kind: string; message: string } | undefined;
			scoreFetchIncreasedOnRemount: boolean;
			pressedAfterRemount: string | null;
			busyAfterRemount: string | null;
		}>(`(async () => {
			const jobsBefore = window.__exclusionCallbacks.getQueuedJobs().length;
			window.__exclusionCallbacks.setMounted(false);
			await new Promise((r) => setTimeout(r, 20));

			window.__exclusionHarness.releaseHeldPut();
			for (let i = 0; i < 40 && window.__exclusionCallbacks.getQueuedJobs().length === jobsBefore; i++) {
				await new Promise((r) => setTimeout(r, 20));
			}
			const queuedWhileUnmounted =
				window.__exclusionCallbacks.getQueuedJobs().at(-1) === 'job-score-excl-1';
			const lastAnnouncement = window.__exclusionCallbacks.getAnnouncements().at(-1);

			const scoreFetchesBeforeRemount = window.__exclusionHarness.getScoreFetchCount();
			window.__exclusionCallbacks.setMounted(true);
			for (let i = 0; i < 40 && window.__exclusionHarness.getScoreFetchCount() === scoreFetchesBeforeRemount; i++) {
				await new Promise((r) => setTimeout(r, 20));
			}

			const toggle = document.querySelector('[data-exclude-recs-toggle="1"]');
			return {
				queuedWhileUnmounted,
				lastAnnouncement,
				scoreFetchIncreasedOnRemount:
					window.__exclusionHarness.getScoreFetchCount() > scoreFetchesBeforeRemount,
				pressedAfterRemount: toggle?.getAttribute('aria-pressed') ?? null,
				busyAfterRemount: toggle?.getAttribute('aria-busy') ?? null,
			};
		})()`);

		expect(unmountedCompletion).toEqual({
			queuedWhileUnmounted: true,
			lastAnnouncement: {
				kind: 'success',
				message: 'Excluded Piranesi from recommendations.',
			},
			scoreFetchIncreasedOnRemount: true,
			pressedAfterRemount: 'true',
			busyAfterRemount: 'false',
		});

		// Failure while unmounted rolls back cache, announces error, and surfaces alert on remount
		const unmountedRollback = await session.evaluate<{
			lastAnnouncement: { kind: string; message: string } | undefined;
			pressedAfterRemount: string | null;
			badgeVisibleAfterRemount: boolean;
			errorRole: string | null;
			errorText: string;
		}>(`(async () => {
			const announcementsBefore = window.__exclusionCallbacks.getAnnouncements().length;
			window.__exclusionHarness.setHoldNextPut(true);
			window.__exclusionHarness.setFailNextPut(true);
			document.querySelector('[data-exclude-recs-toggle="2"]').click();
			await new Promise((r) => setTimeout(r, 20));

			window.__exclusionCallbacks.setMounted(false);
			await new Promise((r) => setTimeout(r, 20));

			window.__exclusionHarness.releaseHeldPut();
			for (let i = 0; i < 40 && window.__exclusionCallbacks.getAnnouncements().length === announcementsBefore; i++) {
				await new Promise((r) => setTimeout(r, 20));
			}
			const lastAnnouncement = window.__exclusionCallbacks.getAnnouncements().at(-1);

			window.__exclusionCallbacks.setMounted(true);
			for (let i = 0; i < 40 && !document.querySelector('[data-exclude-recs-toggle="2"]'); i++) {
				await new Promise((r) => setTimeout(r, 20));
			}
			return {
				lastAnnouncement,
				pressedAfterRemount:
					document.querySelector('[data-exclude-recs-toggle="2"]')?.getAttribute('aria-pressed') ?? null,
				badgeVisibleAfterRemount: Boolean(document.querySelector('[data-excluded-recs-badge="2"]')),
				errorRole: document.querySelector('[data-exclude-recs-error="2"]')?.getAttribute('role') ?? null,
				errorText: document.querySelector('[data-exclude-recs-error="2"]')?.textContent?.trim() ?? '',
			};
		})()`);

		expect(unmountedRollback).toEqual({
			lastAnnouncement: {
				kind: 'error',
				message: 'Engine temporarily unavailable.',
			},
			pressedAfterRemount: 'false',
			badgeVisibleAfterRemount: false,
			errorRole: 'alert',
			errorText: 'Engine temporarily unavailable.',
		});
	});
});
