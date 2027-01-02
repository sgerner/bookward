import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("SeriesBacklistModal in ReadingHistoryPanel (Chromium)", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_series_backlist_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_SeriesBacklistHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";

            const cacheKey = {};
            const sessionKey = {};
            const profileHeaders = { "x-test-profile": "reader-1" };
          </script>

          <main>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              decisionsSearch=""
              browserTimeZone="UTC"
              {profileHeaders}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_series_backlist_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_SeriesBacklistHost.svelte";

          let lockedTombShortlistCount = 0;
          let failFirstOutageRequest = true;
          const backlistRequests: string[] = [];
          const shortlistPosts: Array<Record<string, unknown>> = [];
          const bulkUndoPosts: Array<Record<string, unknown>> = [];

          const historyItems = [
            {
              id: 1,
              title: "Gideon the Ninth (The Locked Tomb, #1)",
              author: "Tamsyn Muir",
              additional_authors: "",
              rating: 5,
              read_at: "2025-01-10",
              source: "manual",
              created_at: "2025-01-10T12:00:00Z",
              series_label: "The Locked Tomb #1",
              series_name: "The Locked Tomb",
              series_volume: "1",
              series_key: "the locked tomb",
              rank_score: null,
              algorithm_score: 95,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 2,
              title: "Nona the Ninth (The Locked Tomb, #3)",
              author: "Tamsyn Muir",
              additional_authors: "",
              rating: 4.5,
              read_at: "2025-02-14",
              source: "manual",
              created_at: "2025-02-14T12:00:00Z",
              series_label: "The Locked Tomb #3",
              series_name: "The Locked Tomb",
              series_volume: "3",
              series_key: "the locked tomb",
              rank_score: null,
              algorithm_score: 94,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const rawUrl =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.toString()
                  : input.url;
            const url = new URL(rawUrl, window.location.origin);

            if (url.pathname === "/api/reading-history") {
              return new Response(JSON.stringify({ items: historyItems }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (url.pathname === "/api/reading-history/scores") {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (url.pathname === "/api/reading-history/started-series") {
              return new Response(
                JSON.stringify({
                  items: [
                    {
                      series_key: "the locked tomb",
                      display_name: "The Locked Tomb",
                      author: "Tamsyn Muir",
                      read_volumes: ["1", "3"],
                      latest_volume: "3",
                      missing_volumes: ["2"],
                      entries: [
                        {
                          title: "Gideon the Ninth (The Locked Tomb, #1)",
                          volume: "1",
                          role: "core",
                          status: "read",
                          first_publication_year: 2019,
                        },
                        {
                          title: "Nona the Ninth (The Locked Tomb, #3)",
                          volume: "3",
                          role: "core",
                          status: "read",
                          first_publication_year: 2022,
                        },
                      ],
                      read_count: 2,
                      discover_count: 1,
                      shortlist_count: lockedTombShortlistCount,
                      upcoming_count: 0,
                      next_candidate_title: null,
                      next_candidate_volume: null,
                    },
                    {
                      series_key: "niche series",
                      display_name: "Niche Series",
                      author: "Indie Author",
                      read_volumes: ["1"],
                      latest_volume: "1",
                      missing_volumes: [],
                      entries: [
                        {
                          title: "First Indie Book (Niche Series, #1)",
                          volume: "1",
                          role: "core",
                          status: "read",
                          first_publication_year: 2021,
                        },
                      ],
                      read_count: 1,
                      discover_count: 0,
                      shortlist_count: 0,
                      upcoming_count: 0,
                      next_candidate_title: null,
                      next_candidate_volume: null,
                    },
                    {
                      series_key: "outage series",
                      display_name: "Outage Series",
                      author: "Flaky Author",
                      read_volumes: ["1"],
                      latest_volume: "1",
                      missing_volumes: [],
                      entries: [],
                      read_count: 1,
                      discover_count: 0,
                      shortlist_count: 0,
                      upcoming_count: 0,
                      next_candidate_title: null,
                      next_candidate_volume: null,
                    },
                  ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.pathname === "/api/series/backlist") {
              backlistRequests.push(url.pathname + url.search);
              const keyParam = url.searchParams.get("key") ?? "";
              const offset = Number(url.searchParams.get("offset") ?? "0");

              if (keyParam === "outage series") {
                if (failFirstOutageRequest) {
                  failFirstOutageRequest = false;
                  return new Response(
                    JSON.stringify({
                      message: "Open Library could not be reached right now.",
                    }),
                    { status: 502, headers: { "content-type": "application/json" } },
                  );
                }
                return new Response(
                  JSON.stringify({
                    status: "ok",
                    series: "Outage Series",
                    canonical_key: "outage series",
                    author: "Flaky Author",
                    missing_volumes: [],
                    total_works: 1,
                    offset: 0,
                    limit: 20,
                    has_more: false,
                    next_offset: null,
                    cached: false,
                    unread_count: 1,
                    works: [
                      {
                        work_id: "/works/OL999W",
                        title: "Recovered Sequel (Outage Series, #2)",
                        author: "Flaky Author",
                        first_publication_year: 2024,
                        openlibrary_url: "https://openlibrary.org/works/OL999W",
                        series_name: "Outage Series",
                        series_volume: "2",
                        series_role: "core",
                        local_status: "unread",
                        local_candidate_id: null,
                        fills_missing_volume: false,
                      },
                    ],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }

              if (keyParam === "niche series") {
                return new Response(
                  JSON.stringify({
                    status: "not_found",
                    series: "Niche Series",
                    canonical_key: "niche series",
                    author: "Indie Author",
                    missing_volumes: [],
                    total_works: 30,
                    offset,
                    limit: 20,
                    has_more: offset === 0,
                    next_offset: offset === 0 ? 20 : null,
                    cached: false,
                    unread_count: 0,
                    works: [],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }

              if (offset === 0) {
                return new Response(
                  JSON.stringify({
                    status: "ok",
                    series: "The Locked Tomb",
                    canonical_key: "the locked tomb",
                    author: "Tamsyn Muir",
                    missing_volumes: ["2"],
                    total_works: 5,
                    offset: 0,
                    limit: 20,
                    has_more: true,
                    next_offset: 4,
                    cached: false,
                    unread_count: 1,
                    works: [
                      {
                        work_id: "/works/OL2005W",
                        title: "Doctor Sex (The Locked Tomb, #0.5)",
                        author: "Tamsyn Muir",
                        first_publication_year: 2023,
                        openlibrary_url: "https://openlibrary.org/works/OL2005W",
                        series_name: "The Locked Tomb",
                        series_volume: "0.5",
                        series_role: "novella",
                        local_status: "past_decisions",
                        local_candidate_id: 700,
                        fills_missing_volume: false,
                      },
                      {
                        work_id: "/works/OL201W",
                        title: "Gideon the Ninth (The Locked Tomb, #1)",
                        author: "Tamsyn Muir",
                        first_publication_year: 2019,
                        openlibrary_url: "https://openlibrary.org/works/OL201W",
                        series_name: "The Locked Tomb",
                        series_volume: "1",
                        series_role: "core",
                        local_status: "read",
                        local_candidate_id: null,
                        fills_missing_volume: false,
                      },
                      {
                        work_id: "/works/OL202W",
                        title: "Harrow the Ninth",
                        author: "Tamsyn Muir",
                        first_publication_year: 2020,
                        openlibrary_url: "https://openlibrary.org/works/OL202W",
                        series_name: "The Locked Tomb",
                        series_volume: "2",
                        series_role: "core",
                        local_status: "unread",
                        local_candidate_id: null,
                        fills_missing_volume: true,
                      },
                      {
                        work_id: "/works/OL2025W",
                        title: "As Yet Unsent (The Locked Tomb, #2.5)",
                        author: "Tamsyn Muir",
                        first_publication_year: 2021,
                        openlibrary_url: "https://openlibrary.org/works/OL2025W",
                        series_name: "The Locked Tomb",
                        series_volume: "2.5",
                        series_role: "novella",
                        local_status: "discover",
                        local_candidate_id: 701,
                        fills_missing_volume: false,
                      },
                    ],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }

              return new Response(
                JSON.stringify({
                  status: "ok",
                  series: "The Locked Tomb",
                  canonical_key: "the locked tomb",
                  author: "Tamsyn Muir",
                  missing_volumes: ["2"],
                  total_works: 5,
                  offset: 4,
                  limit: 20,
                  has_more: false,
                  next_offset: null,
                  cached: false,
                  unread_count: 1,
                  works: [
                    {
                      work_id: "/works/OL204W",
                      title: "Alecto the Ninth (The Locked Tomb, #4)",
                      author: "Tamsyn Muir",
                      first_publication_year: 2026,
                      openlibrary_url: "https://openlibrary.org/works/OL204W",
                      series_name: "The Locked Tomb",
                      series_volume: "4",
                      series_role: "core",
                      local_status: "unread",
                      local_candidate_id: null,
                      fills_missing_volume: false,
                    },
                  ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.pathname === "/api/series/backlist/shortlist") {
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              shortlistPosts.push(body);
              lockedTombShortlistCount += 1;
              return new Response(
                JSON.stringify({
                  candidate: {
                    id: 950,
                    title: String(body.title ?? ""),
                    author: String(body.author ?? ""),
                    status: "saved",
                    release_date: "2020-01-01",
                    date_kind: "publication",
                    first_publication_year: 2020,
                    release_status: "published",
                    series_label: "The Locked Tomb #2",
                    series_name: "The Locked Tomb",
                    series_volume: "2",
                    series_continuation: true,
                    score: 0,
                    cover_url: null,
                    source_name: "Open Library · Author backlist",
                    recommendation_run_id: null,
                  },
                  already_shortlisted: false,
                  work_id: String(body.work_id ?? ""),
                  decision_id: 77,
                  previous_status: "new",
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.pathname === "/api/recommendations/bulk-undo") {
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              bulkUndoPosts.push(body);
              lockedTombShortlistCount = Math.max(0, lockedTombShortlistCount - 1);
              return new Response(
                JSON.stringify({
                  items: [{ id: 950, status: "new" }],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            return new Response("{}", {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          (window as unknown as Record<string, unknown>).__seriesBacklistTest = {
            getBacklistRequests: () => backlistRequests,
            getShortlistPosts: () => shortlistPosts,
            getBulkUndoPosts: () => bulkUndoPosts,
          };

          const root = document.createElement("div");
          document.body.appendChild(root);
          mount(Host, { target: root });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  });

  afterAll(async () => {
    await session?.close();
  });

  it("opens from a started-series card, sorts, highlights gaps, shortlists, undoes, and paginates", async () => {
    const initialState = await session.evaluate<{
      missingPills: Array<string | undefined>;
      items: Array<{
        workId: string | null;
        status: string | null;
        badge: string | undefined;
        fillsGap: boolean;
      }>;
    }>(`(async () => {
      const waitFor = async (selector) => {
        for (let i = 0; i < 80; i++) {
          const el = document.querySelector(selector);
          if (el) return el;
          await new Promise((r) => setTimeout(r, 25));
        }
        throw new Error('Timed out waiting for ' + selector);
      };
      const lookupBtn = await waitFor('[data-started-series-lookup="the locked tomb"]');
      lookupBtn.click();
      await waitFor('[data-series-backlist-list]');
      const missingPills = Array.from(
        document.querySelectorAll('[data-series-backlist-missing-pill]'),
      ).map((el) => el.textContent?.trim());
      const items = Array.from(
        document.querySelectorAll('[data-series-backlist-work-id]'),
      ).map((el) => ({
        workId: el.getAttribute('data-series-backlist-work-id'),
        status: el.getAttribute('data-series-backlist-status'),
        badge: el.querySelector('[data-series-backlist-local-badge]')?.textContent?.trim(),
        fillsGap: Boolean(el.querySelector('[data-series-backlist-fills-gap]')),
      }));
      return { missingPills, items };
    })()`);

    expect(initialState.missingPills).toEqual(["Missing #2"]);
    expect(initialState.items).toEqual([
      {
        workId: "/works/OL2005W",
        status: "past_decisions",
        badge: "Past decisions",
        fillsGap: false,
      },
      {
        workId: "/works/OL201W",
        status: "read",
        badge: "Read",
        fillsGap: false,
      },
      {
        workId: "/works/OL202W",
        status: "unread",
        badge: undefined,
        fillsGap: true,
      },
      {
        workId: "/works/OL2025W",
        status: "discover",
        badge: "Discover",
        fillsGap: false,
      },
    ]);

    const interactions = await session.evaluate<{
      pubOrder: Array<string | null>;
      afterShortlistStatus: string | null;
      afterShortlistBadge: string | undefined;
      afterShortlistCardText: string;
      afterUndoStatus: string | null;
      afterUndoCardText: string;
      hasLoadedPage2Work: boolean;
      loadMoreGone: boolean;
    }>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 80; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 25));
        }
        throw new Error('Timed out waiting for ' + label);
      };

      // Toggle to Publication year order -> 2019 (#1), 2020 (#2), 2021 (#2.5), 2023 (#0.5).
      document.querySelector('[data-series-backlist-sort-publication]').click();
      await new Promise((r) => setTimeout(r, 20));
      const pubOrder = Array.from(
        document.querySelectorAll('[data-series-backlist-work-id]'),
      ).map((el) => el.getAttribute('data-series-backlist-work-id'));

      // Switch back to Volume order.
      document.querySelector('[data-series-backlist-sort-volume]').click();
      await new Promise((r) => setTimeout(r, 20));

      // Shortlist missing #2 (Harrow the Ninth).
      document.querySelector('[data-series-backlist-shortlist="/works/OL202W"]').click();
      await waitFor(
        () => Boolean(document.querySelector('[data-series-backlist-undo="/works/OL202W"]')) &&
          (document.querySelector('[data-started-series-row="the locked tomb"]')?.textContent ?? '').includes('1 Shortlisted'),
        'shortlist update',
      );
      const rowAfterShortlist = document.querySelector('[data-series-backlist-work-id="/works/OL202W"]');
      const afterShortlistStatus = rowAfterShortlist?.getAttribute('data-series-backlist-status') ?? null;
      const afterShortlistBadge = rowAfterShortlist?.querySelector('[data-series-backlist-local-badge]')?.textContent?.trim();
      const afterShortlistCardText = document.querySelector('[data-started-series-row="the locked tomb"]')?.textContent ?? '';

      // Undo shortlisting #2 -> returns to unread and refreshes card shortlist count.
      document.querySelector('[data-series-backlist-undo="/works/OL202W"]').click();
      await waitFor(
        () => Boolean(document.querySelector('[data-series-backlist-shortlist="/works/OL202W"]')) &&
          !(document.querySelector('[data-started-series-row="the locked tomb"]')?.textContent ?? '').includes('1 Shortlisted'),
        'undo update',
      );
      const rowAfterUndo = document.querySelector('[data-series-backlist-work-id="/works/OL202W"]');
      const afterUndoStatus = rowAfterUndo?.getAttribute('data-series-backlist-status') ?? null;
      const afterUndoCardText = document.querySelector('[data-started-series-row="the locked tomb"]')?.textContent ?? '';

      // Paginate with Load more works.
      document.querySelector('[data-series-backlist-load-more]').click();
      await waitFor(
        () => Boolean(document.querySelector('[data-series-backlist-work-id="/works/OL204W"]')),
        'page 2 work',
      );
      const hasLoadedPage2Work = Boolean(document.querySelector('[data-series-backlist-work-id="/works/OL204W"]'));
      const loadMoreGone = document.querySelector('[data-series-backlist-load-more]') === null;

      // Close modal.
      document.querySelector('[data-series-backlist-close]').click();
      await new Promise((r) => setTimeout(r, 30));

      return {
        pubOrder,
        afterShortlistStatus,
        afterShortlistBadge,
        afterShortlistCardText,
        afterUndoStatus,
        afterUndoCardText,
        hasLoadedPage2Work,
        loadMoreGone,
      };
    })()`);

    expect(interactions.pubOrder).toEqual([
      "/works/OL201W",
      "/works/OL202W",
      "/works/OL2025W",
      "/works/OL2005W",
    ]);
    expect(interactions.afterShortlistStatus).toBe("shortlist");
    expect(interactions.afterShortlistBadge).toBe("Shortlist");
    expect(interactions.afterShortlistCardText).toContain("1 Shortlisted");
    expect(interactions.afterUndoStatus).toBe("unread");
    expect(interactions.afterUndoCardText).not.toContain("1 Shortlisted");
    expect(interactions.hasLoadedPage2Work).toBe(true);
    expect(interactions.loadMoreGone).toBe(true);
  });

  it("shows empty state with local entries when Open Library returns zero matches", async () => {
    const emptyState = await session.evaluate<{
      emptyText: string;
      hasLocalFallback: boolean;
    }>(`(async () => {
      document.querySelector('[data-started-series-lookup="niche series"]').click();
      // The first page matches nothing but more results remain.
      for (let i = 0; i < 80 && !document.querySelector('[data-series-backlist-load-more]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      document.querySelector('[data-series-backlist-load-more]').click();
      for (let i = 0; i < 80 && !document.querySelector('[data-series-backlist-empty]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const emptyText = document.querySelector('[data-series-backlist-empty]')?.textContent?.trim() ?? '';
      const hasLocalFallback = Boolean(document.querySelector('[data-series-backlist-local-fallback]'));
      document.querySelector('[data-series-backlist-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return { emptyText, hasLocalFallback };
    })()`);

    expect(emptyState.emptyText).toContain(
      "No matching Open Library installments were found for Niche Series.",
    );
    expect(emptyState.hasLocalFallback).toBe(true);
    expect(emptyState.emptyText).toContain("First Indie Book (Niche Series, #1)");
  });

  it("displays an inline error alert with a working Retry button on upstream failure", async () => {
    const retryResult = await session.evaluate<{
      errorText: string;
      recoveredTitle: string;
    }>(`(async () => {
      document.querySelector('[data-started-series-lookup="outage series"]').click();
      for (let i = 0; i < 80 && !document.querySelector('[data-series-backlist-error]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const errorText = document.querySelector('[data-series-backlist-error]')?.textContent?.trim() ?? '';
      document.querySelector('[data-series-backlist-retry]').click();
      for (let i = 0; i < 80 && !document.querySelector('[data-series-backlist-work-id="/works/OL999W"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const recoveredTitle =
        document.querySelector('[data-series-backlist-work-id="/works/OL999W"] [data-series-backlist-title]')?.textContent?.trim() ?? '';
      document.querySelector('[data-series-backlist-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return { errorText, recoveredTitle };
    })()`);

    expect(retryResult.errorText).toContain(
      "Open Library could not be reached right now.",
    );
    expect(retryResult.recoveredTitle).toBe("Recovered Sequel (Outage Series, #2)");
  });
});
