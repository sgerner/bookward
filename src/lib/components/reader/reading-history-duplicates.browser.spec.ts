import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel duplicate review and merge in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_reading_duplicates_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_ReadingDuplicatesHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';
            import type { ReadingGoalsMap } from '#lib/reading-goals.js';
            import type { MergeReadResponse } from '#lib/reading-history-duplicates.js';

            const cacheKey = {};
            const sessionKey = {};
            let readingGoals = $state<ReadingGoalsMap>({
              '2026': { books_target: 10, pages_target: 3000 },
            });
            const mergedPayloads: MergeReadResponse[] = [];
            (window as unknown as Record<string, unknown>).__mergedPayloads = mergedPayloads;
          </script>

          <main>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              decisionsSearch=""
              todayIsoDate="2026-06-15"
              browserTimeZone="UTC"
              onRefreshToday={() => '2026-06-15'}
              profileHeaders={{}}
              {readingGoals}
              onDuplicatesMerged={(result) => {
                mergedPayloads.push(result);
              }}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_reading_duplicates_entry.ts": `
          import { mount } from 'svelte';
          import Host from './__virtual_ReadingDuplicatesHost.svelte';

          let currentHistory = [
            {
              id: 10,
              title: 'The Name of the Wind',
              author: 'Patrick Rothfuss',
              additional_authors: '',
              isbn: null,
              rating: 4,
              read_at: '2026-02-10',
              page_count: 662,
              source: 'manual',
              created_at: '2026-02-10T12:00:00Z',
              review: '',
              tags: ['fantasy'],
              owned: false,
              book_format: null,
              content_warnings: null,
              exclude_from_recommendations: false,
              completions: [
                { id: 101, read_id: 10, read_at: '2026-02-10', rating: 4, review: '', source: 'manual', created_at: '2026-02-10T12:00:00Z' },
              ],
              quotes: [],
              quote_count: 0,
              active_loan: null,
              rank_score: null,
              algorithm_score: 90,
              algorithm_explanation: [],
              metadata_confidence: 1,
              genres: ['Fantasy'],
            },
            {
              id: 11,
              title: 'The Name of the Wind: 10th Anniversary Edition',
              author: 'Patrick Rothfuss',
              additional_authors: '',
              isbn: '9780756404741',
              rating: 5,
              read_at: '2026-03-15',
              page_count: 662,
              source: 'goodreads',
              created_at: '2026-03-15T12:00:00Z',
              review: 'Masterpiece',
              tags: ['favorites'],
              owned: true,
              book_format: 'print',
              content_warnings: null,
              exclude_from_recommendations: false,
              completions: [
                { id: 102, read_id: 11, read_at: '2026-03-15', rating: 5, review: 'Masterpiece', source: 'goodreads', created_at: '2026-03-15T12:00:00Z' },
              ],
              quotes: [],
              quote_count: 0,
              active_loan: null,
              rank_score: null,
              algorithm_score: 92,
              algorithm_explanation: [],
              metadata_confidence: 1,
              genres: ['Fantasy'],
            },
            {
              id: 20,
              title: 'Mistborn: The Final Empire',
              author: 'Brandon Sanderson',
              additional_authors: '',
              isbn: null,
              rating: 5,
              read_at: '2026-04-01',
              page_count: 541,
              source: 'manual',
              created_at: '2026-04-01T12:00:00Z',
              review: '',
              tags: [],
              owned: true,
              book_format: 'print',
              content_warnings: null,
              exclude_from_recommendations: false,
              completions: [],
              quotes: [],
              quote_count: 0,
              active_loan: null,
              rank_score: null,
              algorithm_score: 88,
              algorithm_explanation: [],
              metadata_confidence: 1,
              genres: ['Fantasy'],
            },
            {
              id: 21,
              title: 'Mistborn: Boxed Set',
              author: 'Brandon Sanderson',
              additional_authors: '',
              isbn: null,
              rating: 4,
              read_at: '2026-04-05',
              page_count: 1800,
              source: 'manual',
              created_at: '2026-04-05T12:00:00Z',
              review: '',
              tags: [],
              owned: true,
              book_format: 'print',
              content_warnings: null,
              exclude_from_recommendations: false,
              completions: [],
              quotes: [],
              quote_count: 0,
              active_loan: null,
              rank_score: null,
              algorithm_score: 85,
              algorithm_explanation: [],
              metadata_confidence: 1,
              genres: ['Fantasy'],
            },
          ];

          const requests: Array<{ url: string; method: string; body: unknown }> = [];
          (window as unknown as Record<string, unknown>).__requests = requests;

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const method = (init?.method ?? 'GET').toUpperCase();
            const parsedBody = init?.body ? JSON.parse(String(init.body)) : null;
            requests.push({ url, method, body: parsedBody });

            if (url === '/api/reading-history' && method === 'GET') {
              return new Response(JSON.stringify({ items: currentHistory }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (url.startsWith('/api/reading-history/scores')) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (url.startsWith('/api/reading-history/started-series')) {
              return new Response(JSON.stringify({ items: [] }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (url === '/api/reading-history/duplicates' && method === 'GET') {
              return new Response(
                JSON.stringify({
                  groups: [
                    {
                      cluster_id: 'dup-10-11',
                      match_reason: 'subtitle_variant',
                      match_reasons: ['subtitle_variant'],
                      default_keeper_id: 11,
                      has_active_loan_conflict: false,
                      reads: [
                        {
                          id: 11,
                          title: 'The Name of the Wind: 10th Anniversary Edition',
                          author: 'Patrick Rothfuss',
                          additional_authors: '',
                          isbn: '9780756404741',
                          rating: 5,
                          read_at: '2026-03-15',
                          source: 'goodreads',
                          created_at: '2026-03-15T12:00:00Z',
                          review: 'Masterpiece',
                          page_count: 662,
                          tags: ['favorites'],
                          owned: true,
                          book_format: 'print',
                          content_warnings: null,
                          exclude_from_recommendations: false,
                          verified_work_id: 'OL5735363W',
                          has_verified_metadata: true,
                          counts: { completions: 1, quotes: 2, custom_lists: 1, loans: 0, active_loans: 0, challenge_prompts: 0, recommendation_outcomes: 0 },
                        },
                        {
                          id: 10,
                          title: 'The Name of the Wind',
                          author: 'Patrick Rothfuss',
                          additional_authors: '',
                          isbn: null,
                          rating: 4,
                          read_at: '2026-02-10',
                          source: 'manual',
                          created_at: '2026-02-10T12:00:00Z',
                          review: '',
                          page_count: 662,
                          tags: ['fantasy'],
                          owned: false,
                          book_format: null,
                          content_warnings: null,
                          exclude_from_recommendations: false,
                          verified_work_id: null,
                          has_verified_metadata: false,
                          counts: { completions: 1, quotes: 1, custom_lists: 1, loans: 0, active_loans: 0, challenge_prompts: 1, recommendation_outcomes: 0 },
                        },
                      ],
                    },
                    {
                      cluster_id: 'dup-20-21',
                      match_reason: 'subtitle_variant',
                      match_reasons: ['subtitle_variant'],
                      default_keeper_id: 20,
                      has_active_loan_conflict: false,
                      reads: [
                        {
                          id: 20,
                          title: 'Mistborn: The Final Empire',
                          author: 'Brandon Sanderson',
                          additional_authors: '',
                          isbn: null,
                          rating: 5,
                          read_at: '2026-04-01',
                          source: 'manual',
                          created_at: '2026-04-01T12:00:00Z',
                          review: '',
                          page_count: 541,
                          tags: [],
                          owned: true,
                          book_format: 'print',
                          content_warnings: null,
                          exclude_from_recommendations: false,
                          verified_work_id: null,
                          has_verified_metadata: false,
                          counts: { completions: 1, quotes: 0, custom_lists: 0, loans: 0, active_loans: 0, challenge_prompts: 0, recommendation_outcomes: 0 },
                        },
                        {
                          id: 21,
                          title: 'Mistborn: Boxed Set',
                          author: 'Brandon Sanderson',
                          additional_authors: '',
                          isbn: null,
                          rating: 4,
                          read_at: '2026-04-05',
                          source: 'manual',
                          created_at: '2026-04-05T12:00:00Z',
                          review: '',
                          page_count: 1800,
                          tags: [],
                          owned: true,
                          book_format: 'print',
                          content_warnings: null,
                          exclude_from_recommendations: false,
                          verified_work_id: null,
                          has_verified_metadata: false,
                          counts: { completions: 1, quotes: 0, custom_lists: 0, loans: 0, active_loans: 0, challenge_prompts: 0, recommendation_outcomes: 0 },
                        },
                      ],
                    },
                    {
                      cluster_id: 'dup-30-31',
                      match_reason: 'isbn',
                      match_reasons: ['isbn'],
                      default_keeper_id: 30,
                      has_active_loan_conflict: true,
                      reads: [
                        {
                          id: 30,
                          title: 'Dune',
                          author: 'Frank Herbert',
                          additional_authors: '',
                          isbn: '9780441172719',
                          rating: 5,
                          read_at: '2025-01-01',
                          source: 'manual',
                          created_at: '2025-01-01T00:00:00Z',
                          review: '',
                          page_count: 688,
                          tags: [],
                          owned: true,
                          book_format: 'print',
                          content_warnings: null,
                          exclude_from_recommendations: false,
                          verified_work_id: null,
                          has_verified_metadata: false,
                          counts: { completions: 1, quotes: 0, custom_lists: 0, loans: 1, active_loans: 1, challenge_prompts: 0, recommendation_outcomes: 0 },
                        },
                        {
                          id: 31,
                          title: 'Dune: Deluxe Edition',
                          author: 'Frank Herbert',
                          additional_authors: '',
                          isbn: '9780441172719',
                          rating: 5,
                          read_at: '2025-01-02',
                          source: 'goodreads',
                          created_at: '2025-01-02T00:00:00Z',
                          review: '',
                          page_count: 688,
                          tags: [],
                          owned: true,
                          book_format: 'print',
                          content_warnings: null,
                          exclude_from_recommendations: false,
                          verified_work_id: null,
                          has_verified_metadata: false,
                          counts: { completions: 1, quotes: 0, custom_lists: 0, loans: 1, active_loans: 1, challenge_prompts: 0, recommendation_outcomes: 0 },
                        },
                      ],
                    },
                  ],
                  total_groups: 3,
                  dismissed_pairs_count: 0,
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (url === '/api/reading-history/duplicates/dismiss' && method === 'POST') {
              return new Response(
                JSON.stringify({ dismissed: true, dismissed_pairs_count: 1 }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (url === '/api/reading-history/merge' && method === 'POST') {
              const merged = {
                id: parsedBody.keeper_id,
                title: 'The Name of the Wind',
                author: 'Patrick Rothfuss',
                additional_authors: '',
                isbn: '9780756404741',
                rating: 5,
                read_at: '2026-03-15',
                source: 'manual',
                created_at: '2026-02-10T12:00:00Z',
                review: 'Masterpiece',
                exclude_from_recommendations: false,
                tags: ['fantasy', 'favorites'],
                owned: true,
                book_format: 'print',
                content_warnings: null,
                completions: [
                  { id: 102, read_id: 10, read_at: '2026-03-15', rating: 5, review: 'Masterpiece', source: 'goodreads', created_at: '2026-03-15T12:00:00Z' },
                ],
              };
              const absorbedSet = new Set(parsedBody.absorbed_ids as number[]);
              currentHistory = currentHistory
                .filter((row) => !absorbedSet.has(row.id))
                .map((row) => (row.id === merged.id ? { ...row, ...merged } : row));
              return new Response(
                JSON.stringify({
                  merged,
                  absorbed_ids: parsedBody.absorbed_ids,
                  summary: {
                    completions_moved: 1,
                    completions_deduplicated: 0,
                    quotes_moved: 2,
                    quotes_deduplicated: 0,
                    custom_lists_moved: 0,
                    custom_lists_merged: 1,
                    loans_moved: 0,
                    challenge_prompts_moved: 0,
                    recommendation_outcomes_moved: 0,
                    association_evidence_moved: 0,
                  },
                  job_id: 'job-score-1',
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            return new Response(JSON.stringify({}), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          };

          mount(Host, { target: document.getElementById('app')! });
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("scans duplicates, warns on active loan conflict, dismisses false positives, and merges with immediate stats update", async () => {
    // Wait for initial ReadingHistoryPanel load (4 books in 2026 goal)
    const initialBooks = await session.evaluate<string>(`(async () => {
      for (let i = 0; i < 80; i++) {
        const text = document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim() ?? '';
        if (text.includes('4 / 10 books')) return text;
        await new Promise((r) => setTimeout(r, 50));
      }
      return document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim() ?? '';
    })()`);
    expect(initialBooks).toContain("4 / 10 books");

    // Click "Find duplicates" button and wait for 3 candidate groups
    const scanCount = await session.evaluate<number>(`(async () => {
      document.querySelector('[data-reading-history-find-duplicates]')?.click();
      for (let i = 0; i < 80; i++) {
        const count = document.querySelectorAll('[data-duplicate-group]').length;
        if (count === 3) return count;
        await new Promise((r) => setTimeout(r, 50));
      }
      return document.querySelectorAll('[data-duplicate-group]').length;
    })()`);
    expect(scanCount).toBe(3);

    // Verify active loan conflict banner is displayed and merge button is disabled on dup-30-31
    const conflictState = await session.evaluate<{
      hasBanner: boolean;
      mergeDisabled: boolean;
    }>(`(() => {
      const banner = document.querySelector('[data-duplicate-loan-conflict="dup-30-31"]');
      const mergeBtn = document.querySelector('[data-duplicate-merge="dup-30-31"]');
      return {
        hasBanner: Boolean(banner && banner.textContent && banner.textContent.includes('Return one loan or cancel one hold first')),
        mergeDisabled: Boolean(mergeBtn && mergeBtn.disabled),
      };
    })()`);
    expect(conflictState.hasBanner).toBe(true);
    expect(conflictState.mergeDisabled).toBe(true);

    // Dismiss the Mistborn box set false-positive pair ("Keep separate")
    const dismissedRemoved = await session.evaluate<boolean>(`(async () => {
      document.querySelector('[data-duplicate-dismiss="dup-20-21"]')?.click();
      for (let i = 0; i < 80; i++) {
        if (!document.querySelector('[data-duplicate-group="dup-20-21"]')) return true;
        await new Promise((r) => setTimeout(r, 50));
      }
      return false;
    })()`);
    expect(dismissedRemoved).toBe(true);

    // Select non-default keeper (id=10 "The Name of the Wind") in dup-10-11 and confirm merge
    const mergedResult = await session.evaluate<{
      groupRemoved: boolean;
      booksLabel: string;
      mergeReq: { keeper_id: number; absorbed_ids: number[] } | null;
      mergedPayloads: Array<{
        merged: { id: number; title: string; rating: number | null };
        absorbed_ids: number[];
        job_id: string | null;
      }>;
    }>(`(async () => {
      const radio = document.querySelector('[data-duplicate-candidate="10"] input[type="radio"]');
      radio?.click();
      await new Promise((r) => setTimeout(r, 50));
      document.querySelector('[data-duplicate-merge="dup-10-11"]')?.click();
      for (let i = 0; i < 80; i++) {
        const gone = !document.querySelector('[data-duplicate-group="dup-10-11"]');
        const label = document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim() ?? '';
        const payloads = window.__mergedPayloads || [];
        if (gone && label.includes('3 / 10 books') && payloads.length > 0) {
          const reqs = window.__requests || [];
          const found = reqs.find((r) => r.url === '/api/reading-history/merge' && r.method === 'POST');
          return {
            groupRemoved: gone,
            booksLabel: label,
            mergeReq: found ? found.body : null,
            mergedPayloads: payloads,
          };
        }
        await new Promise((r) => setTimeout(r, 50));
      }
      const reqs = window.__requests || [];
      const found = reqs.find((r) => r.url === '/api/reading-history/merge' && r.method === 'POST');
      return {
        groupRemoved: !document.querySelector('[data-duplicate-group="dup-10-11"]'),
        booksLabel: document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim() ?? '',
        mergeReq: found ? found.body : null,
        mergedPayloads: window.__mergedPayloads || [],
      };
    })()`);
    expect(mergedResult.groupRemoved).toBe(true);
    expect(mergedResult.booksLabel).toContain("3 / 10 books");
    expect(mergedResult.mergeReq).toMatchObject({
      keeper_id: 10,
      absorbed_ids: [11],
    });
    expect(mergedResult.mergedPayloads).toHaveLength(1);
    expect(mergedResult.mergedPayloads[0]).toMatchObject({
      merged: {
        id: 10,
        title: "The Name of the Wind",
        rating: 5,
      },
      absorbed_ids: [11],
      job_id: "job-score-1",
    });
  });
});
