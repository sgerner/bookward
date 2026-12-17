import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel yearly reading goals in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_reading_goals_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_ReadingGoalsHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';
            import type { ReadingGoalsMap } from '#lib/reading-goals.js';

            const cacheKey = {};
            const sessionKey = {};
            let showPanel = $state(true);
            let isOpen = $state(true);
            let todayIsoDate = $state('2026-06-15');
            let browserTimeZone = $state('UTC');
            let simulatedToday = '2026-06-15';
            let simulatedTimeZone = 'UTC';
            let readingGoals = $state<ReadingGoalsMap>({
              '2026': { books_target: 4, pages_target: 1000 },
              '2025': { books_target: 10, pages_target: null },
            });

            function refreshLocalToday(): string {
              if (todayIsoDate !== simulatedToday) todayIsoDate = simulatedToday;
              if (browserTimeZone !== simulatedTimeZone) browserTimeZone = simulatedTimeZone;
              return simulatedToday;
            }

            (window as unknown as Record<string, unknown>).__setGoals = (next: ReadingGoalsMap) => {
              readingGoals = next;
            };
            (window as unknown as Record<string, unknown>).__setClock = (
              nextToday: string,
              nextTimeZone = 'UTC',
            ) => {
              simulatedToday = nextToday;
              simulatedTimeZone = nextTimeZone;
            };
            (window as unknown as Record<string, unknown>).__setStaleToday = (
              staleToday: string,
              staleTimeZone = 'America/New_York',
            ) => {
              todayIsoDate = staleToday;
              browserTimeZone = staleTimeZone;
            };
            (window as unknown as Record<string, unknown>).__setOpen = (open: boolean) => {
              isOpen = open;
            };
            (window as unknown as Record<string, unknown>).__setMounted = (mounted: boolean) => {
              showPanel = mounted;
            };
          </script>

          <main>
            {#if showPanel}
              <ReadingHistoryPanel
                {cacheKey}
                {sessionKey}
                {isOpen}
                serverHistory={[]}
                decisionsSearch=""
                {todayIsoDate}
                {browserTimeZone}
                onRefreshToday={refreshLocalToday}
                profileHeaders={{}}
                {readingGoals}
                announceActionSuccess={() => {}}
                announceActionError={() => {}}
              />
            {/if}
          </main>
        `,
        "src/lib/components/reader/__virtual_reading_goals_entry.ts": `
          import { mount } from 'svelte';
          import Host from './__virtual_ReadingGoalsHost.svelte';

          const items = [
            {
              id: 1,
              title: 'The Rings of Saturn',
              author: 'W.G. Sebald',
              additional_authors: '',
              rating: 5,
              read_at: '2026-03-14',
              page_count: 300,
              source: 'manual',
              created_at: '2026-03-14T12:00:00Z',
              rank_score: null,
              algorithm_score: 95,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 2,
              title: 'The Dispossessed',
              author: 'Ursula K. Le Guin',
              additional_authors: '',
              rating: 4,
              read_at: '2026-02-28',
              page_count: null,
              source: 'manual',
              created_at: '2026-02-28T12:00:00Z',
              rank_score: null,
              algorithm_score: 92,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 3,
              title: 'Exhalation',
              author: 'Ted Chiang',
              additional_authors: '',
              rating: 5,
              read_at: '2025-11-08',
              page_count: 352,
              source: 'manual',
              created_at: '2025-11-08T12:00:00Z',
              rank_score: null,
              algorithm_score: 91,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          window.fetch = (async (input: RequestInfo | URL) => {
            const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            if (url.includes('/api/reading-history/started-series')) {
              return new Response(JSON.stringify({ items: [] }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (url.includes('/api/reading-history')) {
              return new Response(JSON.stringify({ items }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            return new Response(JSON.stringify({}), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          }) as typeof window.fetch;

          const runtimeErrors: string[] = [];
          (window as unknown as Record<string, unknown>).__runtimeErrors = runtimeErrors;
          window.addEventListener('error', (event) => {
            runtimeErrors.push(String(event.error?.message ?? event.message ?? 'error'));
          });
          window.addEventListener('unhandledrejection', (event) => {
            runtimeErrors.push(String(event.reason?.message ?? event.reason ?? 'rejection'));
          });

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

  it("renders yearly goal progress, page-count coverage note, year switching, and inline disclosure validation", async () => {
    const initial = await session.evaluate<{
      year: string | null;
      toggleText: string | undefined;
      booksLabel: string | undefined;
      pagesLabel: string | undefined;
    }>(`(async () => {
      for (let i = 0; i < 60 && !document.querySelector('[data-reading-goal-strip]'); i++) {
        await new Promise((r) => setTimeout(r, 50));
      }
      return {
        year: document.querySelector('[data-reading-goal-strip]')?.getAttribute('data-reading-goal-year') ?? null,
        toggleText: document.querySelector('[data-reading-goal-toggle]')?.textContent?.trim(),
        booksLabel: document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim(),
        pagesLabel: document.querySelector('[data-reading-goal-pages-label]')?.textContent?.trim(),
      };
    })()`);
    expect(initial.year).toBe("2026");
    expect(initial.toggleText).toBe("Edit goal");
    expect(initial.booksLabel).toBe("2 / 4 books");
    expect(initial.pagesLabel).toBe("300 / 1,000 pages (1 of 2 books with page count)");

    // Switch to 2025 via Books by year
    const year2025 = await session.evaluate<{
      year: string | null;
      booksLabel: string | undefined;
      hasPages: boolean;
    }>(`(async () => {
      document.querySelector('[data-taste-year="2025"]')?.click();
      await new Promise((r) => setTimeout(r, 50));
      return {
        year: document.querySelector('[data-reading-goal-strip]')?.getAttribute('data-reading-goal-year') ?? null,
        booksLabel: document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim(),
        hasPages: Boolean(document.querySelector('[data-reading-goal-pages]')),
      };
    })()`);
    expect(year2025.year).toBe("2025");
    expect(year2025.booksLabel).toBe("1 / 10 books");
    expect(year2025.hasPages).toBe(false);

    // Open Edit goal form and verify prefilled inputs and Clear goal button
    const formOpen = await session.evaluate<{
      booksValue: string | undefined;
      hasClear: boolean;
    }>(`(async () => {
      document.querySelector('[data-reading-goal-toggle]')?.click();
      await new Promise((r) => setTimeout(r, 50));
      const booksInput = document.querySelector('[data-reading-goal-books-input]');
      const clearBtn = document.querySelector('[data-reading-goal-clear]');
      return {
        booksValue: booksInput ? booksInput.value : undefined,
        hasClear: Boolean(clearBtn),
      };
    })()`);
    expect(formOpen.booksValue).toBe("10");
    expect(formOpen.hasClear).toBe(true);

    // Clear goals externally and verify Set 2025 goal button text
    const emptyState = await session.evaluate<{
      toggleText: string | undefined;
      hasBooksBar: boolean;
    }>(`(async () => {
      window.__setGoals({});
      await new Promise((r) => setTimeout(r, 50));
      return {
        toggleText: document.querySelector('[data-reading-goal-toggle]')?.textContent?.trim(),
        hasBooksBar: Boolean(document.querySelector('[data-reading-goal-books]')),
      };
    })()`);
    expect(emptyState.toggleText).toBe("Set 2025 goal");
    expect(emptyState.hasBooksBar).toBe(false);
  });

  it("refreshes a stale Dec 31 parent date across Jan 1 on mount and focus without state_unsafe_mutation while keeping an explicitly selected past year", async () => {
    // 1. Mount ReadingHistoryPanel while parent holds a stale Dec 31 date after midnight crossed to Jan 1
    const afterStaleMount = await session.evaluate<{
      errors: string[];
      year: string | null;
      booksLabel: string | undefined;
      hiddenYear: string | null;
    }>(`(async () => {
      window.__runtimeErrors.length = 0;
      window.__setGoals({
        '2026': { books_target: 4, pages_target: 1000 },
        '2025': { books_target: 10, pages_target: null },
      });
      window.__setMounted(false);
      await new Promise((r) => setTimeout(r, 30));
      window.__setStaleToday('2025-12-31', 'America/New_York');
      window.__setClock('2026-01-01', 'UTC');
      window.__setMounted(true);
      for (let i = 0; i < 60 && !document.querySelector('[data-reading-goal-strip]'); i++) {
        await new Promise((r) => setTimeout(r, 50));
      }
      document.querySelector('[data-reading-goal-toggle]')?.click();
      await new Promise((r) => setTimeout(r, 50));
      const hiddenInput = document.querySelector('[data-reading-goal-form] input[name="year"]');
      return {
        errors: [...window.__runtimeErrors],
        year: document.querySelector('[data-reading-goal-strip]')?.getAttribute('data-reading-goal-year') ?? null,
        booksLabel: document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim(),
        hiddenYear: hiddenInput ? hiddenInput.value : null,
      };
    })()`);
    expect(afterStaleMount.errors).toEqual([]);
    expect(afterStaleMount.year).toBe("2026");
    expect(afterStaleMount.booksLabel).toBe("2 / 4 books");
    expect(afterStaleMount.hiddenYear).toBe("2026");

    // 2. While mounted on Dec 31 (All time), cross midnight to Jan 1 and refresh on window focus
    const afterFocusRollover = await session.evaluate<{
      errors: string[];
      beforeYear: string | null;
      beforeHiddenYear: string | null;
      afterYear: string | null;
      afterBooksLabel: string | undefined;
      afterHiddenYear: string | null;
    }>(`(async () => {
      window.__runtimeErrors.length = 0;
      window.__setMounted(false);
      await new Promise((r) => setTimeout(r, 30));
      window.__setStaleToday('2025-12-31', 'America/New_York');
      window.__setClock('2025-12-31', 'America/New_York');
      window.__setMounted(true);
      for (let i = 0; i < 60 && !document.querySelector('[data-reading-goal-strip]'); i++) {
        await new Promise((r) => setTimeout(r, 50));
      }
      document.querySelector('[data-reading-goal-toggle]')?.click();
      await new Promise((r) => setTimeout(r, 50));
      const beforeYear = document.querySelector('[data-reading-goal-strip]')?.getAttribute('data-reading-goal-year') ?? null;
      const beforeHidden = document.querySelector('[data-reading-goal-form] input[name="year"]');
      const beforeHiddenYear = beforeHidden ? beforeHidden.value : null;

      window.__setClock('2026-01-01', 'UTC');
      window.dispatchEvent(new Event('focus'));
      await new Promise((r) => setTimeout(r, 50));

      const afterHidden = document.querySelector('[data-reading-goal-form] input[name="year"]');
      return {
        errors: [...window.__runtimeErrors],
        beforeYear,
        beforeHiddenYear,
        afterYear: document.querySelector('[data-reading-goal-strip]')?.getAttribute('data-reading-goal-year') ?? null,
        afterBooksLabel: document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim(),
        afterHiddenYear: afterHidden ? afterHidden.value : null,
      };
    })()`);
    expect(afterFocusRollover.errors).toEqual([]);
    expect(afterFocusRollover.beforeYear).toBe("2025");
    expect(afterFocusRollover.beforeHiddenYear).toBe("2025");
    expect(afterFocusRollover.afterYear).toBe("2026");
    expect(afterFocusRollover.afterBooksLabel).toBe("2 / 4 books");
    expect(afterFocusRollover.afterHiddenYear).toBe("2026");

    // 3. Explicitly select past year 2025 on Dec 31, cross midnight to Jan 1 on focus, and verify 2025 stays selected
    const pastYearPreserved = await session.evaluate<{
      errors: string[];
      selectedYearAfterFocus: string | null;
      selectedBooksLabel: string | undefined;
      selectedHiddenYear: string | null;
      deselectedYear: string | null;
      deselectedHiddenYear: string | null;
    }>(`(async () => {
      window.__runtimeErrors.length = 0;
      window.__setMounted(false);
      await new Promise((r) => setTimeout(r, 30));
      window.__setStaleToday('2025-12-31', 'America/New_York');
      window.__setClock('2025-12-31', 'America/New_York');
      window.__setMounted(true);
      for (let i = 0; i < 60 && !document.querySelector('[data-taste-year="2025"]'); i++) {
        await new Promise((r) => setTimeout(r, 50));
      }
      document.querySelector('[data-taste-year="2025"]')?.click();
      await new Promise((r) => setTimeout(r, 50));
      document.querySelector('[data-reading-goal-toggle]')?.click();
      await new Promise((r) => setTimeout(r, 50));

      window.__setClock('2026-01-01', 'UTC');
      window.dispatchEvent(new Event('focus'));
      await new Promise((r) => setTimeout(r, 50));

      const selectedHidden = document.querySelector('[data-reading-goal-form] input[name="year"]');
      const selectedYearAfterFocus = document.querySelector('[data-reading-goal-strip]')?.getAttribute('data-reading-goal-year') ?? null;
      const selectedBooksLabel = document.querySelector('[data-reading-goal-books-label]')?.textContent?.trim();
      const selectedHiddenYear = selectedHidden ? selectedHidden.value : null;

      // Clear explicit past year filter -> falls back to refreshed current year 2026
      document.querySelector('[data-taste-year="2025"]')?.click();
      await new Promise((r) => setTimeout(r, 50));
      const deselectedHidden = document.querySelector('[data-reading-goal-form] input[name="year"]');
      return {
        errors: [...window.__runtimeErrors],
        selectedYearAfterFocus,
        selectedBooksLabel,
        selectedHiddenYear,
        deselectedYear: document.querySelector('[data-reading-goal-strip]')?.getAttribute('data-reading-goal-year') ?? null,
        deselectedHiddenYear: deselectedHidden ? deselectedHidden.value : null,
      };
    })()`);
    expect(pastYearPreserved.errors).toEqual([]);
    expect(pastYearPreserved.selectedYearAfterFocus).toBe("2025");
    expect(pastYearPreserved.selectedBooksLabel).toBe("1 / 10 books");
    expect(pastYearPreserved.selectedHiddenYear).toBe("2025");
    expect(pastYearPreserved.deselectedYear).toBe("2026");
    expect(pastYearPreserved.deselectedHiddenYear).toBe("2026");
  });
});
