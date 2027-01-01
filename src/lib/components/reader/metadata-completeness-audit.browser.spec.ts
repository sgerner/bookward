import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel missing-metadata audit strip, goal/world gaps, and bulk edit in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_metadata_audit_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_MetadataAuditHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";
            import type { ReadingGoalsMap } from "#lib/reading-goals.js";

            const cacheKey = {};
            const sessionKey = {};
            let decisionsSearch = $state("");
            let readingGoals = $state<ReadingGoalsMap>({
              "2026": { books_target: 10, pages_target: 3000, hours_target: 20 },
            });

            (window as unknown as Record<string, unknown>).__metadataAuditHost = {
              setSearch: (value: string) => {
                decisionsSearch = value;
              },
            };
          </script>

          <main>
            <h1 data-view-heading tabindex="-1">Reading History</h1>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              {decisionsSearch}
              browserTimeZone="UTC"
              todayIsoDate="2026-06-15"
              {readingGoals}
              profileHeaders={{}}
              onClearSearch={() => {
                decisionsSearch = "";
              }}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_metadata_audit_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_MetadataAuditHost.svelte";

          const historyRecords: Array<Record<string, unknown>> = [
            {
              id: 101,
              title: "Complete Print Classic",
              author: "Author One",
              additional_authors: "",
              isbn: "9780143127741",
              rating: 5,
              read_at: "2026-02-10",
              source: "manual",
              created_at: "2026-02-10T00:00:00Z",
              review: "",
              exclude_from_recommendations: false,
              tags: [],
              owned: true,
              book_format: "print",
              narrator: null,
              translator: null,
              original_language: "English",
              country: "United Kingdom",
              audio_minutes: null,
              shelf_location: null,
              acquisition_source: null,
              acquired_at: null,
              purchase_price: null,
              copy_condition: null,
              inventory_status: null,
              last_verified_at: null,
              recommended_by: null,
              moods: ["reflective"],
              pace: "medium",
              active_loan: null,
              awards: [],
              content_warnings: null,
              page_count: 340,
              genres: ["Literary Fiction"],
              cover_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
              rank_score: null,
              algorithm_score: null,
              algorithm_explanation: [],
              metadata_confidence: 0.9,
              completions: [{ id: 1, read_at: "2026-02-10", rating: 5, review: "" }],
              quotes: [],
              quote_count: 0,
            },
            {
              id: 102,
              title: "Translated Novel Without Country",
              author: "Author Two",
              additional_authors: "",
              isbn: "9780374533557",
              rating: 4,
              read_at: "2026-03-05",
              source: "manual",
              created_at: "2026-03-05T00:00:00Z",
              review: "",
              exclude_from_recommendations: false,
              tags: [],
              owned: false,
              book_format: "print",
              narrator: null,
              translator: "Translator A",
              original_language: null,
              country: null,
              audio_minutes: null,
              shelf_location: null,
              acquisition_source: null,
              acquired_at: null,
              purchase_price: null,
              copy_condition: null,
              inventory_status: null,
              last_verified_at: null,
              recommended_by: null,
              moods: ["mysterious"],
              pace: "slow",
              active_loan: null,
              awards: [],
              content_warnings: null,
              page_count: null,
              genres: ["Fiction"],
              cover_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
              rank_score: null,
              algorithm_score: null,
              algorithm_explanation: [],
              metadata_confidence: 0.8,
              completions: [{ id: 2, read_at: "2026-03-05", rating: 4, review: "" }],
              quotes: [],
              quote_count: 0,
            },
            {
              id: 103,
              title: "Audiobook Missing Duration",
              author: "Author Three",
              additional_authors: "",
              isbn: null,
              rating: 4.5,
              read_at: "2026-04-12",
              source: "manual",
              created_at: "2026-04-12T00:00:00Z",
              review: "",
              exclude_from_recommendations: false,
              tags: [],
              owned: false,
              book_format: "audiobook",
              narrator: "Narrator B",
              translator: null,
              original_language: null,
              country: null,
              audio_minutes: null,
              shelf_location: null,
              acquisition_source: null,
              acquired_at: null,
              purchase_price: null,
              copy_condition: null,
              inventory_status: null,
              last_verified_at: null,
              recommended_by: null,
              moods: [],
              pace: null,
              active_loan: null,
              awards: [],
              content_warnings: null,
              page_count: 420,
              genres: [],
              cover_url: "",
              rank_score: null,
              algorithm_score: null,
              algorithm_explanation: [],
              metadata_confidence: 0.7,
              completions: [{ id: 3, read_at: "2026-04-12", rating: 4.5, review: "" }],
              quotes: [],
              quote_count: 0,
            },
          ];

          const bulkEditRequests: Array<Record<string, unknown>> = [];
          (window as unknown as Record<string, unknown>).__bulkEditRequests = bulkEditRequests;

          const jsonResponse = (body: unknown) =>
            new Response(JSON.stringify(body), {
              status: 200,
              headers: { "content-type": "application/json" },
            });

          window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            const method = (init?.method ?? "GET").toUpperCase();

            if (url.includes("/api/reading-history/bulk-edit") && method === "POST") {
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              bulkEditRequests.push(body);
              const restoreItems = Array.isArray(body.restore_items)
                ? (body.restore_items as Array<Record<string, unknown>>)
                : null;
              const itemsOut: Array<Record<string, unknown>> = [];
              let updated = 0;

              if (restoreItems) {
                for (const restore of restoreItems) {
                  const rec = historyRecords.find((r) => r.id === restore.id);
                  if (!rec) continue;
                  const prevLang = (rec.original_language as string | null) ?? null;
                  const prevCountry = (rec.country as string | null) ?? null;
                  if ("original_language" in restore) {
                    rec.original_language = restore.original_language ?? null;
                  }
                  if ("country" in restore) {
                    rec.country = restore.country ?? null;
                  }
                  updated += 1;
                  itemsOut.push({
                    id: rec.id,
                    tags: rec.tags ?? [],
                    previous_tags: rec.tags ?? [],
                    exclude_from_recommendations: Boolean(rec.exclude_from_recommendations),
                    previous_excluded: Boolean(rec.exclude_from_recommendations),
                    original_language: rec.original_language ?? null,
                    previous_original_language: prevLang,
                    country: rec.country ?? null,
                    previous_country: prevCountry,
                    source: rec.source ?? "manual",
                    changed: true,
                    capped_tags: [],
                  });
                }
              } else {
                const ids = Array.isArray(body.ids) ? (body.ids as number[]) : [];
                for (const id of ids) {
                  const rec = historyRecords.find((r) => r.id === id);
                  if (!rec) continue;
                  const prevLang = (rec.original_language as string | null) ?? null;
                  const prevCountry = (rec.country as string | null) ?? null;
                  if ("original_language" in body) {
                    rec.original_language = body.original_language ?? null;
                  }
                  if ("country" in body) {
                    rec.country = body.country ?? null;
                  }
                  const changed =
                    rec.original_language !== prevLang || rec.country !== prevCountry;
                  if (changed) updated += 1;
                  itemsOut.push({
                    id: rec.id,
                    tags: rec.tags ?? [],
                    previous_tags: rec.tags ?? [],
                    exclude_from_recommendations: Boolean(rec.exclude_from_recommendations),
                    previous_excluded: Boolean(rec.exclude_from_recommendations),
                    original_language: rec.original_language ?? null,
                    previous_original_language: prevLang,
                    country: rec.country ?? null,
                    previous_country: prevCountry,
                    source: rec.source ?? "manual",
                    changed,
                    capped_tags: [],
                  });
                }
              }
              return jsonResponse({
                updated,
                skipped: 0,
                capped_count: 0,
                exclusion_changed_count: 0,
                items: itemsOut,
                job_id: null,
              });
            }

            if (url.match(/\\/api\\/reading-history\\/\\d+$/) && method === "PUT") {
              const id = Number(url.split("/").pop());
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              const rec = historyRecords.find((r) => r.id === id);
              if (rec) {
                Object.assign(rec, body);
              }
              return jsonResponse({ item: rec ?? {} });
            }

            if (url.includes("/api/reading-history/started-series")) {
              return jsonResponse({ items: [] });
            }
            if (url.includes("/api/reading-history/quotes/resurface")) {
              return jsonResponse({ quote: null });
            }
            if (url.includes("/api/reading-history")) {
              return jsonResponse({
                items: historyRecords,
                total: historyRecords.length,
              });
            }
            return jsonResponse({});
          }) as typeof fetch;

          const target = document.createElement("div");
          document.body.appendChild(target);
          mount(Host, { target });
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
      for (let i = 0; i < 80; i += 1) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return false;
    })()`);
    expect(ok, `Timed out waiting for: ${expr}`).toBe(true);
  }

  it("filters via missing-field chips, jumps from goal & world coverage gaps, updates counts on inline & bulk edits, and resets via Clear library filters", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-reading-history-tools-toggle]'))`);
    await session.evaluate(`document.querySelector('[data-reading-history-tools-toggle]').click()`);
    await waitForExpr(`Boolean(document.querySelector("[data-reading-history-metadata-audit]"))`);

    // 1. Check initial summary counts and goal/world coverage gap buttons
    const initial = await session.evaluate<{
      summary: string | undefined;
      pagesGap: string | undefined;
      audioGap: string | undefined;
      countryGap: string | undefined;
      languageGap: string | undefined;
    }>(`(() => ({
      summary: document.querySelector("[data-reading-history-metadata-audit-summary]")?.textContent?.trim(),
      pagesGap: document.querySelector("[data-reading-goal-missing-pages-btn]")?.textContent?.trim(),
      audioGap: document.querySelector("[data-reading-goal-missing-audio-btn]")?.textContent?.trim(),
      countryGap: document.querySelector("[data-world-coverage-missing-country-btn]")?.textContent?.trim(),
      languageGap: document.querySelector("[data-world-coverage-missing-language-btn]")?.textContent?.trim(),
    }))()`);

    expect(initial.summary).toContain("2 of 3 books missing details");
    expect(initial.pagesGap).toContain("1 read missing page count");
    expect(initial.audioGap).toContain("1 audiobook missing duration");
    expect(initial.countryGap).toContain("2 reads missing country");
    expect(initial.languageGap).toContain("2 reads missing language");

    // 2. Clicking goal missing-pages button activates page_count filter and expands audit strip
    await session.evaluate(`(() => {
      document.querySelector("[data-reading-goal-missing-pages-btn]")?.click();
    })()`);
    await waitForExpr(`document.querySelector('[data-reading-history-missing-pill="page_count"]')?.getAttribute("aria-pressed") === "true"`);

    const afterGoalJump = await session.evaluate<{
      titles: string[];
      audioCount: string | undefined;
    }>(`(() => ({
      titles: Array.from(document.querySelectorAll("article h2")).map((el) => el.textContent?.trim() ?? ""),
      audioCount: document.querySelector('[data-reading-history-missing-pill="audio_minutes"]')?.textContent?.trim(),
    }))()`);
    expect(afterGoalJump.titles).toEqual(["Translated Novel Without Country"]);
    // Audiobook-only check: only book 103 is an audiobook without duration
    expect(afterGoalJump.audioCount).toBe("Missing audio (1)");

    // 3. Clear library filters resets the missing-metadata filter
    await session.evaluate(`(() => {
      document.querySelector("[data-clear-reading-history-owned-format]")?.click();
    })()`);
    await waitForExpr(`document.querySelector('[data-reading-history-missing-pill="page_count"]')?.getAttribute("aria-pressed") === "false"`);

    const afterClearCount = await session.evaluate<number>(
      `document.querySelectorAll("article h2").length`,
    );
    expect(afterClearCount).toBe(3);

    // 4. Click world coverage "missing country" gap button -> filters to the 2 books lacking country
    await session.evaluate(`(() => {
      document.querySelector("[data-world-coverage-missing-country-btn]")?.click();
    })()`);
    await waitForExpr(`document.querySelector('[data-reading-history-missing-pill="country"]')?.getAttribute("aria-pressed") === "true"`);

    const missingCountryTitles = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll("article h2")).map((el) => el.textContent?.trim() ?? "")`,
    );
    expect(missingCountryTitles).toEqual([
      "Audiobook Missing Duration",
      "Translated Novel Without Country",
    ]);

    // 5. Inline edit country on book 102 -> missing country count drops from 2 to 1
    await session.openDetails(102);
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-read-country-input="102"]');
      input.value = "Japan";
      input.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForExpr(`(document.querySelector('[data-reading-history-missing-pill="country"]')?.textContent ?? "").includes("(1)")`);
    await session.closeDetails();

    const remainingCountryTitles = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll("article h2")).map((el) => el.textContent?.trim() ?? "")`,
    );
    expect(remainingCountryTitles).toEqual(["Audiobook Missing Duration"]);

    // 6. Switch to Missing language chip, enter select mode, select all visible, and bulk-edit language
    await session.evaluate(`(() => {
      document.querySelector('[data-reading-history-missing-pill="original_language"]')?.click();
    })()`);
    await waitForExpr(`document.querySelector('[data-reading-history-missing-pill="original_language"]')?.getAttribute("aria-pressed") === "true"`);

    await session.evaluate(`(() => {
      document.querySelector("[data-history-select-toggle]")?.click();
    })()`);
    await waitForExpr(`Boolean(document.querySelector("[data-history-bulk-bar]"))`);

    await session.evaluate(`(() => {
      document.querySelector("[data-history-select-all]")?.click();
    })()`);
    await waitForExpr(`(document.querySelector("[data-history-selected-count]")?.textContent ?? "").trim().startsWith("2 selected")`);

    await session.evaluate(`(() => {
      const input = document.querySelector("[data-history-bulk-language-input]");
      input.value = "Japanese";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector("[data-history-bulk-language-btn]")?.click();
    })()`);

    await waitForExpr(`(document.querySelector('[data-reading-history-missing-pill="original_language"]')?.textContent ?? "").includes("(0)")`);

    // World coverage missing language gap button disappears when count hits 0
    const afterBulk = await session.evaluate<{
      hasLanguageGapBtn: boolean;
      requests: Array<Record<string, unknown>>;
      undoVisible: boolean;
    }>(`(() => ({
      hasLanguageGapBtn: Boolean(document.querySelector("[data-world-coverage-missing-language-btn]")),
      requests: window.__bulkEditRequests,
      undoVisible: Boolean(document.querySelector("[data-history-bulk-undo-btn]")),
    }))()`);

    expect(afterBulk.hasLanguageGapBtn).toBe(false);
    expect(afterBulk.undoVisible).toBe(true);
    expect(afterBulk.requests[0]).toMatchObject({
      original_language: "Japanese",
    });

    // 7. Undo bulk language edit restores missing count back to 2
    await session.evaluate(`(() => {
      document.querySelector("[data-history-bulk-undo-btn]")?.click();
    })()`);
    await waitForExpr(`(document.querySelector('[data-reading-history-missing-pill="original_language"]')?.textContent ?? "").includes("(2)")`);
  }, 60_000);
});
