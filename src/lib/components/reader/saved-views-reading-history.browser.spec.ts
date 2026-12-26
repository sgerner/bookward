import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel SavedViewsBar live counts, apply, and inline editing in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_history_saved_views_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_HistorySavedViewsHost.svelte": `
          <script lang="ts">
            import type { SubmitFunction } from "$app/forms";
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";
            import {
              normalizeFilterPresetFilters,
              type SavedFilterPreset,
            } from "#lib/filter-presets.js";

            const cacheKey = {};
            const sessionKey = {};
            let decisionsSearch = $state("");
            let presets = $state<SavedFilterPreset[]>([
              {
                id: "owned-missing-cover",
                name: "Owned missing cover",
                view: "history",
                filters: normalizeFilterPresetFilters("history", {
                  owned_only: true,
                  missing_metadata: "cover_url",
                }),
              },
              {
                id: "five-star-reads",
                name: "5-star reads",
                view: "history",
                filters: normalizeFilterPresetFilters("history", {
                  rating: "5",
                }),
              },
            ]);
            const submittedActions: Array<{
              action: string;
              fields: Record<string, string>;
            }> = [];

            const setPending =
              (_key: string): SubmitFunction =>
              ({ action, formData, cancel }) => {
                cancel();
                const fields: Record<string, string> = {};
                for (const [k, v] of formData.entries()) {
                  fields[k] = String(v);
                }
                const actionName = action.search || "";
                submittedActions.push({ action: actionName, fields });

                if (actionName.includes("saveFilterPreset")) {
                  const nextId = fields.name
                    .trim()
                    .toLowerCase()
                    .replace(/[^a-z0-9]+/g, "-");
                  presets = [
                    ...presets,
                    {
                      id: nextId,
                      name: fields.name.trim(),
                      view: "history",
                      filters: normalizeFilterPresetFilters(
                        "history",
                        JSON.parse(fields.filters || "{}"),
                      ),
                    },
                  ];
                } else if (actionName.includes("updateFilterPreset")) {
                  const targetId = fields.id;
                  const nextFilters = normalizeFilterPresetFilters(
                    "history",
                    JSON.parse(fields.filters || "{}"),
                  );
                  presets = presets.map((item) =>
                    item.id === targetId
                      ? {
                          ...item,
                          name: fields.name.trim(),
                          filters: nextFilters,
                        }
                      : item,
                  );
                } else if (actionName.includes("deleteFilterPreset")) {
                  presets = presets.filter((item) => item.id !== fields.id);
                }
              };

            (window as unknown as Record<string, unknown>).__historySavedViewsHost = {
              getSubmittedActions: () => submittedActions,
              getPresets: () => presets,
              getSearch: () => decisionsSearch,
            };
          </script>

          <main>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              {decisionsSearch}
              browserTimeZone="UTC"
              profileHeaders={{}}
              savedFilterPresets={presets}
              onSetSearch={(query) => {
                decisionsSearch = query;
              }}
              {setPending}
              isPending={() => false}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_history_saved_views_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_HistorySavedViewsHost.svelte";

          const makeRead = (
            id: number,
            overrides: Record<string, unknown> = {},
          ) => ({
            id,
            title: "Book " + id,
            author: "Author " + id,
            additional_authors: "",
            rating: 4,
            read_at: "2025-02-10",
            created_at: "2025-02-10 12:00:00",
            source: "manual",
            review: "",
            genres: ["Fiction"],
            tags: [],
            owned: false,
            book_format: "",
            shelf_location: "",
            inventory_status: null,
            copy_condition: "",
            acquisition_source: "",
            recommended_by: "",
            active_loan: null,
            page_count: 300,
            audio_minutes: null,
            cover_url: "https://example.com/cover.jpg",
            isbn: "9781635575637",
            isbn13: "9781635575637",
            isbn10: null,
            original_language: "en",
            country: "GB",
            moods: [],
            pace: null,
            exclude_from_recommendations: false,
            rank_score: null,
            algorithm_score: 85,
            algorithm_explanation: [],
            metadata_confidence: 1,
            completions: [],
            quotes: [],
            quote_count: 0,
            ...overrides,
          });

          let reads = [
            makeRead(1, {
              title: "Piranesi",
              author: "Susanna Clarke",
              rating: 5,
              read_at: "2025-02-10",
              created_at: "2025-02-10 12:00:00",
              source: "goodreads",
              genres: ["Fantasy"],
              tags: ["favorites"],
              owned: true,
              book_format: "print",
              page_count: 272,
              cover_url: "",
              moods: ["mysterious"],
              pace: "medium",
            }),
            makeRead(2, {
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              rating: 4,
              read_at: "2025-01-15",
              created_at: "2025-01-15 12:00:00",
              source: "manual",
              genres: ["Sci-Fi"],
              owned: true,
              book_format: "ebook",
              page_count: 304,
              cover_url: "https://example.com/lhod.jpg",
              country: "US",
              moods: ["reflective"],
              pace: "slow",
            }),
            makeRead(3, {
              title: "Project Hail Mary",
              author: "Andy Weir",
              rating: 5,
              read_at: "2024-11-20",
              created_at: "2024-11-20 12:00:00",
              source: "goodreads",
              genres: ["Sci-Fi"],
              owned: false,
              book_format: "audiobook",
              page_count: null,
              audio_minutes: 970,
              cover_url: "",
              country: "US",
              moods: ["funny"],
              pace: "fast",
            }),
          ];

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            if (url.includes("/api/reading-history") && (!init?.method || init.method === "GET")) {
              return new Response(
                JSON.stringify({ items: reads, total: reads.length }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/started-series")) {
              return new Response(JSON.stringify({ items: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/lists")) {
              return new Response(JSON.stringify({ lists: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/relationships")) {
              return new Response(JSON.stringify({ relationships: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            return new Response(JSON.stringify({}), {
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

  async function waitForExpr(expr: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${expr});
    })()`);
    expect(ok).toBe(true);
  }

  it("displays live match counts, applies history presets, and supports inline rename and filter overwrite", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-reading-history-saved-views-toggle]'))`);
    await session.evaluate(`document.querySelector('[data-reading-history-saved-views-toggle]').click()`);
    await waitForExpr(
      `document.querySelector('[data-saved-view-count="owned-missing-cover"]')?.textContent?.trim() === "1"`,
    );

    const initialCounts = await session.evaluate<{
      ownedMissingCover: string | undefined;
      fiveStar: string | undefined;
    }>(`({
      ownedMissingCover: document.querySelector('[data-saved-view-count="owned-missing-cover"]')?.textContent?.trim(),
      fiveStar: document.querySelector('[data-saved-view-count="five-star-reads"]')?.textContent?.trim(),
    })`);
    expect(initialCounts).toEqual({
      ownedMissingCover: "1",
      fiveStar: "2",
    });

    // Clicking a Reading History saved view chip applies its filters
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="owned-missing-cover"]').click();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-saved-view-chip="owned-missing-cover"]')?.getAttribute('aria-pressed') === 'true'`,
    );

    const filteredInfo = await session.evaluate<{
      text: string;
      hasPiranesi: boolean;
      hasLeftHand: boolean;
    }>(`(() => {
      const text = document.body.textContent || "";
      return {
        text,
        hasPiranesi: text.includes("Piranesi"),
        hasLeftHand: text.includes("The Left Hand of Darkness"),
      };
    })()`);
    expect(filteredInfo.hasPiranesi).toBe(true);
    expect(filteredInfo.hasLeftHand).toBe(false);

    // Click Edit on the chip, rename it, and check "Update filters to current"
    await session.evaluate(`(() => {
      document.querySelector('[data-edit-saved-view="five-star-reads"]').click();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-edit-view-name-input]') !== null`,
    );

    await session.evaluate(`(() => {
      const input = document.querySelector('[data-edit-view-name-input]');
      input.value = "Owned cover audit";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      const checkbox = document.querySelector('[data-edit-view-update-filters]');
      checkbox.click();
      document.querySelector('[data-edit-view-submit]').click();
    })()`);

    await waitForExpr(
      `Boolean(document.querySelector('[data-saved-view-chip="five-star-reads"]')?.textContent?.includes("Owned cover audit"))`,
    );

    // After overwriting filters to current (owned_only + missing cover_url), its live count updates from 2 -> 1
    const afterEdit = await session.evaluate<{
      count: string | undefined;
      actions: Array<{ action: string; fields: Record<string, string> }>;
    }>(`(() => {
      const host = window.__historySavedViewsHost;
      return {
        count: document.querySelector('[data-saved-view-count="five-star-reads"]')?.textContent?.trim(),
        actions: host.getSubmittedActions(),
      };
    })()`);

    expect(afterEdit.count).toBe("1");
    expect(afterEdit.actions[0]?.action).toContain("updateFilterPreset");
    expect(afterEdit.actions[0]?.fields.id).toBe("five-star-reads");
    expect(afterEdit.actions[0]?.fields.name).toBe("Owned cover audit");
    const updatedFilters = JSON.parse(
      afterEdit.actions[0]?.fields.filters ?? "{}",
    ) as Record<string, unknown>;
    expect(updatedFilters.owned_only).toBe(true);
    expect(updatedFilters.missing_metadata).toBe("cover_url");
  });
});
