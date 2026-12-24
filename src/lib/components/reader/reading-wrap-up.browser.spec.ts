import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel year-in-review wrap-up in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_wrap_up_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_WrapUpHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";

            const cacheKey = {};
            const sessionKey = {};
            const readingGoals = {
              "2026": { books_target: 10, pages_target: 3000 },
            };
            const dnfDecisions = [
              { id: 901, status: "dnf", dnf_reason: "loan_expired", affects_taste: false },
              { id: 902, status: "dnf", dnf_reason: "pacing", affects_taste: true },
              { id: 903, status: "dnf", dnf_reason: "writing_style", affects_taste: null },
            ];
            const announcements: string[] = [];

            function handleSuccess(message: string) {
              announcements.push(message);
              (window as unknown as Record<string, unknown>).__wrapUpAnnouncements = [...announcements];
            }
          </script>

          <div data-sticky-shell class="min-h-screen bg-surface-50-950 text-surface-950-50">
            <header class="border-b border-surface-300-700/40 px-6 py-3">
              <span class="font-semibold">Bookward</span>
            </header>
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
                {readingGoals}
                {dnfDecisions}
                decisionsHasMore={true}
                announceActionSuccess={handleSuccess}
                announceActionError={() => {}}
              />
            </main>
            <nav aria-label="Mobile navigation" class="px-6 py-2">Nav</nav>
          </div>
        `,
        "src/lib/components/reader/__virtual_wrap_up_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_WrapUpHost.svelte";

          let fetchCount = 0;
          let printCount = 0;
          let downloadedFilename = "";
          let downloadedMarkdown = "";

          const items = [
            {
              id: 1,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              additional_authors: "",
              rating: 5,
              read_at: "2026-03-14",
              page_count: 304,
              genres: ["Science Fiction", "Classics"],
              book_format: "print",
              owned: true,
              source: "manual",
              created_at: "2026-03-14T12:00:00Z",
              rank_score: null,
              algorithm_score: 96,
              algorithm_explanation: [],
              metadata_confidence: 1,
              completions: [
                {
                  id: 101,
                  read_id: 1,
                  read_at: "2024-05-01",
                  rating: 4.5,
                  review: "",
                  source: "manual",
                  created_at: "2024-05-01T12:00:00Z",
                },
                {
                  id: 102,
                  read_id: 1,
                  read_at: "2026-03-14",
                  rating: 5,
                  review: "",
                  source: "manual",
                  created_at: "2026-03-14T12:00:00Z",
                },
              ],
            },
            {
              id: 2,
              title: "Piranesi",
              author: "Susanna Clarke",
              additional_authors: "",
              rating: 4.5,
              read_at: "2026",
              page_count: 245,
              genres: ["Fantasy"],
              book_format: "ebook",
              owned: false,
              source: "manual",
              created_at: "2026-07-01T12:00:00Z",
              rank_score: null,
              algorithm_score: 92,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 3,
              title: "The Way of Kings",
              author: "Brandon Sanderson",
              additional_authors: "",
              rating: 4,
              read_at: "2026-03-29",
              page_count: 1007,
              genres: ["Fantasy"],
              book_format: "audiobook",
              owned: true,
              source: "manual",
              created_at: "2026-03-29T12:00:00Z",
              rank_score: null,
              algorithm_score: 89,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 4,
              title: "Exhalation",
              author: "Ted Chiang",
              additional_authors: "",
              rating: 5,
              read_at: "2025-11-10",
              page_count: 352,
              genres: ["Science Fiction", "Short Stories"],
              book_format: "print",
              owned: true,
              source: "manual",
              created_at: "2025-11-10T12:00:00Z",
              rank_score: null,
              algorithm_score: 95,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          const originalCreateObjectURL = URL.createObjectURL.bind(URL);
          const blobsByUrl = new Map<string, Blob>();
          URL.createObjectURL = (blob: Blob | MediaSource) => {
            const url = originalCreateObjectURL(blob);
            if (blob instanceof Blob) {
              blobsByUrl.set(url, blob);
            }
            return url;
          };

          const originalAnchorClick = HTMLAnchorElement.prototype.click;
          HTMLAnchorElement.prototype.click = function () {
            if (this.download) {
              downloadedFilename = this.download;
              const blob = blobsByUrl.get(this.href);
              if (blob) {
                void blob.text().then((text) => {
                  downloadedMarkdown = text;
                });
              }
              return;
            }
            return originalAnchorClick.call(this);
          };

          window.print = () => {
            printCount += 1;
          };

          (window as unknown as Record<string, unknown>).__wrapUpHarness = {
            getFetchCount: () => fetchCount,
            getPrintCount: () => printCount,
            getDownloadedFilename: () => downloadedFilename,
            getDownloadedMarkdown: () => downloadedMarkdown,
          };

          window.fetch = async (input, init) => {
            fetchCount += 1;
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

  it("renders collapsed by default and opens via keyboard with accessible labels and accurate 2026 stats", async () => {
    const initial = await session.evaluate<{
      toggleExists: boolean;
      ariaExpanded: string | null;
      bodyPresent: boolean;
      summaryText: string;
    }>(`(async () => {
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-reading-wrap-up-toggle]')) break;
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      const toggle = document.querySelector('[data-reading-wrap-up-toggle]');
      return {
        toggleExists: Boolean(toggle),
        ariaExpanded: toggle?.getAttribute('aria-expanded') ?? null,
        bodyPresent: Boolean(document.querySelector('[data-reading-wrap-up-body]')),
        summaryText: document.querySelector('[data-reading-wrap-up-summary]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
      };
    })()`);

    expect(initial.toggleExists).toBe(true);
    expect(initial.ariaExpanded).toBe("false");
    expect(initial.bodyPresent).toBe(false);
    expect(initial.summaryText).toContain("2026");
    expect(initial.summaryText).toContain("3 completions");
    expect(initial.summaryText).toContain("1 reread");

    const expanded = await session.evaluate<{
      ariaExpanded: string | null;
      bodyPresent: boolean;
      yearLabelText: string;
      selectedYear: string;
      yearOptions: string[];
      completionsText: string;
      marchCount: string;
      yearOnlyText: string;
      dnfText: string;
      dnfUnloadedNote: boolean;
      longestText: string;
      shortestText: string;
    }>(`(async () => {
      const toggle = document.querySelector('[data-reading-wrap-up-toggle]');
      toggle.focus();
      toggle.click();
      await new Promise((resolve) => setTimeout(resolve, 25));
      const select = document.querySelector('[data-reading-wrap-up-year]');
      const label = document.querySelector('label[for="reading-wrap-up-year-select"]');
      return {
        ariaExpanded: toggle.getAttribute('aria-expanded'),
        bodyPresent: Boolean(document.querySelector('[data-reading-wrap-up-body]')),
        yearLabelText: label?.textContent?.trim() ?? '',
        selectedYear: select?.value ?? '',
        yearOptions: Array.from(select?.options ?? []).map((opt) => opt.value),
        completionsText: document.querySelector('[data-wrap-up-stat="completions"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        marchCount: document.querySelector('[data-wrap-up-month="3"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        yearOnlyText: document.querySelector('[data-wrap-up-year-only]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        dnfText: document.querySelector('[data-wrap-up-dnf]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        dnfUnloadedNote: Boolean(document.querySelector('[data-wrap-up-dnf-unloaded-note]')),
        longestText: document.querySelector('[data-wrap-up-longest]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        shortestText: document.querySelector('[data-wrap-up-shortest]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
      };
    })()`);

    expect(expanded.ariaExpanded).toBe("true");
    expect(expanded.bodyPresent).toBe(true);
    expect(expanded.yearLabelText).toBe("Wrap-up year");
    expect(expanded.selectedYear).toBe("2026");
    expect(expanded.yearOptions).toEqual(["2026", "2025", "2024"]);
    expect(expanded.completionsText).toContain("3");
    expect(expanded.completionsText).toContain("1 reread");
    expect(expanded.marchCount).toContain("2");
    expect(expanded.yearOnlyText).toContain("1 completion");
    expect(expanded.dnfText).toContain("3 total");
    expect(expanded.dnfText).toContain("1 situational");
    expect(expanded.dnfText).toContain("2 taste-affecting");
    expect(expanded.dnfUnloadedNote).toBe(true);
    expect(expanded.longestText).toContain("The Way of Kings");
    expect(expanded.shortestText).toContain("Piranesi");
  });

  it("switches years cleanly and exports Markdown via Blob without network requests", async () => {
    const afterSwitch = await session.evaluate<{
      selectedYear: string;
      completionsText: string;
      novemberCount: string;
      yearOnlyPresent: boolean;
      highestRatedText: string;
    }>(`(async () => {
      const select = document.querySelector('[data-reading-wrap-up-year]');
      select.value = '2025';
      select.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));
      return {
        selectedYear: select.value,
        completionsText: document.querySelector('[data-wrap-up-stat="completions"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        novemberCount: document.querySelector('[data-wrap-up-month="11"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        yearOnlyPresent: Boolean(document.querySelector('[data-wrap-up-year-only]')),
        highestRatedText: document.querySelector('[data-wrap-up-highest-rated]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
      };
    })()`);

    expect(afterSwitch.selectedYear).toBe("2025");
    expect(afterSwitch.completionsText).toContain("1");
    expect(afterSwitch.novemberCount).toContain("1");
    expect(afterSwitch.yearOnlyPresent).toBe(false);
    expect(afterSwitch.highestRatedText).toContain("Exhalation");

    const exportResult = await session.evaluate<{
      fetchDelta: number;
      filename: string;
      markdown: string;
      printCount: number;
      announcements: string[];
    }>(`(async () => {
      const harness = window.__wrapUpHarness;
      const beforeFetch = harness.getFetchCount();
      document.querySelector('[data-wrap-up-export-md]').click();
      document.querySelector('[data-wrap-up-print]').click();
      await new Promise((resolve) => setTimeout(resolve, 50));
      return {
        fetchDelta: harness.getFetchCount() - beforeFetch,
        filename: harness.getDownloadedFilename(),
        markdown: harness.getDownloadedMarkdown(),
        printCount: harness.getPrintCount(),
        announcements: window.__wrapUpAnnouncements ?? [],
      };
    })()`);

    expect(exportResult.fetchDelta).toBe(0);
    expect(exportResult.filename).toBe("bookward-2025-reading-wrap-up.md");
    expect(exportResult.markdown).toContain("# 2025 Reading Wrap-Up");
    expect(exportResult.markdown).toContain("| November | 1 |");
    expect(exportResult.markdown).toContain("Exhalation by Ted Chiang (5.0★)");
    expect(exportResult.printCount).toBe(1);
    expect(exportResult.announcements).toContain(
      "Exported 2025 reading wrap-up as Markdown.",
    );
  });

  it("hides navigation chrome and wrap-up controls under @media print while keeping wrap-up content visible", async () => {
    await session.evaluate(`(async () => {
      const select = document.querySelector('[data-reading-wrap-up-year]');
      select.value = '2026';
      select.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));
    })()`);

    await session.send("Emulation.setEmulatedMedia", { media: "print" });

    const printStyles = await session.evaluate<{
      headerDisplay: string;
      navDisplay: string;
      controlsDisplay: string;
      bodyDisplay: string;
      printHeadingDisplay: string;
    }>(`(() => {
      const header = document.querySelector('[data-sticky-shell] > header');
      const nav = document.querySelector('[data-sticky-shell] > nav');
      const controls = document.querySelector('[data-wrap-up-controls]');
      const body = document.querySelector('[data-reading-wrap-up-body]');
      const printHeading = document.querySelector('[data-wrap-up-print-heading]');
      return {
        headerDisplay: header ? getComputedStyle(header).display : 'missing',
        navDisplay: nav ? getComputedStyle(nav).display : 'missing',
        controlsDisplay: controls ? getComputedStyle(controls).display : 'missing',
        bodyDisplay: body ? getComputedStyle(body).display : 'missing',
        printHeadingDisplay: printHeading ? getComputedStyle(printHeading).display : 'missing',
      };
    })()`);

    expect(printStyles.headerDisplay).toBe("none");
    expect(printStyles.navDisplay).toBe("none");
    expect(printStyles.controlsDisplay).toBe("none");
    expect(printStyles.bodyDisplay).not.toBe("none");
    expect(printStyles.printHeadingDisplay).toBe("block");

    await session.send("Emulation.setEmulatedMedia", { media: "screen" });
  });

  it("supports optional Compare with year selection, renders signed deltas and per-dimension ratings, and exports comparison Markdown", async () => {
    const compareResult = await session.evaluate<{
      compareExists: boolean;
      defaultCompareValue: string;
      compareOptions: string[];
      comparisonInitiallyVisible: boolean;
      formatPrintText: string;
      genreFantasyText: string;
      moodsEmptyVisible: boolean;
      paceEmptyVisible: boolean;
      comparisonVisibleAfterSelect: boolean;
      completionsDeltaText: string;
      pagesDeltaText: string;
      ratingDeltaText: string;
      markdown: string;
    }>(`(async () => {
      const yearSelect = document.querySelector('[data-reading-wrap-up-year]');
      yearSelect.value = '2026';
      yearSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));

      const compareSelect = document.querySelector('[data-reading-wrap-up-compare]');
      const defaultCompareValue = compareSelect?.value ?? '';
      const compareOptions = Array.from(compareSelect?.options ?? []).map((opt) => opt.value);
      const comparisonInitiallyVisible = Boolean(document.querySelector('[data-wrap-up-comparison]'));
      const formatPrintText = document.querySelector('[data-wrap-up-format="print"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';
      const genreFantasyText = document.querySelector('[data-wrap-up-top-lists]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';
      const moodsEmptyVisible = Boolean(document.querySelector('[data-wrap-up-moods-empty]'));
      const paceEmptyVisible = Boolean(document.querySelector('[data-wrap-up-pace-empty]'));

      compareSelect.value = '2025';
      compareSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));

      const comparisonVisibleAfterSelect = Boolean(document.querySelector('[data-wrap-up-comparison]'));
      const completionsDeltaText = document.querySelector('[data-wrap-up-delta="completions"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';
      const pagesDeltaText = document.querySelector('[data-wrap-up-delta="pages"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';
      const ratingDeltaText = document.querySelector('[data-wrap-up-delta="rating"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';

      document.querySelector('[data-wrap-up-export-md]').click();
      await new Promise((resolve) => setTimeout(resolve, 50));

      return {
        compareExists: Boolean(compareSelect),
        defaultCompareValue,
        compareOptions,
        comparisonInitiallyVisible,
        formatPrintText,
        genreFantasyText,
        moodsEmptyVisible,
        paceEmptyVisible,
        comparisonVisibleAfterSelect,
        completionsDeltaText,
        pagesDeltaText,
        ratingDeltaText,
        markdown: window.__wrapUpHarness.getDownloadedMarkdown(),
      };
    })()`);

    expect(compareResult.compareExists).toBe(true);
    expect(compareResult.defaultCompareValue).toBe("");
    expect(compareResult.compareOptions).toEqual(["", "2025", "2024"]);
    expect(compareResult.comparisonInitiallyVisible).toBe(false);
    expect(compareResult.formatPrintText).toContain("5.0★");
    expect(compareResult.genreFantasyText).toContain("2 · 4.3★");
    expect(compareResult.moodsEmptyVisible).toBe(true);
    expect(compareResult.paceEmptyVisible).toBe(true);
    expect(compareResult.comparisonVisibleAfterSelect).toBe(true);
    expect(compareResult.completionsDeltaText).toContain("+2");
    expect(compareResult.pagesDeltaText).toContain("+1,204 pages");
    expect(compareResult.ratingDeltaText).toContain("-0.50★");
    expect(compareResult.markdown).toContain("# 2026 Reading Wrap-Up (vs 2025)");
    expect(compareResult.markdown).toContain("## Year Comparison (2026 vs 2025)");
    expect(compareResult.markdown).toContain("**Completions:** +2 (+2 unique books)");
  });
});

describe("ReadingWrapUpSection monthly cover calendar in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const svgCoverA =
      "data:image/svg+xml," +
      encodeURIComponent(
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="180"><rect width="120" height="180" fill="#2b4c7e"/><text x="60" y="95" text-anchor="middle" fill="#fff" font-size="22" font-family="sans-serif">LHD</text></svg>',
      );
    const svgCoverB =
      "data:image/svg+xml," +
      encodeURIComponent(
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="180"><rect width="120" height="180" fill="#7a3e2e"/><text x="60" y="95" text-anchor="middle" fill="#fff" font-size="22" font-family="sans-serif">WOK</text></svg>',
      );

    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_calendar_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CalendarHost.svelte": `
          <script lang="ts">
            import ReadingWrapUpSection from "./ReadingWrapUpSection.svelte";
            import type { WrapUpSourceItem } from "#lib/reading-year-wrap-up.js";

            const items: WrapUpSourceItem[] = [
              {
                id: 1,
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                rating: 5,
                read_at: "2026-03-14",
                page_count: 304,
                genres: ["Science Fiction"],
                cover_url: ${JSON.stringify(svgCoverA)},
                completions: [
                  { id: 101, read_at: "2024-05-01", rating: 4.5 },
                  { id: 102, read_at: "2026-03-14", rating: 5 },
                ],
              },
              {
                id: 2,
                title: "A Wizard of Earthsea",
                author: "Ursula K. Le Guin",
                rating: 4.5,
                read_at: "2026-03-14",
                page_count: 183,
                genres: ["Fantasy"],
                cover_url: ${JSON.stringify(svgCoverB)},
              },
              {
                id: 3,
                title: "Piranesi",
                author: "Susanna Clarke",
                rating: 4,
                read_at: "2026-03-20",
                page_count: 245,
                genres: ["Fantasy"],
                cover_url: null,
              },
              {
                id: 4,
                title: "Broken Cover Book",
                author: "Error Author",
                rating: null,
                read_at: "2026-03-22",
                page_count: 200,
                genres: ["Mystery"],
                cover_url: "http://127.0.0.1:1/does-not-exist-cover.jpg",
              },
              {
                id: 5,
                title: "March Undated Essay",
                author: "Month Author",
                rating: 4,
                read_at: "2026-03",
                page_count: 120,
                genres: ["Essays"],
                cover_url: null,
              },
              {
                id: 6,
                title: "February Leap Check",
                author: "Winter Writer",
                rating: 5,
                read_at: "2026-02-11",
                page_count: 310,
                genres: ["Fiction"],
                cover_url: ${JSON.stringify(svgCoverB)},
              },
            ];
          </script>

          <div class="min-h-screen bg-surface-50-950 p-6 text-surface-950-50">
            <main class="mx-auto max-w-4xl">
              <ReadingWrapUpSection {items} defaultYear="2026" />
            </main>
          </div>
        `,
        "src/lib/components/reader/__virtual_calendar_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_CalendarHost.svelte";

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

  it("renders covers, title-initial fallbacks, same-day +N overflow, day details, month-only note, and month switching", async () => {
    const initial = await session.evaluate<{
      selectedMonthValue: string;
      day14HasImg: boolean;
      day14OverflowText: string;
      day20FallbackText: string;
      day22HasFallback: boolean;
      monthOnlyText: string;
      marchDay1HasButton: boolean;
    }>(`(async () => {
      const toggle = document.querySelector('[data-reading-wrap-up-toggle]');
      toggle.click();
      // Wait for broken cover image on day 22 to fire onerror and fall back
      for (let i = 0; i < 40; i += 1) {
        const day22Fallback = document.querySelector('[data-wrap-up-calendar-day="2026-03-22"] [data-wrap-up-calendar-fallback]');
        if (day22Fallback) break;
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      const monthSelect = document.querySelector('[data-wrap-up-calendar-month]');
      const day14 = document.querySelector('[data-wrap-up-calendar-day="2026-03-14"]');
      const day20 = document.querySelector('[data-wrap-up-calendar-day="2026-03-20"]');
      const day22 = document.querySelector('[data-wrap-up-calendar-day="2026-03-22"]');
      return {
        selectedMonthValue: monthSelect?.value ?? '',
        day14HasImg: Boolean(day14?.querySelector('img')),
        day14OverflowText: day14?.querySelector('[data-wrap-up-calendar-overflow]')?.textContent?.trim() ?? '',
        day20FallbackText: day20?.querySelector('[data-wrap-up-calendar-fallback]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        day22HasFallback: Boolean(day22?.querySelector('[data-wrap-up-calendar-fallback]')),
        monthOnlyText: document.querySelector('[data-wrap-up-calendar-month-only]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        marchDay1HasButton: Boolean(document.querySelector('[data-wrap-up-calendar-day="2026-03-01"]')),
      };
    })()`);

    expect(initial.selectedMonthValue).toBe("3");
    expect(initial.day14HasImg).toBe(true);
    expect(initial.day14OverflowText).toBe("+1");
    expect(initial.day20FallbackText).toContain("PI");
    expect(initial.day22HasFallback).toBe(true);
    expect(initial.monthOnlyText).toContain("March Undated Essay");
    expect(initial.marchDay1HasButton).toBe(false);

    const dayDetail = await session.evaluate<{
      detailHeading: string;
      itemCount: number;
      detailText: string;
      hasRereadBadge: boolean;
      closedAfterToggle: boolean;
    }>(`(async () => {
      const day14 = document.querySelector('[data-wrap-up-calendar-day="2026-03-14"]');
      day14.click();
      await new Promise((resolve) => setTimeout(resolve, 25));
      const detail = document.querySelector('[data-wrap-up-calendar-day-detail="2026-03-14"]');
      const detailText = detail?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';
      const itemCount = detail?.querySelectorAll('[data-wrap-up-calendar-detail-item]').length ?? 0;
      const hasRereadBadge = Boolean(detail?.querySelector('[data-wrap-up-calendar-reread]'));
      const closeBtn = detail?.querySelector('[data-wrap-up-calendar-day-close]');
      closeBtn?.click();
      await new Promise((resolve) => setTimeout(resolve, 25));
      return {
        detailHeading: detail?.querySelector('p')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        itemCount,
        detailText,
        hasRereadBadge,
        closedAfterToggle: !document.querySelector('[data-wrap-up-calendar-day-detail]'),
      };
    })()`);

    expect(dayDetail.detailHeading).toContain("March 14, 2026");
    expect(dayDetail.itemCount).toBe(2);
    expect(dayDetail.detailText).toContain("A Wizard of Earthsea");
    expect(dayDetail.detailText).toContain("The Left Hand of Darkness");
    expect(dayDetail.detailText).toContain("Ursula K. Le Guin");
    expect(dayDetail.detailText).toContain("5.0★");
    expect(dayDetail.hasRereadBadge).toBe(true);
    expect(dayDetail.closedAfterToggle).toBe(true);

    const switchedMonth = await session.evaluate<{
      selectedMonthValue: string;
      feb11Present: boolean;
      monthOnlyPresent: boolean;
      febAriaPressed: string | null;
    }>(`(async () => {
      const febBarBtn = document.querySelector('[data-wrap-up-month-button="2"]');
      febBarBtn.click();
      await new Promise((resolve) => setTimeout(resolve, 25));
      return {
        selectedMonthValue: document.querySelector('[data-wrap-up-calendar-month]')?.value ?? '',
        feb11Present: Boolean(document.querySelector('[data-wrap-up-calendar-day="2026-02-11"]')),
        monthOnlyPresent: Boolean(document.querySelector('[data-wrap-up-calendar-month-only]')),
        febAriaPressed: febBarBtn.getAttribute('aria-pressed'),
      };
    })()`);

    expect(switchedMonth.selectedMonthValue).toBe("2");
    expect(switchedMonth.feb11Present).toBe(true);
    expect(switchedMonth.monthOnlyPresent).toBe(false);
    expect(switchedMonth.febAriaPressed).toBe("true");
  });
});

describe("ReadingWrapUpSection Compare Segments mode in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_segment_compare_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_SegmentCompareHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";
            import type { CustomListSummary } from "#lib/custom-lists.js";

            const cacheKey = {};
            const sessionKey = {};
            const announcements: string[] = [];

            let shortlistLoaded = $state(true);
            let decisionsHasMore = $state(false);
            let shortlistBooks = $state([
              {
                id: 10,
                title: "The Way of Kings",
                author: "Brandon Sanderson",
                owned: true,
                book_format: "print",
                page_count: 1007,
                genres: ["Fantasy"],
                moods: ["dark", "adventurous"],
                pace: "slow",
                tags: ["Winter", "Epic"],
              },
              {
                id: 11,
                title: "Gideon the Ninth",
                author: "Tamsyn Muir",
                owned: false,
                book_format: "ebook",
                page_count: 448,
                genres: ["Science Fiction", "Fantasy"],
                moods: ["dark", "funny"],
                pace: "fast",
                tags: ["Buddy Read"],
              },
              {
                id: 12,
                title: "The Priory of the Orange Tree",
                author: "Samantha Shannon",
                owned: true,
                book_format: "print",
                page_count: 848,
                genres: ["Fantasy"],
                moods: ["adventurous"],
                pace: "medium",
                tags: ["Epic"],
              },
            ]);
            let shortlistCount = $state(3);
            let dnfDecisions = $state([
              {
                id: 20,
                title: "DNF Brick",
                author: "Long Author",
                status: "dnf",
                dnf_reason: "pacing",
                affects_taste: true,
                owned: false,
                book_format: "print",
                page_count: 720,
                genres: ["Historical Fiction"],
                moods: ["dark"],
                pace: "slow",
                tags: ["Winter"],
              },
            ]);
            const customLists: CustomListSummary[] = [
              {
                id: 50,
                name: "Winter Picks",
                description: "Winter reading list",
                item_count: 3,
                members: [
                  { id: 1, read_id: 1, candidate_id: null, position: 1, note: "" },
                  { id: 2, read_id: null, candidate_id: 10, position: 2, note: "" },
                  { id: 3, read_id: null, candidate_id: 999, position: 3, note: "" },
                ],
                created_at: "2026-01-01T00:00:00Z",
                updated_at: "2026-01-01T00:00:00Z",
              },
              {
                id: 51,
                name: "Sci-Fi Vault",
                description: "",
                item_count: 2,
                members: [
                  { id: 4, read_id: 3, candidate_id: null, position: 1, note: "" },
                  { id: 5, read_id: null, candidate_id: 11, position: 2, note: "" },
                ],
                created_at: "2026-01-02T00:00:00Z",
                updated_at: "2026-01-02T00:00:00Z",
              },
            ];

            function handleSuccess(message: string) {
              announcements.push(message);
              (window as unknown as Record<string, unknown>).__segmentAnnouncements = [...announcements];
            }

            (window as unknown as Record<string, unknown>).__segmentHostControl = {
              setPartialState: (next: {
                shortlistLoaded: boolean;
                shortlistCount: number;
                clearShortlist?: boolean;
                decisionsHasMore: boolean;
              }) => {
                shortlistLoaded = next.shortlistLoaded;
                shortlistCount = next.shortlistCount;
                if (next.clearShortlist) {
                  shortlistBooks = [];
                }
                decisionsHasMore = next.decisionsHasMore;
              },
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
                {dnfDecisions}
                {decisionsHasMore}
                {shortlistBooks}
                {shortlistCount}
                {shortlistLoaded}
                {customLists}
                announceActionSuccess={handleSuccess}
                announceActionError={() => {}}
              />
            </main>
          </div>
        `,
        "src/lib/components/reader/__virtual_segment_compare_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_SegmentCompareHost.svelte";

          let fetchCount = 0;
          let downloadedFilename = "";
          let downloadedMarkdown = "";

          const items = [
            {
              id: 1,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              additional_authors: "",
              rating: 5,
              read_at: "2026-03-14",
              page_count: 304,
              genres: ["Science Fiction", "Classics"],
              book_format: "print",
              owned: true,
              moods: ["reflective", "atmospheric"],
              pace: "slow",
              tags: ["Favorites", "Winter"],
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
              read_at: "2026-07-01",
              page_count: 245,
              genres: ["Fantasy", "Mystery"],
              book_format: "ebook",
              owned: false,
              moods: ["mysterious", "atmospheric"],
              pace: "medium",
              tags: ["Favorites"],
              source: "manual",
              created_at: "2026-07-01T12:00:00Z",
              rank_score: null,
              algorithm_score: 92,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 3,
              title: "Project Hail Mary",
              author: "Andy Weir",
              additional_authors: "",
              rating: 4,
              read_at: "2025-11-10",
              page_count: 496,
              genres: ["Science Fiction"],
              book_format: "audiobook",
              owned: true,
              moods: ["adventurous", "funny"],
              pace: "fast",
              tags: ["Buddy Read"],
              source: "manual",
              created_at: "2025-11-10T12:00:00Z",
              rank_score: null,
              algorithm_score: 95,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          const originalCreateObjectURL = URL.createObjectURL.bind(URL);
          const blobsByUrl = new Map<string, Blob>();
          URL.createObjectURL = (blob: Blob | MediaSource) => {
            const url = originalCreateObjectURL(blob);
            if (blob instanceof Blob) {
              blobsByUrl.set(url, blob);
            }
            return url;
          };

          const originalAnchorClick = HTMLAnchorElement.prototype.click;
          HTMLAnchorElement.prototype.click = function () {
            if (this.download) {
              downloadedFilename = this.download;
              const blob = blobsByUrl.get(this.href);
              if (blob) {
                void blob.text().then((text) => {
                  downloadedMarkdown = text;
                });
              }
              return;
            }
            return originalAnchorClick.call(this);
          };

          (window as unknown as Record<string, unknown>).__segmentHarness = {
            getFetchCount: () => fetchCount,
            getDownloadedFilename: () => downloadedFilename,
            getDownloadedMarkdown: () => downloadedMarkdown,
          };

          window.fetch = async (input, init) => {
            fetchCount += 1;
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

  it("switches to Compare segments via keyboard, compares Shortlist vs All Read, swaps segments, and exports Markdown with zero requests", async () => {
    const compareView = await session.evaluate<{
      compareTabSelected: string | null;
      yearTabSelected: string | null;
      labelAText: string;
      labelBText: string;
      valueA: string;
      valueB: string;
      booksText: string;
      pagesText: string;
      genreCardText: string;
      lengthCardText: string;
      formatCardText: string;
      moodCardText: string;
      paceCardText: string;
    }>(`(async () => {
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-reading-wrap-up-toggle]')) break;
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      document.querySelector('[data-reading-wrap-up-toggle]').click();
      await new Promise((resolve) => setTimeout(resolve, 25));

      const yearTab = document.querySelector('[data-wrap-up-mode-tab="year"]');
      yearTab.focus();
      yearTab.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));

      const compareTab = document.querySelector('[data-wrap-up-mode-tab="compare"]');
      const selectA = document.querySelector('[data-segment-compare-a]');
      const selectB = document.querySelector('[data-segment-compare-b]');
      return {
        compareTabSelected: compareTab?.getAttribute('aria-selected') ?? null,
        yearTabSelected: yearTab?.getAttribute('aria-selected') ?? null,
        labelAText: document.querySelector('label[for="segment-compare-a-select"]')?.textContent?.trim() ?? '',
        labelBText: document.querySelector('label[for="segment-compare-b-select"]')?.textContent?.trim() ?? '',
        valueA: selectA?.value ?? '',
        valueB: selectB?.value ?? '',
        booksText: document.querySelector('[data-segment-summary-stat="books"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        pagesText: document.querySelector('[data-segment-summary-stat="pages"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        genreCardText: document.querySelector('[data-segment-shift-card="genre"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        lengthCardText: document.querySelector('[data-segment-shift-card="length"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        formatCardText: document.querySelector('[data-segment-shift-card="format"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        moodCardText: document.querySelector('[data-segment-shift-card="mood"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        paceCardText: document.querySelector('[data-segment-shift-card="pace"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
      };
    })()`);

    expect(compareView.compareTabSelected).toBe("true");
    expect(compareView.yearTabSelected).toBe("false");
    expect(compareView.labelAText).toBe("Segment A");
    expect(compareView.labelBText).toBe("Segment B");
    expect(compareView.valueA).toBe("shortlist");
    expect(compareView.valueB).toBe("all_read");
    expect(compareView.booksText).toContain("3 vs 3");
    expect(compareView.pagesText).toContain("+419 pages");
    expect(compareView.genreCardText).toContain("Fantasy");
    expect(compareView.genreCardText).toContain("+66.7 pp");
    expect(compareView.lengthCardText).toContain("Long (500p+)");
    expect(compareView.lengthCardText).toContain("+66.7 pp");
    expect(compareView.formatCardText).toContain("Print");
    expect(compareView.moodCardText).toContain("Dark");
    expect(compareView.paceCardText).toContain("Slow");

    const afterSwapAndExport = await session.evaluate<{
      valueA: string;
      valueB: string;
      genreCardText: string;
      fetchDelta: number;
      filename: string;
      markdown: string;
      announcements: string[];
    }>(`(async () => {
      const harness = window.__segmentHarness;
      const beforeFetch = harness.getFetchCount();
      document.querySelector('[data-segment-compare-swap]').click();
      await new Promise((resolve) => setTimeout(resolve, 25));

      document.querySelector('[data-segment-compare-export-md]').click();
      await new Promise((resolve) => setTimeout(resolve, 50));

      return {
        valueA: document.querySelector('[data-segment-compare-a]')?.value ?? '',
        valueB: document.querySelector('[data-segment-compare-b]')?.value ?? '',
        genreCardText: document.querySelector('[data-segment-shift-card="genre"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        fetchDelta: harness.getFetchCount() - beforeFetch,
        filename: harness.getDownloadedFilename(),
        markdown: harness.getDownloadedMarkdown(),
        announcements: window.__segmentAnnouncements ?? [],
      };
    })()`);

    expect(afterSwapAndExport.valueA).toBe("all_read");
    expect(afterSwapAndExport.valueB).toBe("shortlist");
    expect(afterSwapAndExport.genreCardText).toContain("-66.7 pp");
    expect(afterSwapAndExport.fetchDelta).toBe(0);
    expect(afterSwapAndExport.filename).toBe(
      "bookward-segment-comparison-all-read-vs-shortlist.md",
    );
    expect(afterSwapAndExport.markdown).toContain(
      "# Segment Comparison: All Read vs Shortlist",
    );
    expect(afterSwapAndExport.markdown).toContain("## Genre");
    expect(afterSwapAndExport.announcements).toContain(
      "Exported All Read vs Shortlist comparison as Markdown.",
    );
  });

  it("compares two Personal Lists and two Tags, and displays partial-data and empty-segment notices", async () => {
    const listAndTag = await session.evaluate<{
      listNoticeA: string;
      listRatingText: string;
      tagRatingText: string;
      partialNoticeA: string;
      partialNoticeB: string;
      emptyCallout: string;
    }>(`(async () => {
      const selectA = document.querySelector('[data-segment-compare-a]');
      const selectB = document.querySelector('[data-segment-compare-b]');

      selectA.value = 'list:50';
      selectA.dispatchEvent(new Event('change', { bubbles: true }));
      selectB.value = 'list:51';
      selectB.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));

      const listNoticeA = document.querySelector('[data-segment-compare-notice="a"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';
      const listRatingText = document.querySelector('[data-segment-summary-stat="rating"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';

      selectA.value = 'tag:favorites';
      selectA.dispatchEvent(new Event('change', { bubbles: true }));
      selectB.value = 'tag:winter';
      selectB.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));

      const tagRatingText = document.querySelector('[data-segment-summary-stat="rating"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';

      window.__segmentHostControl.setPartialState({
        shortlistLoaded: false,
        shortlistCount: 12,
        clearShortlist: true,
        decisionsHasMore: true,
      });
      await new Promise((resolve) => setTimeout(resolve, 25));

      selectA.value = 'shortlist';
      selectA.dispatchEvent(new Event('change', { bubbles: true }));
      selectB.value = 'dnf';
      selectB.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((resolve) => setTimeout(resolve, 25));

      return {
        listNoticeA,
        listRatingText,
        tagRatingText,
        partialNoticeA: document.querySelector('[data-segment-compare-notice="a"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        partialNoticeB: document.querySelector('[data-segment-compare-notice="b"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
        emptyCallout: document.querySelector('[data-segment-compare-empty]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? '',
      };
    })()`);

    expect(listAndTag.listNoticeA).toContain("1 of 3");
    expect(listAndTag.listRatingText).toContain("+1.00★");
    expect(listAndTag.tagRatingText).toContain("-0.25★");
    expect(listAndTag.partialNoticeA).toContain("12 saved books");
    expect(listAndTag.partialNoticeB).toContain(
      "Additional decisions are not loaded yet",
    );
    expect(listAndTag.emptyCallout).toContain("Shortlist currently has 0 loaded books");
  });
});


