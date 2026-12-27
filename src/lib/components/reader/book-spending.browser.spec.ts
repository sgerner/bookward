import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel spending & acquisition analytics in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_book_spending_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_BookSpendingHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";

            const cacheKey = {};
            const sessionKey = {};
            let shortlistLoaded = $state(true);
            let shortlistCount = $state(3);
            const shortlistBooks = [
              {
                id: 501,
                title: "The Dispossessed",
                owned: true,
                acquired_at: "2026-08-12",
                purchase_price: "$22.00",
                acquisition_source: "Powell's",
              },
              {
                id: 502,
                title: "A Memory Called Empire",
                owned: true,
                acquired_at: "2026-09-01",
                purchase_price: "15 EUR",
                acquisition_source: "Bookshop.org",
              },
              {
                id: 503,
                title: "Unread Wishlist Book",
                owned: false,
                acquired_at: null,
                purchase_price: null,
                acquisition_source: null,
              },
            ];

            (window as unknown as Record<string, unknown>).__setShortlistState = (
              loaded: boolean,
              count: number,
            ) => {
              shortlistLoaded = loaded;
              shortlistCount = count;
            };
          </script>

          <div data-sticky-shell class="min-h-screen bg-surface-50-950 text-surface-950-50">
            <main id="main-content" class="mx-auto max-w-5xl p-6">
              <ReadingHistoryPanel
                {cacheKey}
                {sessionKey}
                isOpen={true}
                serverHistory={[]}
                decisionsSearch=""
                todayIsoDate="2026-12-19"
                browserTimeZone="UTC"
                profileHeaders={{}}
                shortlistBooks={shortlistLoaded ? shortlistBooks : []}
                {shortlistCount}
                {shortlistLoaded}
                announceActionSuccess={() => {}}
                announceActionError={() => {}}
              />
            </main>
          </div>
        `,
        "src/lib/components/reader/__virtual_book_spending_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_BookSpendingHost.svelte";

          const items = [
            {
              id: 1,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              additional_authors: "",
              rating: 5,
              read_at: "2026-03-14",
              page_count: 304,
              genres: ["Science Fiction"],
              book_format: "print",
              owned: true,
              acquired_at: "2026-01-10",
              purchase_price: "$18.50",
              acquisition_source: "Powell's",
              source: "manual",
              created_at: "2026-03-14T12:00:00Z",
              rank_score: null,
              algorithm_score: 96,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 2,
              title: "Piranesi",
              author: "Susanna Clarke",
              additional_authors: "",
              rating: 4.5,
              read_at: "2026-06-05",
              page_count: 245,
              genres: ["Fantasy"],
              book_format: "ebook",
              owned: true,
              acquired_at: "2026-02",
              purchase_price: "12 EUR",
              acquisition_source: "powell's",
              source: "manual",
              created_at: "2026-06-05T12:00:00Z",
              rank_score: null,
              algorithm_score: 92,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 3,
              title: "Exhalation",
              author: "Ted Chiang",
              additional_authors: "",
              rating: 5,
              read_at: "2026-07-10",
              page_count: 352,
              genres: ["Short Stories"],
              book_format: "print",
              owned: false,
              acquired_at: "2026-06-20",
              purchase_price: "Free",
              acquisition_source: "Library",
              source: "manual",
              created_at: "2026-07-10T12:00:00Z",
              rank_score: null,
              algorithm_score: 95,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 4,
              title: "The Fifth Season",
              author: "N. K. Jemisin",
              additional_authors: "",
              rating: 5,
              read_at: "2025-11-10",
              page_count: 512,
              genres: ["Fantasy"],
              book_format: "print",
              owned: true,
              acquired_at: "2025-09-01",
              purchase_price: "approx 15",
              acquisition_source: "Thrift Store",
              source: "manual",
              created_at: "2025-11-10T12:00:00Z",
              rank_score: null,
              algorithm_score: 94,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          window.fetch = async (input, init) => {
            const url =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.href
                  : input.url;
            const method = (init?.method ?? "GET").toUpperCase();

            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history") && method === "GET") {
              return new Response(JSON.stringify({ items }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            return new Response(JSON.stringify({}), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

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

  it("renders BookSpendingSection collapsed by default and expands with isolated currencies, yearly rows, backlog, and unparsed note", async () => {
    const initial = await session.evaluate<{
      toggleExists: boolean;
      ariaExpanded: string | null;
      bodyPresent: boolean;
      summaryText: string;
    }>(`(async () => {
      for (let i = 0; i < 60; i++) {
        if (document.querySelector('[data-book-spending-summary]')) break;
        await new Promise((r) => setTimeout(r, 50));
      }
      const toggle = document.querySelector('[data-book-spending-toggle]');
      const body = document.querySelector('[data-book-spending-body]');
      const summary = document.querySelector('[data-book-spending-summary]');
      return {
        toggleExists: Boolean(toggle),
        ariaExpanded: toggle?.getAttribute('aria-expanded') ?? null,
        bodyPresent: Boolean(body),
        summaryText: summary?.textContent?.trim() ?? '',
      };
    })()`);

    expect(initial.toggleExists).toBe(true);
    expect(initial.ariaExpanded).toBe("false");
    expect(initial.bodyPresent).toBe(false);
    expect(initial.summaryText).toContain("$40.50");
    expect(initial.summaryText).toContain("€27.00");

    const expanded = await session.evaluate<{
      ariaExpanded: string | null;
      usdText: string;
      eurText: string;
      backlogCardText: string;
      year2026Text: string;
      unparsedNoteText: string;
      sourcesText: string;
    }>(`(async () => {
      const toggle = document.querySelector('[data-book-spending-toggle]');
      toggle?.click();
      await new Promise((r) => setTimeout(r, 50));
      return {
        ariaExpanded: toggle?.getAttribute('aria-expanded') ?? null,
        usdText: document.querySelector('[data-spending-currency="USD"]')?.textContent?.trim() ?? '',
        eurText: document.querySelector('[data-spending-currency="EUR"]')?.textContent?.trim() ?? '',
        backlogCardText: document.querySelector('[data-spending-card="backlog"]')?.textContent?.trim() ?? '',
        year2026Text: document.querySelector('[data-spending-year-row="2026"]')?.textContent?.trim() ?? '',
        unparsedNoteText: (document.querySelector('[data-spending-unparsed-note]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
        sourcesText: (document.querySelector('[data-spending-sources]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
      };
    })()`);

    expect(expanded.ariaExpanded).toBe("true");
    expect(expanded.usdText).toBe("$40.50");
    expect(expanded.eurText).toBe("€27.00");
    expect(expanded.backlogCardText).toContain("2");
    expect(expanded.backlogCardText).toContain("$22.00");
    expect(expanded.backlogCardText).toContain("€15.00");
    expect(expanded.year2026Text).toContain("2026");
    expect(expanded.year2026Text).toContain("$40.50");
    expect(expanded.year2026Text).toContain("€27.00");
    expect(expanded.unparsedNoteText).toContain('1 purchase price could not be parsed as a numeric amount and was excluded from totals ("approx 15").');
    expect(expanded.sourcesText).toContain("Powell's");
  });

  it("renders the unloaded shortlist notice when shortlistLoaded is false and shortlistCount > 0", async () => {
    const notice = await session.evaluate<{
      noteText: string;
      utilizationUnloadedNote: string;
    }>(`(async () => {
      window.__setShortlistState(false, 4);
      await new Promise((r) => setTimeout(r, 50));
      return {
        noteText: (document.querySelector('[data-spending-unloaded-shortlist-note]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
        utilizationUnloadedNote: (document.querySelector('[data-shelf-utilization-unloaded-note]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
      };
    })()`);

    expect(notice.noteText).toContain("4 saved books are not loaded yet");
    expect(notice.noteText).toContain("Shortlist");
    expect(notice.utilizationUnloadedNote).toContain("Open Shortlist");
  });

  it("renders library savings, owned-shelf utilization, unread age, and cost per finished owned book, and updates savings live when default format prices change", async () => {
    const metrics = await session.evaluate<{
      savingsUsd: string;
      savingsBreakdown: string;
      savingsNote: string;
      utilizationRate: string;
      utilizationCounts: string;
      unreadAgeText: string;
      costPerFinishedUsd: string;
      costPerFinishedEur: string;
    }>(`(async () => {
      window.__setShortlistState(true, 3);
      await new Promise((r) => setTimeout(r, 50));
      return {
        savingsUsd: document.querySelector('[data-library-savings-currency="USD"]')?.textContent?.trim() ?? '',
        savingsBreakdown: (document.querySelector('[data-library-savings-breakdown]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
        savingsNote: (document.querySelector('[data-library-savings-note]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
        utilizationRate: (document.querySelector('[data-shelf-utilization-rate]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
        utilizationCounts: (document.querySelector('[data-shelf-utilization-counts]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
        unreadAgeText: (document.querySelector('[data-unread-shelf-age]')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
        costPerFinishedUsd: document.querySelector('[data-cost-per-finished-currency="USD"]')?.textContent?.trim() ?? '',
        costPerFinishedEur: document.querySelector('[data-cost-per-finished-currency="EUR"]')?.textContent?.trim() ?? '',
      };
    })()`);

    // Exhalation is owned: false, book_format: "print", acquisition_source: "Library" -> $18.00 default
    expect(metrics.savingsUsd).toBe("$18.00");
    expect(metrics.savingsBreakdown).toContain("1 borrowed book");
    expect(metrics.savingsBreakdown).toContain("1 valued at default prices");
    expect(metrics.savingsNote).toContain("active borrowed loans");

    // 3 owned finished (ids 1, 2, 4) + 2 owned unread (ids 501, 502) = 5 total -> 60% finished
    expect(metrics.utilizationRate).toContain("60%");
    expect(metrics.utilizationCounts).toContain("3 of 5 active owned");
    expect(metrics.utilizationCounts).toContain("2 unread");
    expect(metrics.unreadAgeText).toContain("Median unread age:");
    expect(metrics.unreadAgeText).toContain("The Dispossessed");

    // Cost per finished owned: USD $18.50 (1 priced), EUR €12.00 (1 priced)
    expect(metrics.costPerFinishedUsd).toBe("$18.50");
    expect(metrics.costPerFinishedEur).toBe("€12.00");

    // Expand default values editor, change Print to $24, verify live update and reset
    const updated = await session.evaluate<{
      settingsVisible: boolean;
      updatedSavingsUsd: string;
      resetSavingsUsd: string;
      fallbackUpdatedUsd: string;
    }>(`(async () => {
      const settingsToggle = document.querySelector('[data-library-savings-settings-toggle]');
      settingsToggle?.click();
      await new Promise((r) => setTimeout(r, 50));
      const settings = document.querySelector('[data-library-savings-settings]');
      const printInput = document.querySelector('[data-library-savings-input="print"]');
      if (printInput instanceof HTMLInputElement) {
        printInput.value = '24';
        printInput.dispatchEvent(new Event('input', { bubbles: true }));
      }
      await new Promise((r) => setTimeout(r, 50));
      const updatedSavingsUsd = document.querySelector('[data-library-savings-currency="USD"]')?.textContent?.trim() ?? '';

      const resetBtn = document.querySelector('[data-library-savings-reset]');
      resetBtn?.click();
      await new Promise((r) => setTimeout(r, 50));
      const resetSavingsUsd = document.querySelector('[data-library-savings-currency="USD"]')?.textContent?.trim() ?? '';

      // Simulate throwing localStorage.setItem and verify UI still updates live
      const originalSetItem = Storage.prototype.setItem;
      Storage.prototype.setItem = () => { throw new Error('QuotaExceededError'); };
      try {
        if (printInput instanceof HTMLInputElement) {
          printInput.value = '21.5';
          printInput.dispatchEvent(new Event('input', { bubbles: true }));
        }
        await new Promise((r) => setTimeout(r, 50));
      } finally {
        Storage.prototype.setItem = originalSetItem;
      }
      const fallbackUpdatedUsd = document.querySelector('[data-library-savings-currency="USD"]')?.textContent?.trim() ?? '';

      return {
        settingsVisible: Boolean(settings),
        updatedSavingsUsd,
        resetSavingsUsd,
        fallbackUpdatedUsd,
      };
    })()`);

    expect(updated.settingsVisible).toBe(true);
    expect(updated.updatedSavingsUsd).toBe("$24.00");
    expect(updated.resetSavingsUsd).toBe("$18.00");
    expect(updated.fallbackUpdatedUsd).toBe("$21.50");
  });

  it("renders the compact spending and sources card inside ReadingWrapUpSection for 2026", async () => {
    const wrapUpSpending = await session.evaluate<{
      present: boolean;
      usdText: string;
      eurText: string;
      sourcesText: string;
    }>(`(async () => {
      const wrapUpToggle = document.querySelector('[data-reading-wrap-up-toggle]');
      wrapUpToggle?.click();
      await new Promise((r) => setTimeout(r, 50));
      const card = document.querySelector('[data-wrap-up-spending]');
      return {
        present: Boolean(card),
        usdText: document.querySelector('[data-wrap-up-currency="USD"]')?.textContent?.trim() ?? '',
        eurText: document.querySelector('[data-wrap-up-currency="EUR"]')?.textContent?.trim() ?? '',
        sourcesText: document.querySelector('[data-wrap-up-spending-sources]')?.textContent?.trim() ?? '',
      };
    })()`);

    expect(wrapUpSpending.present).toBe(true);
    expect(wrapUpSpending.usdText).toContain("$18.50");
    expect(wrapUpSpending.eurText).toContain("€12.00");
    expect(wrapUpSpending.sourcesText).toContain("Powell's: 2");
    expect(wrapUpSpending.sourcesText).toContain("Library: 1");
  });
});
