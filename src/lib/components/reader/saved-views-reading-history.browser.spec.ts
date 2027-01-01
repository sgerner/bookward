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
            import type {
              CustomFieldDefinition,
              CustomFieldValuesMap,
            } from "#lib/custom-fields.js";

            const customFieldDefinitions: CustomFieldDefinition[] = [
              {
                id: 1,
                slug: "signed_copy",
                label: "Signed copy",
                field_type: "boolean",
                options: [],
                sort_order: 0,
                created_at: "2026-01-01T00:00:00Z",
                updated_at: "2026-01-01T00:00:00Z",
              },
              {
                id: 2,
                slug: "gift_giver",
                label: "Gift giver",
                field_type: "text",
                options: [],
                sort_order: 1,
                created_at: "2026-01-01T00:00:00Z",
                updated_at: "2026-01-01T00:00:00Z",
              },
            ];
            const customFieldReadValues: Record<string, CustomFieldValuesMap> = {
              "1": { signed_copy: true, gift_giver: "Alice Smith" },
              "2": { signed_copy: false },
            };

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
              {
                id: "signed-reads",
                name: "Signed reads",
                view: "history",
                filters: normalizeFilterPresetFilters("history", {
                  custom_field: {
                    field: "signed_copy",
                    operator: "eq",
                    value: "true",
                  },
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
              {customFieldDefinitions}
              {customFieldReadValues}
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

  it("persists, counts, applies, and clears custom-field history presets and shows filter reset on custom-only zero matches", async () => {
    await waitForExpr(
      `document.querySelector('[data-saved-view-count="signed-reads"]')?.textContent?.trim() === "1"`,
    );

    // Apply preset with custom_field -> filters to Piranesi only and marks chip active
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="signed-reads"]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-saved-view-chip="signed-reads"]')?.getAttribute('aria-pressed') === 'true'`,
    );

    const afterSignedApply = await session.evaluate<{
      hasPiranesi: boolean;
      hasLeftHand: boolean;
      hasProjectHailMary: boolean;
    }>(`(() => {
      const text = document.body.textContent || "";
      return {
        hasPiranesi: text.includes("Piranesi"),
        hasLeftHand: text.includes("The Left Hand of Darkness"),
        hasProjectHailMary: text.includes("Project Hail Mary"),
      };
    })()`);
    expect(afterSignedApply).toEqual({
      hasPiranesi: true,
      hasLeftHand: false,
      hasProjectHailMary: false,
    });

    // Apply a preset WITHOUT a custom field -> clears the active custom-field filter
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="owned-missing-cover"]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-saved-view-chip="owned-missing-cover"]')?.getAttribute('aria-pressed') === 'true'`,
    );

    // Open More filters, verify custom field was cleared, then set a text custom-field filter and save a preset
    await session.evaluate(`(() => {
      const toggle = Array.from(document.querySelectorAll("button")).find((btn) =>
        (btn.textContent || "").includes("More filters"),
      );
      if (toggle && toggle.getAttribute("aria-expanded") !== "true") {
        toggle.click();
      }
    })()`);
    await waitForExpr(
      `document.querySelector('[data-custom-field-filter-select="history"]') !== null`,
    );

    const clearedSelectValue = await session.evaluate<string>(
      `document.querySelector('[data-custom-field-filter-select="history"]')?.value ?? ""`,
    );
    expect(clearedSelectValue).toBe("");

    // Reset all filters first so we test a custom-only filter
    await session.evaluate(`(() => {
      const select = document.querySelector('[data-custom-field-filter-select="history"]');
      select.value = "gift_giver";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelector('[data-custom-field-filter-value="history"]') !== null`,
    );
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-custom-field-filter-value="history"]');
      input.value = "alice";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    // Save current filters (including custom_field) as a new history preset
    await session.evaluate(`(() => {
      document.querySelector('[data-edit-view-cancel]')?.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-open-save-view-btn]') !== null`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-open-save-view-btn]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-save-view-name-input]') !== null`,
    );
    await session.evaluate(`(() => {
      const nameInput = document.querySelector('[data-save-view-name-input]');
      nameInput.value = "Alice gifts";
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-save-view-submit]').click();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-saved-view-count="alice-gifts"]')?.textContent?.trim() === "1"`,
    );

    const savedCustomAction = await session.evaluate<{
      customField: unknown;
      chipPressed: string | null;
    }>(`(() => {
      const actions = window.__historySavedViewsHost.getSubmittedActions();
      const saveAction = actions.find((a) => a.action.includes("saveFilterPreset"));
      const parsed = saveAction ? JSON.parse(saveAction.fields.filters || "{}") : {};
      return {
        customField: parsed.custom_field,
        chipPressed: document.querySelector('[data-saved-view-chip="alice-gifts"]')?.getAttribute('aria-pressed') ?? null,
      };
    })()`);
    expect(savedCustomAction.customField).toEqual({
      field: "gift_giver",
      operator: "contains",
      value: "alice",
    });
    expect(savedCustomAction.chipPressed).toBe("true");

    // Clear all filters, then apply ONLY a custom-field filter that matches zero books
    await session.evaluate(`(() => {
      // Clear owned_only + missing_metadata by applying signed-reads then changing to non-matching value
      document.querySelector('[data-saved-view-chip="signed-reads"]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-saved-view-chip="signed-reads"]')?.getAttribute('aria-pressed') === 'true'`,
    );
    await session.evaluate(`(() => {
      const select = document.querySelector('[data-custom-field-filter-select="history"]');
      select.value = "gift_giver";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelector('[data-custom-field-filter-value="history"]') !== null`,
    );
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-custom-field-filter-value="history"]');
      input.value = "NobodyMatchesThisValue";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForExpr(
      `document.querySelector('[data-clear-filters]') !== null`,
    );

    const zeroMatchState = await session.evaluate<{
      text: string;
      hasFilterEmptyHeading: boolean;
      hasImportPrompt: boolean;
      hasClearButton: boolean;
    }>(`(() => {
      const text = document.body.textContent || "";
      return {
        text,
        hasFilterEmptyHeading: text.includes("No read books match these filters"),
        hasImportPrompt: text.includes("No read books yet"),
        hasClearButton: document.querySelector('[data-clear-filters]') !== null,
      };
    })()`);
    expect(zeroMatchState.hasFilterEmptyHeading).toBe(true);
    expect(zeroMatchState.hasImportPrompt).toBe(false);
    expect(zeroMatchState.hasClearButton).toBe(true);

    // Clicking Clear filters resets the custom-only filter and restores all 3 books
    await session.evaluate(`(() => {
      document.querySelector('[data-clear-filters]').click();
    })()`);
    await waitForExpr(
      `(document.body.textContent || "").includes("Project Hail Mary")`,
    );
  });
});
