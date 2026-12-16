import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel reread completions timeline in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_completions_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CompletionsHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';
            import { getSharedDateSession } from './shared-rating-session.js';

            const cacheKey = {};
            const sessionKey = {};
            const announcements: Array<{ kind: string; message: string }> = [];

            (window as unknown as Record<string, unknown>).__completionsCallbacks = {
              getAnnouncements: () => announcements.map((entry) => ({ ...entry })),
              updateInlineDate: (
                item: { id: number; title: string; read_at: string | null; source?: string },
                nextReadAt: string | null,
              ) => getSharedDateSession(sessionKey).controller.update(item, nextReadAt),
            };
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
              announceActionSuccess={(message) => {
                announcements.push({ kind: 'success', message });
              }}
              announceActionError={(message) => {
                announcements.push({ kind: 'error', message });
              }}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_completions_entry.ts": `
          import { mount } from 'svelte';
          import Host from './__virtual_CompletionsHost.svelte';

          interface CompletionRow {
            id: number;
            read_at: string | null;
            rating: number | null;
            review: string;
            created_at: string;
          }

          let nextCompletionId = 200;
          const items = [
            {
              id: 1,
              title: 'Piranesi',
              author: 'Susanna Clarke',
              additional_authors: '',
              rating: 5,
              read_at: '2026-02-14',
              source: 'storygraph_csv',
              created_at: '2021-10-03T12:00:00Z',
              review: 'Even better on the third visit.',
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 88.4,
              algorithm_explanation: [],
              metadata_confidence: 1,
              completions: [
                {
                  id: 102,
                  read_at: '2026-02-14',
                  rating: 5,
                  review: 'Even better on the third visit.',
                  created_at: '2026-02-14T12:00:00Z',
                },
                {
                  id: 101,
                  read_at: '2024-06-08',
                  rating: 4.5,
                  review: 'Noticed the statues in the lower halls.',
                  created_at: '2024-06-08T12:00:00Z',
                },
              ] as CompletionRow[],
            },
            {
              id: 2,
              title: 'The Left Hand of Darkness',
              author: 'Ursula K. Le Guin',
              additional_authors: '',
              rating: 4.5,
              read_at: '2025-11-12',
              source: 'manual',
              created_at: '2025-11-12T12:00:00Z',
              review: '',
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 84.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
              completions: [
                {
                  id: 103,
                  read_at: '2025-11-12',
                  rating: 4.5,
                  review: '',
                  created_at: '2025-11-12T12:00:00Z',
                },
              ] as CompletionRow[],
            },
          ];

          function syncItem(item: (typeof items)[number]) {
            item.completions.sort((a, b) => (b.read_at ?? '').localeCompare(a.read_at ?? '') || b.id - a.id);
            const newest = item.completions[0];
            item.read_at = newest?.read_at ?? null;
            const latestRated = item.completions.find((c) => c.rating !== null);
            item.rating = latestRated ? latestRated.rating : null;
            const latestReviewed = item.completions.find((c) => Boolean(c.review));
            item.review = latestReviewed ? latestReviewed.review : '';
          }

          window.fetch = async (input, init) => {
            const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
            const method = (init?.method ?? 'GET').toUpperCase();

            if (url.includes('/api/reading-history/scores')) {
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
            const readPutMatch = url.match(/\\/api\\/reading-history\\/(\\d+)$/);
            if (readPutMatch && method === 'PUT') {
              const readId = Number(readPutMatch[1]);
              const item = items.find((entry) => entry.id === readId);
              const body = JSON.parse(String(init?.body ?? '{}')) as {
                read_at?: string | null;
                rating?: number | null;
                review?: string;
              };
              if (!item) {
                return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              }
              const newest = item.completions[0];
              if (newest) {
                if ('read_at' in body) newest.read_at = body.read_at ?? null;
                if ('rating' in body) newest.rating = body.rating ?? null;
                if ('review' in body) newest.review = body.review ?? '';
                syncItem(item);
              } else {
                if ('read_at' in body) item.read_at = body.read_at ?? null;
                if ('rating' in body) item.rating = body.rating ?? null;
                if ('review' in body) item.review = body.review ?? '';
              }
              return new Response(
                JSON.stringify({
                  item: {
                    ...item,
                    completions: item.completions.map((entry) => ({ ...entry })),
                  },
                  job_id: null,
                }),
                {
                  status: 200,
                  headers: { 'content-type': 'application/json' },
                },
              );
            }
            const postMatch = url.match(/\\/api\\/reading-history\\/(\\d+)\\/completions$/);
            if (postMatch && method === 'POST') {
              const readId = Number(postMatch[1]);
              const item = items.find((entry) => entry.id === readId);
              const body = JSON.parse(String(init?.body ?? '{}')) as {
                read_at?: string | null;
                rating?: number | null;
                review?: string;
              };
              if (!item) {
                return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              }
              const completion: CompletionRow = {
                id: nextCompletionId++,
                read_at: body.read_at ?? null,
                rating: body.rating ?? null,
                review: body.review ?? '',
                created_at: '2026-03-01T12:00:00Z',
              };
              item.completions = [completion, ...item.completions];
              syncItem(item);
              return new Response(JSON.stringify({ item, completion, job_id: null }), {
                status: 201,
                headers: { 'content-type': 'application/json' },
              });
            }
            const itemMatch = url.match(/\\/api\\/reading-history\\/(\\d+)\\/completions\\/(\\d+)$/);
            if (itemMatch && method === 'PUT') {
              const readId = Number(itemMatch[1]);
              const completionId = Number(itemMatch[2]);
              const item = items.find((entry) => entry.id === readId);
              const completion = item?.completions.find((entry) => entry.id === completionId);
              const body = JSON.parse(String(init?.body ?? '{}')) as {
                read_at?: string | null;
                rating?: number | null;
                review?: string;
              };
              if (!item || !completion) {
                return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              }
              if ('read_at' in body) completion.read_at = body.read_at ?? null;
              if ('rating' in body) completion.rating = body.rating ?? null;
              if ('review' in body) completion.review = body.review ?? '';
              syncItem(item);
              return new Response(JSON.stringify({ item, completion, job_id: null }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (itemMatch && method === 'DELETE') {
              const readId = Number(itemMatch[1]);
              const completionId = Number(itemMatch[2]);
              const item = items.find((entry) => entry.id === readId);
              if (!item) {
                return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              }
              if (item.completions.length <= 1) {
                return new Response(
                  JSON.stringify({ message: 'Cannot delete the last remaining readthrough.' }),
                  { status: 400, headers: { 'content-type': 'application/json' } },
                );
              }
              item.completions = item.completions.filter((entry) => entry.id !== completionId);
              syncItem(item);
              return new Response(
                JSON.stringify({ item, deleted_completion_id: completionId, job_id: null }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            return new Response(JSON.stringify({ message: 'Unhandled route' }), { status: 404 });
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

  async function waitForExpr(expr: string): Promise<void> {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${expr});
    })()`);
    expect(ok).toBe(true);
  }

  it("shows Read N× badge, expands Read history timeline, adds/edits/deletes readthroughs, and disables deleting the final entry", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-read-history-toggle="1"]'))`);

    const initialState = await session.evaluate<{
      badge1: string | null;
      badge2: string | null;
      toggle1Text: string | null;
      toggle2Text: string | null;
    }>(`(() => ({
      badge1: document.querySelector('[data-read-count-badge="1"]')?.textContent?.trim() ?? null,
      badge2: document.querySelector('[data-read-count-badge="2"]')?.textContent?.trim() ?? null,
      toggle1Text: document.querySelector('[data-read-history-toggle="1"]')?.textContent?.trim() ?? null,
      toggle2Text: document.querySelector('[data-read-history-toggle="2"]')?.textContent?.trim() ?? null,
    }))()`);

    expect(initialState.badge1).toBe("Read 2×");
    expect(initialState.badge2).toBe("Read");
    expect(initialState.toggle1Text).toContain("Read history (2)");
    expect(initialState.toggle2Text).toContain("Read history (1)");

    // Expand book 2 (1 completion) and verify delete button is disabled on the final entry
    await session.evaluate(`document.querySelector('[data-read-history-toggle="2"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-delete-completion="103"]'))`);
    const singleDeleteDisabled = await session.evaluate<boolean>(
      `Boolean(document.querySelector('[data-delete-completion="103"]')?.disabled)`,
    );
    expect(singleDeleteDisabled).toBe(true);

    // Expand book 1 (2 completions) and log a new readthrough
    await session.evaluate(`document.querySelector('[data-read-history-toggle="1"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-add-readthrough="1"]'))`);
    await session.evaluate(`document.querySelector('[data-add-readthrough="1"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('#new-readthrough-date-1'))`);

    await session.evaluate(`(() => {
      const dateInput = document.querySelector('#new-readthrough-date-1');
      dateInput.value = '2026-03-01';
      dateInput.dispatchEvent(new Event('input', { bubbles: true }));
      const noteInput = document.querySelector('#new-readthrough-note-1');
      noteInput.value = 'Spring comfort reread.';
      noteInput.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-save-new-readthrough="1"]').click();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-read-count-badge="1"]')?.textContent?.trim() === 'Read 3×'`,
    );

    const afterAddText = await session.evaluate<string>(
      `document.getElementById('read-history-panel-1')?.textContent ?? ''`,
    );
    expect(afterAddText).toContain("Spring comfort reread.");

    // Edit completion 101
    await session.evaluate(`document.querySelector('[data-edit-completion="101"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('#edit-completion-note-1-101'))`);
    await session.evaluate(`(() => {
      const reviewInput = document.querySelector('#edit-completion-note-1-101');
      reviewInput.value = 'Revised second-read note.';
      reviewInput.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-save-edit-completion="101"]').click();
    })()`);

    await waitForExpr(
      `(document.getElementById('read-history-panel-1')?.textContent ?? '').includes('Revised second-read note.')`,
    );

    // Delete completion 101 and confirm badge decrements back to Read 2×
    await session.evaluate(`document.querySelector('[data-delete-completion="101"]').click()`);
    await waitForExpr(
      `document.querySelector('[data-read-count-badge="1"]')?.textContent?.trim() === 'Read 2×'`,
    );
  });

  it("keeps inline rating and review edits when opening and saving the edit-completion date form", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-rating-star="history-2-3"]'))`);

    // 1. Edit rating inline on book 2 (from 4.5 -> 3)
    await session.evaluate(`document.querySelector('[data-rating-star="history-2-3"]').click()`);
    await waitForExpr(
      `document.querySelector('[data-rating-star="history-2-3"]')?.getAttribute('aria-checked') === 'true'`,
    );

    // 2. Edit personal review inline on book 2
    await session.evaluate(`(() => {
      const textarea = document.querySelector('#read-review-2');
      const details = textarea?.closest('details');
      if (details) details.open = true;
      textarea.value = 'Thoughtful winter reread.';
      textarea.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await waitForExpr(`!document.querySelector('[data-save-read-review="2"]')?.disabled`);
    await session.evaluate(`document.querySelector('[data-save-read-review="2"]').click()`);
    await waitForExpr(
      `(document.querySelector('#read-history-panel-2')?.textContent ?? '').includes('Thoughtful winter reread.')`,
    );

    // 3. Open the edit-completion form for completion 103 and verify it pre-fills the newly saved review
    await session.evaluate(`document.querySelector('[data-edit-completion="103"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('#edit-completion-date-2-103'))`);

    const prefilled = await session.evaluate<{
      note: string;
      date: string;
      checkedThreeStar: boolean;
    }>(`(() => ({
      note: document.querySelector('#edit-completion-note-2-103')?.value ?? '',
      date: document.querySelector('#edit-completion-date-2-103')?.value ?? '',
      checkedThreeStar: document.querySelector('[data-edit-completion-form="2:103"] button[aria-label="Set readthrough rating to 3 stars"]')?.getAttribute('aria-pressed') === 'true',
    }))()`);
    expect(prefilled.note).toBe("Thoughtful winter reread.");
    expect(prefilled.date).toBe("2025-11-12");
    expect(prefilled.checkedThreeStar).toBe(true);

    // 4. Change only the completion date and save; confirm the new rating and review are preserved
    await session.evaluate(`(() => {
      const dateInput = document.querySelector('#edit-completion-date-2-103');
      dateInput.value = '2025-12-01';
      dateInput.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-save-edit-completion="103"]').click();
    })()`);
    await waitForExpr(`!document.querySelector('#edit-completion-date-2-103')`);

    const afterSave = await session.evaluate<{
      panelText: string;
      inlineReview: string;
      checkedThreeStar: boolean;
    }>(`(() => ({
      panelText: document.getElementById('read-history-panel-2')?.textContent ?? '',
      inlineReview: document.querySelector('#read-review-2')?.value ?? '',
      checkedThreeStar: document.querySelector('[data-rating-star="history-2-3"]')?.getAttribute('aria-checked') === 'true',
    }))()`);
    expect(afterSave.panelText).toContain("Thoughtful winter reread.");
    expect(afterSave.inlineReview).toBe("Thoughtful winter reread.");
    expect(afterSave.checkedThreeStar).toBe(true);
  });

  it("immediately updates year filter matching and year-scoped taste summary counts after an inline date edit", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-taste-year="2025"]'))`);

    // Filter by 2025: book 2 (2025-12-01) matches, taste summary shows 1 book read
    await session.evaluate(`document.querySelector('[data-taste-year="2025"]').click()`);
    await waitForExpr(
      `(document.querySelector('[data-taste-summary-stats]')?.textContent ?? '').includes('1 book read')`,
    );
    const hasBook2In2025 = await session.evaluate<boolean>(
      `Boolean(document.querySelector('[data-read-history-toggle="2"]'))`,
    );
    expect(hasBook2In2025).toBe(true);

    // Edit book 2's date inline from 2025-12-01 to 2026-01-15 via dateSession without reloading
    await session.evaluate(`window.__completionsCallbacks.updateInlineDate(
      { id: 2, title: 'The Left Hand of Darkness', read_at: '2025-12-01', source: 'manual' },
      '2026-01-15'
    )`);

    // While still on 2025 filter, book 2 disappears and 2025 count drops to 0 immediately
    await waitForExpr(`!document.querySelector('[data-read-history-toggle="2"]')`);
    const statsIn2025 = await session.evaluate<string>(
      `document.querySelector('[data-taste-summary-stats]')?.textContent?.trim() ?? ''`,
    );
    expect(statsIn2025).toContain("0 books read");

    // Switching to 2026 immediately shows both books in the year-scoped taste summary
    await session.evaluate(`document.querySelector('[data-taste-year="2026"]').click()`);
    await waitForExpr(
      `(document.querySelector('[data-taste-summary-stats]')?.textContent ?? '').includes('2 books read')`,
    );
    const hasBook2In2026 = await session.evaluate<boolean>(
      `Boolean(document.querySelector('[data-read-history-toggle="2"]'))`,
    );
    expect(hasBook2In2026).toBe(true);
  });
});
