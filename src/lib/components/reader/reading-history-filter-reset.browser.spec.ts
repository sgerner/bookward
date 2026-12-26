import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel centralized filter reset on linked-book and quote jumps in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_history_filter_reset_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_HistoryFilterResetHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";
            import type { BookRelationshipRecord } from "#lib/book-relationships.js";

            const cacheKey = {};
            const sessionKey = {};
            let decisionsSearch = $state("");
            let clearSearchCalls = 0;

            const relationships: BookRelationshipRecord[] = [
              {
                id: 11,
                relationship_type: "prequel",
                inverse_type: "sequel_or_follows",
                note: "",
                created_at: "2026-04-01T00:00:00Z",
                updated_at: "2026-04-01T00:00:00Z",
                source: {
                  book_type: "read",
                  read_id: 1,
                  candidate_id: null,
                  title: "Piranesi",
                  author: "Susanna Clarke",
                  status: "read",
                },
                target: {
                  book_type: "read",
                  read_id: 35,
                  candidate_id: null,
                  title: "The Left Hand of Darkness",
                  author: "Ursula K. Le Guin",
                  status: "read",
                },
              },
              {
                id: 12,
                relationship_type: "companion",
                inverse_type: "companion_to",
                note: "",
                created_at: "2026-04-01T00:00:00Z",
                updated_at: "2026-04-01T00:00:00Z",
                source: {
                  book_type: "read",
                  read_id: 1,
                  candidate_id: null,
                  title: "Piranesi",
                  author: "Susanna Clarke",
                  status: "read",
                },
                target: {
                  book_type: "read",
                  read_id: 2,
                  candidate_id: null,
                  title: "A Memory Called Empire",
                  author: "Arkady Martine",
                  status: "read",
                },
              },
            ];

            (window as unknown as Record<string, unknown>).__filterResetHost = {
              setSearch: (value: string) => {
                decisionsSearch = value;
              },
              getSearch: () => decisionsSearch,
              getClearSearchCalls: () => clearSearchCalls,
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
              bookRelationships={relationships}
              onClearSearch={() => {
                clearSearchCalls += 1;
                decisionsSearch = "";
              }}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_history_filter_reset_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_HistoryFilterResetHost.svelte";

          const makeHistoryItem = (
            id: number,
            overrides: Record<string, unknown> = {},
          ) => {
            const day = String(Math.max(1, 28 - (id % 27))).padStart(2, "0");
            const month = id <= 20 ? "02" : "01";
            const readAt = "2026-" + month + "-" + day;
            return {
              id,
              title: "History Book " + id,
              author: "Author " + id,
              additional_authors: "",
              rating: 4,
              read_at: readAt,
              source: "manual",
              created_at: readAt + " 12:00:00",
              review: "",
              exclude_from_recommendations: false,
              owned: false,
              book_format: "",
              shelf_location: "",
              inventory_status: "unverified",
              copy_condition: "",
              acquisition_source: "",
              recommended_by: "",
              active_loan: null,
              page_count: 300,
              genres: ["Fiction"],
              rank_score: null,
              algorithm_score: 85,
              algorithm_explanation: [],
              metadata_confidence: 1,
              completions: [
                {
                  id: 1000 + id,
                  read_id: id,
                  read_at: readAt,
                  rating: 4,
                  review: "",
                  source: "manual",
                  created_at: readAt + " 12:00:00",
                },
              ],
              quotes: [],
              quote_count: 0,
              ...overrides,
            };
          };

          const items = [
            makeHistoryItem(1, {
              title: "Piranesi",
              author: "Susanna Clarke",
              read_at: "2026-03-20",
              created_at: "2026-03-20 12:00:00",
              owned: true,
              inventory_status: "present",
              copy_condition: "fine",
              active_loan: {
                id: 701,
                direction: "hold",
                counterparty: "Central Library",
                due_at: "2026-04-20",
                note: "",
                returned_at: null,
                created_at: "2026-03-01T00:00:00Z",
                updated_at: "2026-03-01T00:00:00Z",
              },
            }),
            makeHistoryItem(2, {
              title: "A Memory Called Empire",
              author: "Arkady Martine",
              read_at: "2026-03-19",
              created_at: "2026-03-19 12:00:00",
              owned: true,
              inventory_status: "present",
              copy_condition: "fine",
              active_loan: {
                id: 702,
                direction: "borrowed",
                counterparty: "Neighborhood Library",
                due_at: "2026-04-15",
                note: "",
                returned_at: null,
                created_at: "2026-03-02T00:00:00Z",
                updated_at: "2026-03-02T00:00:00Z",
              },
            }),
            ...Array.from({ length: 32 }, (_, idx) =>
              makeHistoryItem(idx + 3, {
                read_at: "2025-12-" + String(31 - Math.min(idx, 30)).padStart(2, "0"),
                created_at: "2025-12-01 12:00:00",
              }),
            ),
            makeHistoryItem(35, {
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              read_at: "2024-01-01",
              created_at: "2024-01-01 12:00:00",
              inventory_status: "unverified",
              copy_condition: "good",
              active_loan: null,
              quotes: [
                {
                  id: 501,
                  read_id: 35,
                  quote_text: "Light is the left hand of darkness.",
                  location_type: "page",
                  location_value: "233",
                  note: "Core epigraph",
                  created_at: "2024-01-01 12:05:00",
                  updated_at: "2024-01-01 12:05:00",
                },
              ],
              quote_count: 1,
            }),
          ];

          const jsonResponse = (body: unknown, status = 200) =>
            new Response(JSON.stringify(body), {
              status,
              headers: { "content-type": "application/json" },
            });

          window.fetch = async (input) => {
            const url =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.toString()
                  : input.url;
            if (url.startsWith("/api/reading-history/scores")) {
              return jsonResponse({ scores: {} });
            }
            if (url === "/api/reading-history") {
              return jsonResponse({ items: structuredClone(items) });
            }
            if (url.startsWith("/api/quotes/resurface")) {
              return jsonResponse({
                quote: {
                  id: 501,
                  read_id: 35,
                  book_title: "The Left Hand of Darkness",
                  book_author: "Ursula K. Le Guin",
                  quote_text: "Light is the left hand of darkness.",
                  location_type: "page",
                  location_value: "233",
                  note: "Core epigraph",
                  created_at: "2024-01-01 12:05:00",
                  updated_at: "2024-01-01 12:05:00",
                },
                total_quotes: 1,
              });
            }
            if (url.startsWith("/api/relationships")) {
              return jsonResponse({ relationships: [] });
            }
            return jsonResponse({ items: [] });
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

  it("clears hold, verification, and condition filters and expands pagination when following a hidden linked read", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-read-card="1"]'))`);

    await session.evaluate(`(() => { document.querySelector('[data-reading-history-more-filters]').click(); document.querySelector('[data-reading-history-tools-toggle]').click(); })()`);
    await waitForExpr(`Boolean(document.querySelector('[data-reading-history-on-hold-only]') && document.querySelector('[data-reading-history-quotes-search-toggle]'))`);

    // 1. On-hold filter hides read 35 (which is also past the initial 30-item page)
    await session.evaluate(`(() => {
      document.querySelector('[data-reading-history-on-hold-only]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-reading-history-on-hold-only]')?.getAttribute('aria-pressed') === 'true' && !document.querySelector('[data-read-card="35"]')`,
    );

    await session.openDetails(1);
    await session.evaluate(`(() => {
      document.querySelector('[data-book-relationship-nav=\"11\"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute('data-book-relationships-toggle') === 'read-35'`,
    );
    await session.closeDetails();

    const holdReset = await session.evaluate<string | null>(
      `document.querySelector('[data-reading-history-on-hold-only]')?.getAttribute('aria-pressed') ?? null`,
    );
    expect(holdReset).toBe("false");

    // 2. Inventory verification filter ("present") hides read 35
    await session.evaluate(`(() => {
      const sel = document.querySelector('[data-reading-history-inventory-filter]');
      sel.value = 'present';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await waitForExpr(
      `!document.querySelector('[data-read-card="35"]')`,
    );

    await session.openDetails(1);
    await session.evaluate(`(() => {
      document.querySelector('[data-book-relationship-nav=\"11\"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute('data-book-relationships-toggle') === 'read-35'`,
    );
    await session.closeDetails();

    const inventoryReset = await session.evaluate<string>(
      `document.querySelector('[data-reading-history-inventory-filter]')?.value ?? ''`,
    );
    expect(inventoryReset).toBe("all");

    // 3. Copy condition filter ("fine") hides read 35
    await session.evaluate(`(() => {
      const sel = document.querySelector('[data-reading-history-condition-filter]');
      sel.value = 'fine';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await waitForExpr(
      `!document.querySelector('[data-read-card="35"]')`,
    );

    await session.openDetails(1);
    await session.evaluate(`(() => {
      document.querySelector('[data-book-relationship-nav=\"11\"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute('data-book-relationships-toggle') === 'read-35'`,
    );
    await session.closeDetails();

    const conditionReset = await session.evaluate<string>(
      `document.querySelector('[data-reading-history-condition-filter]')?.value ?? ''`,
    );
    expect(conditionReset).toBe("");
  });

  it("preserves active filters when the linked read is already visible in filteredReadingHistory", async () => {
    await session.evaluate(`(() => {
      const sel = document.querySelector('[data-reading-history-condition-filter]');
      sel.value = 'fine';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelector('[data-reading-history-condition-filter]')?.value === 'fine' && Boolean(document.querySelector('[data-read-card="2"]'))`,
    );

    await session.openDetails(1);
    await session.evaluate(`(() => {
      document.querySelector('[data-book-relationship-nav=\"12\"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute('data-book-relationships-toggle') === 'read-2'`,
    );
    await session.closeDetails();

    const conditionAfter = await session.evaluate<string>(
      `document.querySelector('[data-reading-history-condition-filter]')?.value ?? ''`,
    );
    expect(conditionAfter).toBe("fine");

    // Reset condition filter for subsequent tests
    await session.evaluate(`(() => {
      const sel = document.querySelector('[data-reading-history-condition-filter]');
      sel.value = '';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
  });

  it("clears loan, hold, and search filters when jumping from a quote to a hidden book", async () => {
    await session.evaluate(
      `document.querySelector('[data-reading-history-quotes-search-toggle]').click()`,
    );
    await waitForExpr(
      `Boolean(document.querySelector('[data-rediscover-quote-open="35"]'))`,
    );

    // 1. On-loan filter hides read 35
    await session.evaluate(`(() => {
      document.querySelector('[data-reading-history-on-loan-only]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-reading-history-on-loan-only]')?.getAttribute('aria-pressed') === 'true' && !document.querySelector('[data-read-card="35"]')`,
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-rediscover-quote-open="35"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute('data-book-quotes-toggle') === '35'`,
    );
    await session.closeDetails();

    const loanReset = await session.evaluate<string | null>(
      `document.querySelector('[data-reading-history-on-loan-only]')?.getAttribute('aria-pressed') ?? null`,
    );
    expect(loanReset).toBe("false");

    // 2. On-hold filter hides read 35
    await session.evaluate(`(() => {
      document.querySelector('[data-reading-history-on-hold-only]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-reading-history-on-hold-only]')?.getAttribute('aria-pressed') === 'true' && !document.querySelector('[data-read-card="35"]')`,
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-rediscover-quote-open="35"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute('data-book-quotes-toggle') === '35'`,
    );
    await session.closeDetails();

    const holdReset = await session.evaluate<string | null>(
      `document.querySelector('[data-reading-history-on-hold-only]')?.getAttribute('aria-pressed') ?? null`,
    );
    expect(holdReset).toBe("false");

    // 3. decisionsSearch hides read 35
    await session.evaluate(`(() => {
      window.__filterResetHost.setSearch("Piranesi");
    })()`);
    await waitForExpr(
      `window.__filterResetHost.getSearch() === "Piranesi" && !document.querySelector('[data-read-card="35"]')`,
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-rediscover-quote-open="35"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute('data-book-quotes-toggle') === '35'`,
    );
    await session.evaluate(
      `(window.__drawerOpen = Boolean(document.querySelector('[data-book-quotes-section="35"]')))`,
    );
    await session.closeDetails();

    const searchState = await session.evaluate<{
      search: string;
      clearCalls: number;
      drawerOpen: boolean;
    }>(`(() => ({
      search: window.__filterResetHost.getSearch(),
      clearCalls: window.__filterResetHost.getClearSearchCalls(),
      drawerOpen: window.__drawerOpen,
    }))()`);
    expect(searchState.search).toBe("");
    expect(searchState.clearCalls).toBeGreaterThan(0);
    expect(searchState.drawerOpen).toBe(true);
  });
});
