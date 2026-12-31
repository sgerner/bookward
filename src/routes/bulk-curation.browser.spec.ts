import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("bulk curation multi-select in Reading History (Chromium)", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_bulk_curation_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_ReadingHistoryBulkHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "../lib/components/reader/ReadingHistoryPanel.svelte";
            import {
              getSharedRatingSession,
              removeCachedReadingHistoryItem,
              subscribeCachedReadingHistoryItems,
            } from "../lib/components/reader/shared-rating-session.js";

            const cacheKey = {};
            const sessionKey = {};
            let cacheNotifyCount = 0;
            subscribeCachedReadingHistoryItems(cacheKey, () => {
              cacheNotifyCount += 1;
            });
            (window as unknown as Record<string, unknown>).__getHistoryCacheNotifyCount = () => cacheNotifyCount;
            (window as unknown as Record<string, unknown>).__resetHistoryCacheNotifyCount = () => {
              cacheNotifyCount = 0;
            };
            function handleRequestRemoveRead(request: { item: { id: number } }) {
              const id = request.item.id;
              removeCachedReadingHistoryItem(cacheKey, id);
              getSharedRatingSession(sessionKey).notifyItemRemoved(id);
            }
          </script>

          <main id="main-content" class="min-h-0 min-w-0 w-full flex-1">
            <div class="mx-auto min-w-0 w-full max-w-7xl px-4 pb-10 pt-8">
              <h1 data-view-heading tabindex="-1">Reading History</h1>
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
                onRequestRemoveRead={handleRequestRemoveRead}
              />
            </div>
          </main>
        `,
        "src/routes/__virtual_bulk_curation_entry.svelte.ts": `
          import "./layout.css";
          import { flushSync, mount, unmount } from "svelte";
          import ReadingHistoryBulkHost from "./__virtual_ReadingHistoryBulkHost.svelte";

          const createInitialHistoryState = () => [
            {
              id: 501,
              title: "Designing Data-Intensive Applications",
              author: "Martin Kleppmann",
              additional_authors: "",
              rating: 5,
              read_at: "2026-01-15",
              source: "manual",
              created_at: "2026-01-15T12:00:00Z",
              review: "",
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 88.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
              tags: ["systems"],
              shelf_location: "Living Room > Bookcase A > Shelf 1",
            },
            {
              id: 502,
              title: "Operating Systems",
              author: "Remzi Arpaci-Dusseau",
              additional_authors: "",
              rating: 4,
              read_at: "2026-01-10",
              source: "manual",
              created_at: "2026-01-10T12:00:00Z",
              review: "",
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 80.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
              tags: ["systems", "os"],
              shelf_location: "Study > Wall Case > Shelf 2",
            },
          ];

          let historyState = createInitialHistoryState();

          const requests: Array<{ url: string; body: unknown }> = [];

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/reading-history/bulk-edit")) {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as {
                ids?: number[];
                add_tags?: string[];
                remove_tags?: string[];
                exclude_from_recommendations?: boolean;
                restore_items?: Array<{ id: number; tags?: string[]; exclude_from_recommendations?: boolean }>;
              };
              requests.push({ url, body: parsed });
              if (parsed.restore_items) {
                let exclChanged = 0;
                const items = parsed.restore_items.map((entry) => {
                  const row = historyState.find((h) => h.id === entry.id)!;
                  const previous_tags = [...row.tags];
                  const previous_excluded = row.exclude_from_recommendations;
                  if (entry.tags !== undefined) row.tags = [...entry.tags];
                  if (entry.exclude_from_recommendations !== undefined) {
                    if (row.exclude_from_recommendations !== entry.exclude_from_recommendations) {
                      exclChanged += 1;
                    }
                    row.exclude_from_recommendations = entry.exclude_from_recommendations;
                  }
                  return {
                    id: row.id,
                    tags: [...row.tags],
                    previous_tags,
                    exclude_from_recommendations: row.exclude_from_recommendations,
                    previous_excluded,
                    source: row.source,
                    changed: true,
                    capped_tags: [],
                  };
                });
                return new Response(
                  JSON.stringify({
                    updated: items.length,
                    skipped: 0,
                    capped_count: 0,
                    exclusion_changed_count: exclChanged,
                    items,
                    job_id: exclChanged > 0 ? "score-undo-1" : null,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              let exclChanged = 0;
              const items = (parsed.ids ?? []).map((id) => {
                const row = historyState.find((h) => h.id === id)!;
                const previous_tags = [...row.tags];
                const previous_excluded = row.exclude_from_recommendations;
                let nextTags = row.tags.filter(
                  (t) => !(parsed.remove_tags ?? []).some((r) => r.toLowerCase() === t.toLowerCase()),
                );
                for (const add of parsed.add_tags ?? []) {
                  if (!nextTags.some((t) => t.toLowerCase() === add.toLowerCase())) {
                    nextTags = [...nextTags, add];
                  }
                }
                row.tags = nextTags;
                if (parsed.exclude_from_recommendations !== undefined) {
                  if (row.exclude_from_recommendations !== parsed.exclude_from_recommendations) {
                    exclChanged += 1;
                  }
                  row.exclude_from_recommendations = parsed.exclude_from_recommendations;
                }
                return {
                  id: row.id,
                  tags: [...row.tags],
                  previous_tags,
                  exclude_from_recommendations: row.exclude_from_recommendations,
                  previous_excluded,
                  source: row.source,
                  changed: true,
                  capped_tags: [],
                };
              });
              return new Response(
                JSON.stringify({
                  updated: items.length,
                  skipped: 0,
                  capped_count: 0,
                  exclusion_changed_count: exclChanged,
                  items,
                  job_id: exclChanged > 0 ? "score-bulk-1" : null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history")) {
              return new Response(JSON.stringify({ items: historyState }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            return new Response(JSON.stringify([]), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          const root = document.getElementById("app") ?? document.body;
          let activeApp: Record<string, unknown> | null = null;

          const mountReadingHistory = () => {
            historyState = createInitialHistoryState();
            if (activeApp) {
              unmount(activeApp);
              activeApp = null;
            }
            root.innerHTML = "";
            activeApp = mount(ReadingHistoryBulkHost, {
              target: root,
            }) as Record<string, unknown>;
            flushSync();
          };

          (window as unknown as Record<string, unknown>).__bulkCurationHarness = {
            mountReadingHistory,
            getRequests: () => requests,
            clearRequests: () => {
              requests.length = 0;
            },
          };
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1024, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("toggles Reading History Select mode, bulk-tags and excludes with single-pass cache notify, and restores via Undo", async () => {
    const result = await session.evaluate<{
      checkboxesBefore: number;
      checkboxesAfterToggle: number;
      notifyCountAfterBulkExclude: number;
      excludedBadgesAfterBulk: number;
      undoBannerVisible: boolean;
      excludedBadgesAfterUndo: number;
      notifyCountAfterUndo: number;
      checkboxesAfterDone: number;
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      const checkboxesBefore = document.querySelectorAll('[data-history-select-checkbox]').length;
      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));

      const checkboxesAfterToggle = document.querySelectorAll('[data-history-select-checkbox]').length;
      document.querySelector('[data-history-select-all]').click();
      await new Promise((r) => setTimeout(r, 40));

      window.__resetHistoryCacheNotifyCount();
      document.querySelector('[data-history-bulk-exclude-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const notifyCountAfterBulkExclude = window.__getHistoryCacheNotifyCount();
      const excludedBadgesAfterBulk = document.querySelectorAll('[data-excluded-recs-badge]').length;
      const undoBtn = document.querySelector('[data-history-bulk-undo-btn]');
      const undoBannerVisible = Boolean(undoBtn);

      window.__resetHistoryCacheNotifyCount();
      undoBtn?.click();
      await new Promise((r) => setTimeout(r, 80));

      const notifyCountAfterUndo = window.__getHistoryCacheNotifyCount();
      const excludedBadgesAfterUndo = document.querySelectorAll('[data-excluded-recs-badge]').length;

      document.querySelector('[data-history-select-done]').click();
      await new Promise((r) => setTimeout(r, 40));
      const checkboxesAfterDone = document.querySelectorAll('[data-history-select-checkbox]').length;

      return {
        checkboxesBefore,
        checkboxesAfterToggle,
        notifyCountAfterBulkExclude,
        excludedBadgesAfterBulk,
        undoBannerVisible,
        excludedBadgesAfterUndo,
        notifyCountAfterUndo,
        checkboxesAfterDone,
      };
    })()`);

    expect(result.checkboxesBefore).toBe(0);
    expect(result.checkboxesAfterToggle).toBe(2);
    expect(result.notifyCountAfterBulkExclude).toBe(1);
    expect(result.excludedBadgesAfterBulk).toBe(2);
    expect(result.undoBannerVisible).toBe(true);
    expect(result.excludedBadgesAfterUndo).toBe(0);
    expect(result.notifyCountAfterUndo).toBe(1);
    expect(result.checkboxesAfterDone).toBe(0);
  });

  it("prunes Reading History selection when Rating filter hides selected reads and submits only visible IDs", async () => {
    const result = await session.evaluate<{
      countBeforeFilter: string;
      tagsBeforeFilter: string[];
      countAfterFilter: string;
      tagsAfterFilter: string[];
      submittedIds: number[];
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-history-select-checkbox="501"]').click();
      document.querySelector('[data-history-select-checkbox="502"]').click();
      await new Promise((r) => setTimeout(r, 40));

      const readRemoveTagOptions = () =>
        Array.from(
          document.querySelectorAll('[data-history-bulk-remove-select] option'),
        )
          .map((opt) => opt.value)
          .filter(Boolean);

      const countBeforeFilter =
        document.querySelector('[data-history-selected-count]')?.textContent?.trim() ?? '';
      const tagsBeforeFilter = readRemoveTagOptions();

      const ratingSelect = document.querySelector('#reading-history-rating-filter');
      ratingSelect.value = '5';
      ratingSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));

      const countAfterFilter =
        document.querySelector('[data-history-selected-count]')?.textContent?.trim() ?? '';
      const tagsAfterFilter = readRemoveTagOptions();

      document.querySelector('[data-history-bulk-exclude-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const bulkReq = h.getRequests().find((r) => r.url.includes('/api/reading-history/bulk-edit'));
      const submittedIds = bulkReq?.body?.ids ?? [];

      return {
        countBeforeFilter,
        tagsBeforeFilter,
        countAfterFilter,
        tagsAfterFilter,
        submittedIds,
      };
    })()`);

    expect(result.countBeforeFilter).toBe("2 selected");
    expect(result.tagsBeforeFilter).toEqual(["os", "systems"]);
    expect(result.countAfterFilter).toBe("1 selected");
    expect(result.tagsAfterFilter).toEqual(["systems"]);
    expect(result.submittedIds).toEqual([501]);
  });

  it("prunes Reading History selection when an individual card is removed during select mode", async () => {
    const result = await session.evaluate<{
      historyCountAfterDelete: string;
      historySubmittedIds: number[];
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-history-select-checkbox="501"]').click();
      document.querySelector('[data-history-select-checkbox="502"]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-remove-read-trigger="history-502"]').click();
      await new Promise((r) => setTimeout(r, 60));

      const historyCountAfterDelete =
        document.querySelector('[data-history-selected-count]')?.textContent?.trim() ?? '';
      document.querySelector('[data-history-bulk-exclude-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const historyBulkReq = h.getRequests().find((r) => r.url.includes('/api/reading-history/bulk-edit'));
      const historySubmittedIds = historyBulkReq?.body?.ids ?? [];

      return {
        historyCountAfterDelete,
        historySubmittedIds,
      };
    })()`);

    expect(result.historyCountAfterDelete).toBe("1 selected");
    expect(result.historySubmittedIds).toEqual([501]);
  });

  it("moves focus to a visible toolbar control instead of document.body when pruning clears the last selected book while Clear selection is focused", async () => {
    const result = await session.evaluate<{
      historyFocusWithRemainingVisible: string | null;
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-history-select-checkbox="502"]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-history-clear-selection]').focus();
      const ratingSelect = document.querySelector('#reading-history-rating-filter');
      ratingSelect.value = '5';
      ratingSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));

      const historyFocusWithRemainingVisible =
        document.activeElement?.hasAttribute('data-history-select-all')
          ? 'select-all'
          : document.activeElement?.hasAttribute('data-history-select-done')
            ? 'done'
            : document.activeElement?.tagName ?? null;

      return {
        historyFocusWithRemainingVisible,
      };
    })()`);

    expect(result.historyFocusWithRemainingVisible).toBe("select-all");
  });

  it("reflows Reading History bulk actions and shelf rename without horizontal overflow or clipped buttons at 320px", async () => {
    await session.setViewport(320, 640);
    await session.evaluate(`(() => {
      if (!document.querySelector('meta[name="viewport"]')) {
        document.head.insertAdjacentHTML("beforeend", '<meta name="viewport" content="width=device-width, initial-scale=1">');
      }
    })()`);
    try {
      const result = await session.evaluate<{
        innerWidth: number;
        bulkDocFits: boolean;
        bulkBarFits: boolean;
        bulkClippedSelectors: string[];
        renameDocFits: boolean;
        renameFormFits: boolean;
        renameClippedSelectors: string[];
        renameSaveVisible: boolean;
        renameCancelVisible: boolean;
      }>(`(async () => {
        const waitFor = async (fn, label) => {
          const deadline = Date.now() + 6000;
          while (Date.now() < deadline) {
            if (fn()) return;
            await new Promise((r) => setTimeout(r, 25));
          }
          throw new Error("Timed out waiting for: " + label);
        };

        await waitFor(() => window.innerWidth === 320, "320px layout");
        const h = window.__bulkCurationHarness;
        h.mountReadingHistory();
        await waitFor(() => Boolean(document.querySelector('[data-history-select-toggle]')), "history select toggle");

        document.querySelector('[data-history-select-toggle]').click();
        await waitFor(() => Boolean(document.querySelector('[data-history-bulk-bar]')), "history bulk bar");
        document.querySelector('[data-history-select-all]').click();
        await waitFor(
          () => document.querySelector('[data-history-selected-count]')?.textContent?.trim() === '2 selected',
          "2 selected",
        );

        const describeEl = (el) =>
          el.getAttribute('data-history-bulk-add-btn') !== null
            ? 'add-btn'
            : Array.from(el.attributes)
                .map((a) => a.name)
                .find((name) => name.startsWith('data-')) ?? el.tagName.toLowerCase();

        const findClipped = (container, selector) => {
          const box = container.getBoundingClientRect();
          const clipped = [];
          for (const el of container.querySelectorAll(selector)) {
            const rect = el.getBoundingClientRect();
            if (rect.width === 0 && rect.height === 0) continue;
            if (rect.left < box.left - 0.5 || rect.right > box.right + 0.5 || rect.right > 320.5) {
              clipped.push(describeEl(el) + ':' + Math.round(rect.left) + '..' + Math.round(rect.right) + '/box:' + Math.round(box.left) + '..' + Math.round(box.right));
            }
          }
          return clipped;
        };

        const bulkBar = document.querySelector('[data-history-bulk-bar]');
        const bulkBox = bulkBar.getBoundingClientRect();
        const bulkPaddingLeft = parseFloat(getComputedStyle(bulkBar).paddingLeft);
        const bulkDocFits = document.documentElement.scrollWidth <= 320;
        const bulkBarFits =
          bulkPaddingLeft >= 15 &&
          bulkBox.left >= -0.5 &&
          bulkBox.right <= 320.5 &&
          bulkBar.scrollWidth <= bulkBar.clientWidth + 1;
        const bulkClippedSelectors = findClipped(bulkBar, 'form, input, select, button');

        document.querySelector('[data-reading-history-more-filters]').click();
        await waitFor(
          () => Boolean(document.querySelector('[data-reading-history-shelf-browser-toggle]')),
          "history shelf browser toggle",
        );
        document.querySelector('[data-reading-history-shelf-browser-toggle]').click();
        await waitFor(
          () => Boolean(document.querySelector('[data-shelf-browser-room="Living Room"]')),
          "Living Room branch button",
        );
        document.querySelector('[data-shelf-browser-room="Living Room"]').click();
        await waitFor(
          () => Boolean(document.querySelector('[data-shelf-browser-rename-trigger="history"]')),
          "history shelf rename trigger",
        );
        document.querySelector('[data-shelf-browser-rename-trigger="history"]').click();
        await waitFor(
          () => Boolean(document.querySelector('[data-shelf-browser-rename-form="history"]')),
          "history shelf rename form",
        );

        const renameForm = document.querySelector('[data-shelf-browser-rename-form="history"]');
        const renameBox = renameForm.getBoundingClientRect();
        const renameDocFits = document.documentElement.scrollWidth <= 320;
        const renameFormFits =
          renameBox.left >= -0.5 &&
          renameBox.right <= 320.5 &&
          renameForm.scrollWidth <= renameForm.clientWidth + 1;
        const renameClippedSelectors = findClipped(renameForm, 'label, input, button');
        const saveRect = document.querySelector('[data-shelf-browser-rename-save="history"]').getBoundingClientRect();
        const cancelRect = document.querySelector('[data-shelf-browser-rename-cancel="history"]').getBoundingClientRect();

        return {
          innerWidth: window.innerWidth,
          bulkDocFits,
          bulkBarFits,
          bulkClippedSelectors,
          renameDocFits,
          renameFormFits,
          renameClippedSelectors,
          renameSaveVisible: saveRect.width > 0 && saveRect.right <= 320.5,
          renameCancelVisible: cancelRect.width > 0 && cancelRect.right <= 320.5,
        };
      })()`);

      expect(result.innerWidth).toBe(320);
      expect(result.bulkDocFits).toBe(true);
      expect(result.bulkBarFits).toBe(true);
      expect(result.bulkClippedSelectors).toEqual([]);
      expect(result.renameDocFits).toBe(true);
      expect(result.renameFormFits).toBe(true);
      expect(result.renameClippedSelectors).toEqual([]);
      expect(result.renameSaveVisible).toBe(true);
      expect(result.renameCancelVisible).toBe(true);
    } finally {
      await session.setViewport(1024, 900);
    }
  });

});
