import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("AuthorBacklistModal Open Library backlist in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_ol_backlist_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_OLBacklistHost.svelte": `
          <script lang="ts">
            import AuthorBacklistModal from "./AuthorBacklistModal.svelte";
            import type { ProfileRole } from "../../../routes/api/authors/summary/+server.js";

            let open = $state(false);
            let role = $state<ProfileRole>("author");
            let author = $state("Ursula K. Le Guin");
            let authorKey = $state<string | null>("ursula k. le guin");
            let shortlistCallbacks: Array<{ id: number; title: string; already: boolean }> = [];

            function openModal(nextAuthor: string, nextRole: ProfileRole = "author") {
              role = nextRole;
              author = nextAuthor;
              authorKey = nextAuthor.toLowerCase();
              open = true;
            }

            (globalThis as unknown as Record<string, unknown>).__olBacklistHost = {
              openModal,
              closeModal: () => {
                open = false;
              },
              getShortlistCallbacks: () => shortlistCallbacks,
            };
          </script>

          <main>
            <AuthorBacklistModal
              {open}
              {role}
              {author}
              {authorKey}
              onShortlistWorkAdded={(candidate, alreadyShortlisted) => {
                shortlistCallbacks = [
                  ...shortlistCallbacks,
                  { id: candidate.id, title: candidate.title, already: alreadyShortlisted },
                ];
              }}
              onClose={() => {
                open = false;
              }}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_ol_backlist_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_OLBacklistHost.svelte";

          const backlistRequests: string[] = [];
          const shortlistPosts: Array<Record<string, unknown>> = [];
          let failFirstErrorAuthor = true;
          let holdAsyncBacklist = false;
          let releaseAsyncBacklist: (() => void) | null = null;

          const originalFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const rawUrl =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.toString()
                  : input.url;
            const url = new URL(rawUrl, window.location.origin);

            if (url.pathname === "/api/authors/summary") {
              const authorParam = url.searchParams.get("author") ?? "";
              const roleParam = url.searchParams.get("role") ?? "author";
              return new Response(
                JSON.stringify({
                  role: roleParam,
                  display_name: authorParam || "Ursula K. Le Guin",
                  canonical_key: (authorParam || "ursula k. le guin").toLowerCase(),
                  followed: false,
                  muted: false,
                  read_count: 1,
                  average_rating: 5,
                  upcoming_count: 0,
                  counts: { read: 1, shortlist: 0, discover: 1, past_decisions: 0 },
                  read: [
                    {
                      id: 11,
                      title: "The Left Hand of Darkness",
                      author: authorParam || "Ursula K. Le Guin",
                      additional_authors: null,
                      rating: 5,
                      read_at: "2024-01-10",
                      series_label: null,
                      series_name: null,
                      series_volume: null,
                      exclude_from_recommendations: false,
                      tags: [],
                    },
                  ],
                  shortlist: [],
                  discover: [
                    {
                      id: 501,
                      title: "The Lathe of Heaven",
                      author: authorParam || "Ursula K. Le Guin",
                      status: "recommended",
                      release_date: "1971-01-01",
                      date_kind: "publication",
                      first_publication_year: 1971,
                      release_status: "published",
                      series_label: null,
                      series_name: null,
                      series_volume: null,
                      series_continuation: false,
                      score: 92,
                      cover_url: null,
                      source_name: "Feed A",
                      recommendation_run_id: 1,
                    },
                  ],
                  past_decisions: [],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.pathname === "/api/authors/backlist") {
              backlistRequests.push(url.pathname + url.search);
              const authorParam = url.searchParams.get("author") ?? "";
              const offset = Number(url.searchParams.get("offset") ?? "0");

              if (holdAsyncBacklist && offset === 0) {
                await new Promise<void>((resolve) => {
                  releaseAsyncBacklist = resolve;
                });
                holdAsyncBacklist = false;
              }

              if (authorParam === "Offline Author" && failFirstErrorAuthor) {
                failFirstErrorAuthor = false;
                return new Response(
                  JSON.stringify({ message: "Open Library could not be reached right now." }),
                  { status: 502, headers: { "content-type": "application/json" } },
                );
              }

              if (offset === 0) {
                return new Response(
                  JSON.stringify({
                    status: "ok",
                    author: authorParam,
                    canonical_key: authorParam.toLowerCase(),
                    ol_author_id: "OL31356A",
                    ol_author_name: authorParam,
                    resolution_source: "verified_work",
                    total_works: 3,
                    offset: 0,
                    limit: 20,
                    has_more: true,
                    next_offset: 2,
                    cached: false,
                    unread_count: 1,
                    works: [
                      {
                        work_id: "/works/OL59863W",
                        title: "The Left Hand of Darkness",
                        author: authorParam,
                        first_publication_year: 1969,
                        openlibrary_url: "https://openlibrary.org/works/OL59863W",
                        local_status: "read",
                        local_candidate_id: null,
                      },
                      {
                        work_id: "/works/OL59870W",
                        title: "A Wizard of Earthsea",
                        author: authorParam,
                        first_publication_year: 1968,
                        openlibrary_url: "https://openlibrary.org/works/OL59870W",
                        local_status: "unread",
                        local_candidate_id: null,
                      },
                    ],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }

              return new Response(
                JSON.stringify({
                  status: "ok",
                  author: authorParam,
                  canonical_key: authorParam.toLowerCase(),
                  ol_author_id: "OL31356A",
                  ol_author_name: authorParam,
                  resolution_source: "verified_work",
                  total_works: 3,
                  offset: 2,
                  limit: 20,
                  has_more: false,
                  next_offset: null,
                  cached: false,
                  unread_count: 1,
                  works: [
                    {
                      work_id: "/works/OL59871W",
                      title: "The Tombs of Atuan",
                      author: authorParam,
                      first_publication_year: 1971,
                      openlibrary_url: "https://openlibrary.org/works/OL59871W",
                      local_status: "unread",
                      local_candidate_id: null,
                    },
                  ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.pathname === "/api/authors/backlist/shortlist" && init?.method === "POST") {
              const payload = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
              shortlistPosts.push(payload);
              return new Response(
                JSON.stringify({
                  candidate: {
                    id: 900 + shortlistPosts.length,
                    title: String(payload.title ?? ""),
                    author: String(payload.author ?? ""),
                    status: "saved",
                    release_date: payload.first_publication_year
                      ? String(payload.first_publication_year) + "-01-01"
                      : null,
                    date_kind: payload.first_publication_year ? "publication" : "unknown",
                    first_publication_year:
                      typeof payload.first_publication_year === "number"
                        ? payload.first_publication_year
                        : null,
                    release_status: "published",
                    series_label: null,
                    series_name: null,
                    series_volume: null,
                    series_continuation: false,
                    score: 0,
                    cover_url: null,
                    source_name: "Open Library · Author backlist",
                    recommendation_run_id: null,
                  },
                  already_shortlisted: false,
                  work_id: String(payload.work_id ?? ""),
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            return originalFetch(input, init);
          };

          (globalThis as unknown as Record<string, unknown>).__olBacklistTest = {
            getBacklistRequests: () => [...backlistRequests],
            clearBacklistRequests: () => {
              backlistRequests.length = 0;
            },
            getShortlistPosts: () => [...shortlistPosts],
            setHoldAsyncBacklist: (value: boolean) => {
              holdAsyncBacklist = value;
            },
            releaseAsyncBacklist: () => {
              releaseAsyncBacklist?.();
              releaseAsyncBacklist = null;
            },
          };

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitFor(predicateExpr: string, timeoutMs = 4000): Promise<void> {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + ${timeoutMs};
      while (Date.now() < deadline) {
        if (${predicateExpr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${predicateExpr});
    })()`);
    expect(ok, `Timed out waiting for: ${predicateExpr}`).toBe(true);
  }

  it("renders local buckets immediately, loads Open Library backlist asynchronously, supports one-click Shortlist and pagination", async () => {
    await session.evaluate(`
      window.__olBacklistTest.clearBacklistRequests();
      window.__olBacklistTest.setHoldAsyncBacklist(true);
      window.__olBacklistHost.openModal("Ursula K. Le Guin", "author");
    `);

    // Local Reading History renders immediately while Open Library backlist is still loading.
    await waitFor(
      `document.querySelector('[data-author-bucket="read"]')?.textContent?.includes('The Left Hand of Darkness') && document.querySelector('[data-author-backlist-loading]') !== null`,
    );

    // Release Open Library response and verify unread + matched rows appear.
    await session.evaluate(`window.__olBacklistTest.releaseAsyncBacklist()`);
    await waitFor(
      `document.querySelector('[data-author-backlist-work-id="/works/OL59870W"]') !== null`,
    );

    const initialState = await session.evaluate<{
      unreadCount: string | null;
      readBadge: string | null;
      earthseaYear: string | null;
      hasShortlistBtn: boolean;
      hasLoadMoreBtn: boolean;
    }>(`(() => ({
      unreadCount: document.querySelector('[data-author-backlist-unread-count]')?.textContent?.trim() ?? null,
      readBadge: document.querySelector('[data-author-backlist-work-id="/works/OL59863W"] [data-author-backlist-local-badge="read"]')?.textContent?.trim() ?? null,
      earthseaYear: document.querySelector('[data-author-backlist-work-id="/works/OL59870W"] [data-author-backlist-year]')?.textContent?.trim() ?? null,
      hasShortlistBtn: document.querySelector('[data-author-backlist-shortlist="/works/OL59870W"]') !== null,
      hasLoadMoreBtn: document.querySelector('[data-author-backlist-load-more]') !== null,
    }))()`);

    expect(initialState).toEqual({
      unreadCount: "1",
      readBadge: "In Reading History",
      earthseaYear: "1968",
      hasShortlistBtn: true,
      hasLoadMoreBtn: true,
    });

    // Click Shortlist on A Wizard of Earthsea and verify both Shortlist and Unread Backlist sections update.
    await session.evaluate(`
      document.querySelector('[data-author-backlist-shortlist="/works/OL59870W"]')?.click();
    `);
    await waitFor(
      `document.querySelector('[data-author-bucket="shortlist"]')?.textContent?.includes('A Wizard of Earthsea') && document.querySelector('[data-author-backlist-work-id="/works/OL59870W"] [data-author-backlist-local-badge="shortlist"]') !== null`,
    );

    const afterShortlist = await session.evaluate<{
      unreadCount: string | null;
      callbacks: Array<{ id: number; title: string; already: boolean }>;
    }>(`(() => ({
      unreadCount: document.querySelector('[data-author-backlist-unread-count]')?.textContent?.trim() ?? null,
      callbacks: window.__olBacklistHost.getShortlistCallbacks(),
    }))()`);
    expect(afterShortlist.unreadCount).toBe("0");
    expect(afterShortlist.callbacks).toEqual([
      { id: 901, title: "A Wizard of Earthsea", already: false },
    ]);

    // Click Load more works and verify page 2 appends.
    await session.evaluate(`
      document.querySelector('[data-author-backlist-load-more]')?.click();
    `);
    await waitFor(
      `document.querySelector('[data-author-backlist-work-id="/works/OL59871W"]') !== null`,
    );
    const afterLoadMore = await session.evaluate<{
      unreadCount: string | null;
      hasLoadMoreBtn: boolean;
    }>(`(() => ({
      unreadCount: document.querySelector('[data-author-backlist-unread-count]')?.textContent?.trim() ?? null,
      hasLoadMoreBtn: document.querySelector('[data-author-backlist-load-more]') !== null,
    }))()`);
    expect(afterLoadMore).toEqual({
      unreadCount: "1",
      hasLoadMoreBtn: false,
    });
  });

  it("shows an inline retry state on Open Library error without blocking local buckets", async () => {
    await session.evaluate(`
      window.__olBacklistHost.openModal("Offline Author", "author");
    `);

    await waitFor(
      `document.querySelector('[data-author-backlist-error]') !== null && document.querySelector('[data-author-bucket="read"]')?.textContent?.includes('The Left Hand of Darkness')`,
    );

    // Clicking Retry recovers and loads works.
    await session.evaluate(`
      document.querySelector('[data-author-backlist-retry]')?.click();
    `);
    await waitFor(
      `document.querySelector('[data-author-backlist-work-id="/works/OL59870W"]') !== null`,
    );
  });

  it("does not request Open Library backlist for narrator or translator profiles", async () => {
    await session.evaluate(`
      window.__olBacklistTest.clearBacklistRequests();
      window.__olBacklistHost.openModal("Moira Quirk", "narrator");
    `);
    await waitFor(
      `document.querySelector('[data-author-backlist-modal="narrator"]') !== null && document.querySelector('[data-author-bucket="read"]') !== null`,
    );

    const narratorState = await session.evaluate<{
      requests: string[];
      hasBacklistSection: boolean;
    }>(`(() => ({
      requests: window.__olBacklistTest.getBacklistRequests(),
      hasBacklistSection: document.querySelector('[data-author-bucket="unread_backlist"]') !== null,
    }))()`);
    expect(narratorState).toEqual({
      requests: [],
      hasBacklistSection: false,
    });

    await session.evaluate(`
      window.__olBacklistHost.openModal("Ken Liu", "translator");
    `);
    await waitFor(
      `document.querySelector('[data-author-backlist-modal="translator"]') !== null && document.querySelector('[data-author-bucket="read"]') !== null`,
    );

    const translatorState = await session.evaluate<{
      requests: string[];
      hasBacklistSection: boolean;
    }>(`(() => ({
      requests: window.__olBacklistTest.getBacklistRequests(),
      hasBacklistSection: document.querySelector('[data-author-bucket="unread_backlist"]') !== null,
    }))()`);
    expect(translatorState).toEqual({
      requests: [],
      hasBacklistSection: false,
    });
  });
});
