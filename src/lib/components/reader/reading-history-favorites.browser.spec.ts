import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel favorites, wrap-up, and bulk actions in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_favorites_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_FavoritesHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";
            import { removeCachedReadingHistoryItem } from "./shared-rating-session.js";

            const cacheKey = {};
            const sessionKey = {};
            const favoriteCounts: number[] = [];
            let similarFavoritesClicks = 0;
            const queuedJobs: string[] = [];

            (window as unknown as Record<string, unknown>).__favoritesTest = {
              getFavoriteCounts: () => [...favoriteCounts],
              removeRead: (id: number) => removeCachedReadingHistoryItem(cacheKey, id),
              getSimilarFavoritesClicks: () => similarFavoritesClicks,
              getQueuedJobs: () => [...queuedJobs],
            };
          </script>

          <main class="mx-auto max-w-5xl p-6">
            <h1 data-view-heading tabindex="-1">Your reading history.</h1>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              decisionsSearch=""
              todayIsoDate="2026-12-19"
              browserTimeZone="UTC"
              profileHeaders={{}}
              onFavoritesChanged={(count) => {
                favoriteCounts.push(count);
              }}
              onFindSimilarFavorites={() => {
                similarFavoritesClicks += 1;
              }}
              onScoreJobQueued={(_key, payload) => {
                const jobId =
                  payload && typeof payload === "object" && "job_id" in payload
                    ? String((payload as { job_id?: string | null }).job_id ?? "")
                    : "";
                if (jobId) queuedJobs.push(jobId);
              }}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_favorites_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_FavoritesHost.svelte";

          const putCalls: Array<{ url: string; body: Record<string, unknown> }> = [];
          const bulkCalls: Array<Record<string, unknown>> = [];

          const items = [
            {
              id: 1,
              title: "Piranesi",
              author: "Susanna Clarke",
              additional_authors: "",
              rating: 3,
              read_at: "2026-02-14",
              page_count: 272,
              genres: ["Fantasy"],
              source: "manual",
              created_at: "2026-02-14T12:00:00Z",
              review: "",
              is_favorite: false,
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 60.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 2,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              additional_authors: "",
              rating: null,
              read_at: "2026-04-20",
              page_count: 304,
              genres: ["Science Fiction"],
              source: "manual",
              created_at: "2026-04-20T12:00:00Z",
              review: "",
              is_favorite: false,
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 80.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 3,
              title: "A Wizard of Earthsea",
              author: "Ursula K. Le Guin",
              additional_authors: "",
              rating: 5,
              read_at: "2026-06-10",
              page_count: 205,
              genres: ["Fantasy"],
              source: "manual",
              created_at: "2026-06-10T12:00:00Z",
              review: "",
              is_favorite: false,
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 92.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          (window as unknown as Record<string, unknown>).__favoritesApi = {
            getPutCalls: () => putCalls.map((c) => ({ ...c })),
            getBulkCalls: () => bulkCalls.map((c) => ({ ...c })),
          };

          window.fetch = async (input, init) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            const method = (init?.method ?? "GET").toUpperCase();

            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (url.includes("/api/reading-history/bulk-edit") && method === "POST") {
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              bulkCalls.push(body);
              const restoreItems = Array.isArray(body.restore_items)
                ? (body.restore_items as Array<{ id: number; is_favorite?: boolean }>)
                : null;
              const updatedItems: Array<Record<string, unknown>> = [];
              if (restoreItems) {
                for (const restore of restoreItems) {
                  const found = items.find((item) => item.id === restore.id);
                  if (!found) continue;
                  const prevFav = found.is_favorite;
                  if (typeof restore.is_favorite === "boolean") {
                    found.is_favorite = restore.is_favorite;
                  }
                  updatedItems.push({
                    id: found.id,
                    tags: [],
                    previous_tags: [],
                    exclude_from_recommendations: found.exclude_from_recommendations,
                    previous_excluded: found.exclude_from_recommendations,
                    is_favorite: found.is_favorite,
                    previous_favorite: prevFav,
                    source: found.source,
                    changed: prevFav !== found.is_favorite,
                    capped_tags: [],
                  });
                }
              } else {
                const ids = Array.isArray(body.ids) ? (body.ids as number[]) : [];
                for (const id of ids) {
                  const found = items.find((item) => item.id === id);
                  if (!found) continue;
                  const prevFav = found.is_favorite;
                  if (typeof body.is_favorite === "boolean") {
                    found.is_favorite = body.is_favorite;
                  }
                  updatedItems.push({
                    id: found.id,
                    tags: [],
                    previous_tags: [],
                    exclude_from_recommendations: found.exclude_from_recommendations,
                    previous_excluded: found.exclude_from_recommendations,
                    is_favorite: found.is_favorite,
                    previous_favorite: prevFav,
                    source: found.source,
                    changed: prevFav !== found.is_favorite,
                    capped_tags: [],
                  });
                }
              }
              return new Response(
                JSON.stringify({
                  updated: updatedItems.filter((item) => item.changed).length,
                  skipped: 0,
                  capped_count: 0,
                  exclusion_changed_count: 0,
                  items: updatedItems,
                  job_id: null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.includes("/api/reading-history/") && method === "PUT") {
              const id = Number(url.split("/").pop());
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              putCalls.push({ url, body });
              const found = items.find((item) => item.id === id);
              if (found && typeof body.is_favorite === "boolean") {
                found.is_favorite = body.is_favorite;
              }
              return new Response(
                JSON.stringify({
                  item: found ?? { id },
                  job_id: null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.includes("/api/reading-history") && method === "GET") {
              return new Response(JSON.stringify({ items }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            return new Response(JSON.stringify([]), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("toggles favorites on 3-star and unrated reads, composes filters, updates wrap-up, and supports bulk favorite with undo", async () => {
    const initial = await session.evaluate<{
      simDisabled: boolean;
      hasWrapUpFavs: boolean;
      hasWrapUpHighlights: boolean;
    }>(`(async () => {
      for (let i = 0; i < 60; i += 1) {
        if (document.querySelector('[data-favorite-read-toggle="1"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const wrapToggle = document.querySelector('[data-reading-wrap-up-toggle]');
      if (wrapToggle instanceof HTMLButtonElement && wrapToggle.getAttribute('aria-expanded') === 'false') {
        wrapToggle.click();
        await new Promise((r) => setTimeout(r, 50));
      }
      const simBtn = document.querySelector('[data-reading-history-similar-favorites-btn]');
      return {
        simDisabled: simBtn instanceof HTMLButtonElement ? simBtn.disabled : false,
        hasWrapUpFavs: document.querySelector('[data-wrap-up-favorites]') !== null,
        hasWrapUpHighlights: document.querySelector('[data-wrap-up-highlights]') !== null,
      };
    })()`);

    expect(initial.simDisabled).toBe(true);
    expect(initial.hasWrapUpFavs).toBe(false);
    expect(initial.hasWrapUpHighlights).toBe(true);

    const afterToggle = await session.evaluate<{
      putCalls: Array<{ url: string; body: Record<string, unknown> }>;
      favoriteCounts: number[];
      queuedJobs: string[];
      simDisabled: boolean;
      wrapUpFavsText: string;
      simClicks: number;
    }>(`(async () => {
      const clickBtn = (sel) => {
        const el = document.querySelector(sel);
        if (el instanceof HTMLElement) el.click();
      };
      clickBtn('[data-favorite-read-toggle="1"]');
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-favorite-read-badge="1"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      clickBtn('[data-favorite-read-toggle="2"]');
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-favorite-read-badge="2"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 60));
      const simBtn = document.querySelector('[data-reading-history-similar-favorites-btn]');
      const simDisabled = simBtn instanceof HTMLButtonElement ? simBtn.disabled : true;
      if (simBtn instanceof HTMLButtonElement && !simBtn.disabled) {
        simBtn.click();
      }
      const wrapUpFavs = document.querySelector('[data-wrap-up-favorites]');
      return {
        putCalls: window.__favoritesApi.getPutCalls(),
        favoriteCounts: window.__favoritesTest.getFavoriteCounts(),
        queuedJobs: window.__favoritesTest.getQueuedJobs(),
        simDisabled,
        wrapUpFavsText: wrapUpFavs?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        simClicks: window.__favoritesTest.getSimilarFavoritesClicks(),
      };
    })()`);

    expect(afterToggle.putCalls).toEqual([
      { url: "/api/reading-history/1", body: { is_favorite: true } },
      { url: "/api/reading-history/2", body: { is_favorite: true } },
    ]);
    expect(afterToggle.favoriteCounts.at(-1)).toBe(2);
    expect(afterToggle.queuedJobs).toEqual([]);
    expect(afterToggle.simDisabled).toBe(false);
    expect(afterToggle.simClicks).toBe(1);
    expect(afterToggle.wrapUpFavsText).toContain("Piranesi");
    expect(afterToggle.wrapUpFavsText).toContain("The Left Hand of Darkness");

    const filterAndBulk = await session.evaluate<{
      favoritesOnlyCount: number;
      composedCount: number;
      restoredCount: number;
      badge3AfterBulk: boolean;
      badge3AfterUndo: boolean;
      bulkCalls: Array<Record<string, unknown>>;
    }>(`(async () => {
      const favFilter = document.querySelector('[data-reading-history-favorites-only]');
      if (favFilter instanceof HTMLButtonElement) favFilter.click();
      await new Promise((r) => setTimeout(r, 50));
      const favoritesOnlyCount = document.querySelectorAll('[data-favorite-read-toggle]').length;

      const ratingSelect = document.querySelector('#reading-history-rating-filter');
      if (ratingSelect instanceof HTMLSelectElement) {
        ratingSelect.value = '3';
        ratingSelect.dispatchEvent(new Event('change', { bubbles: true }));
      }
      await new Promise((r) => setTimeout(r, 50));
      const composedCount = document.querySelectorAll('[data-favorite-read-toggle]').length;

      if (favFilter instanceof HTMLButtonElement) favFilter.click();
      if (ratingSelect instanceof HTMLSelectElement) {
        ratingSelect.value = 'all';
        ratingSelect.dispatchEvent(new Event('change', { bubbles: true }));
      }
      await new Promise((r) => setTimeout(r, 50));
      const restoredCount = document.querySelectorAll('[data-favorite-read-toggle]').length;

      const bulkToggle = document.querySelector('[data-history-select-toggle]');
      if (bulkToggle instanceof HTMLButtonElement) bulkToggle.click();
      await new Promise((r) => setTimeout(r, 50));
      const cb3 = document.querySelector('[data-history-select-checkbox="3"]');
      if (cb3 instanceof HTMLInputElement) cb3.click();
      await new Promise((r) => setTimeout(r, 30));
      const bulkFavBtn = document.querySelector('[data-history-bulk-favorite-btn]');
      if (bulkFavBtn instanceof HTMLButtonElement) bulkFavBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-favorite-read-badge="3"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const badge3AfterBulk = document.querySelector('[data-favorite-read-badge="3"]') !== null;

      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-history-bulk-undo-btn]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const undoBtn = document.querySelector('[data-history-bulk-undo-btn]');
      if (undoBtn instanceof HTMLButtonElement) undoBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-favorite-read-badge="3"]') === null) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const badge3AfterUndo = document.querySelector('[data-favorite-read-badge="3"]') !== null;

      return {
        favoritesOnlyCount,
        composedCount,
        restoredCount,
        badge3AfterBulk,
        badge3AfterUndo,
        bulkCalls: window.__favoritesApi.getBulkCalls(),
      };
    })()`);

    expect(filterAndBulk.favoritesOnlyCount).toBe(2);
    expect(filterAndBulk.composedCount).toBe(1);
    expect(filterAndBulk.restoredCount).toBe(3);
    expect(filterAndBulk.badge3AfterBulk).toBe(true);
    expect(filterAndBulk.badge3AfterUndo).toBe(false);
    expect(filterAndBulk.bulkCalls.length).toBe(2);
    expect(filterAndBulk.bulkCalls[0]).toMatchObject({
      ids: [3],
      is_favorite: true,
    });
    expect(filterAndBulk.bulkCalls[1]).toMatchObject({
      restore_items: [expect.objectContaining({ id: 3, is_favorite: false })],
    });

    // Removing a favorite read also lowers the reported count.
    const afterRemoval = await session.evaluate<number>(`(async () => {
      window.__favoritesTest.removeRead(1);
      await new Promise((r) => setTimeout(r, 50));
      return window.__favoritesTest.getFavoriteCounts().at(-1);
    })()`);
    expect(afterRemoval).toBe(1);
  }, 30_000);
});
