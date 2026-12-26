import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession, OPEN_BOOK_DETAILS,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("book links on a direct load of Reading History", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_book_links_entry.svelte.ts",
      files: {
        "src/routes/__virtual_book_links_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          const makeBook = (
            id: number,
            title: string,
            status: string,
            opts: {
              author?: string;
              genres?: string[];
              series_label?: string | null;
              personal_tags?: string[];
            } = {},
          ) => ({
            id,
            title,
            author: opts.author ?? "Author " + id,
            synopsis: "Synopsis for " + title,
            cover_url: "",
            source_url: "https://books.example/" + id,
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2024-05-01",
            published_kind: "published",
            genres: opts.genres ?? ["Science Fiction"],
            series_label: opts.series_label ?? null,
            personal_tags: opts.personal_tags ?? [],
            score: 94,
            metadata_confidence: 0.95,
            explanation: ["Matches reader taste"],
            reason: "Matches reader taste",
            status,
            recommendation_run_id: status === "recommended" ? "run-nav-1" : "",
          });

          const discoverBooks = [
            makeBook(101, "The Obelisk Gate", "recommended", {
              author: "N. K. Jemisin",
              genres: ["Fantasy"],
              series_label: "The Broken Earth #2",
            }),
          ];

          const shortlistBooks = [
            makeBook(201, "Record of a Spaceborn Few", "saved", {
              author: "Becky Chambers",
              genres: ["Science Fiction"],
              series_label: "Wayfarers #3",
              personal_tags: ["space-opera"],
            }),
          ];

          const historyItems = [
            {
              id: 401,
              title: "The Fifth Season (The Broken Earth, #1)",
              author: "N. K. Jemisin",
              additional_authors: "",
              rating: 5,
              read_at: "2026-01-15",
              source: "manual",
              created_at: "2026-01-15T12:00:00Z",
              series_label: "The Broken Earth #1",
              series_name: "The Broken Earth",
              series_volume: "1",
              series_key: "the broken earth",
              rank_score: null,
              algorithm_score: 96,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 402,
              title: "A Closed and Common Orbit (Wayfarers, #2)",
              author: "Becky Chambers",
              additional_authors: "",
              rating: 5,
              read_at: "2025-11-08",
              source: "manual",
              created_at: "2025-11-08T12:00:00Z",
              series_label: "Wayfarers #2",
              series_name: "Wayfarers",
              series_volume: "2",
              series_key: "wayfarers",
              rank_score: null,
              algorithm_score: 92,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          const startedSeriesItems = [
            {
              series_key: "the broken earth",
              display_name: "The Broken Earth",
              author: "N. K. Jemisin",
              read_volumes: ["1"],
              latest_volume: "1",
              read_count: 1,
              discover_count: 1,
              shortlist_count: 0,
              upcoming_count: 0,
              next_candidate_title: "The Obelisk Gate",
              next_candidate_volume: "2",
            },
            {
              series_key: "wayfarers",
              display_name: "Wayfarers",
              author: "Becky Chambers",
              read_volumes: ["2"],
              latest_volume: "2",
              read_count: 1,
              discover_count: 0,
              shortlist_count: 1,
              upcoming_count: 0,
              next_candidate_title: "Record of a Spaceborn Few",
              next_candidate_volume: "3",
            },
          ];

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-nav-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-nav-1",
            books: [...discoverBooks, ...shortlistBooks],
            recommendations_has_more: false,
            recommendation_genres: ["Science Fiction", "Fantasy"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: ["Science Fiction", "Fantasy"],
            history: [],
            readCount: 2,
            shortlistCount: 1,
            candidateCount: 2,
            acceptedCandidateCount: 2,
            priorDecisionCount: 2,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: false,
              decisions: false,
              history: false,
            },
            backupStatus: {
              enabled: false,
              interval_hours: 24,
              retention_count: 7,
              last_success_at: null,
              last_error: null,
              next_backup_at: null,
              backups: [],
            },
            digestReview: { requested: false, ids: [], books: [] },
            sources: [
              {
                id: 7,
                name: "Speculative Review",
                label: "Speculative Review",
                url: "https://example.org/feed.xml",
                kind: "web",
                lifecycle: "permanent",
                enabled: true,
                book_count: 2,
              },
            ],
            filterPresets: [],
            personalTags: ["cozy", "space-opera"],
            profile: {
              goodreads_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
              default_source_enabled: 1,
              librar_url: "",
              librar_connected: 0,
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "ebook",
              source_sync_interval_hours: 24,
              muted_authors: [],
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 90,
                maximum_books: 5,
                only_new: true,
                app_url: "http://bookward.test",
                discord_webhook_set: false,
                email_to: "",
                email_from: "",
                smtp_host: "",
                smtp_port: 587,
                smtp_security: "starttls",
                smtp_username_set: false,
                smtp_password_set: false,
                last_period: "",
                last_delivery: null,
              },
              api_tokens: [],
            },
            initialSourcesView: null,
            initialSettingsView: null,
          };

          const link = {
            id: 1,
            relationship_type: "prequel",
            note: "",
            source: { book_type: "read", read_id: 401, candidate_id: null, title: historyItems[0].title },
            target: { book_type: "read", read_id: 402, candidate_id: null, title: historyItems[1].title },
          };
          window.fetch = async (input) => {
            const url = String(input instanceof Request ? input.url : input);
            const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
            if (url.includes("/api/relationships/books")) {
              return json({ books: [{ kind: "candidate", id: 201, title: "Record of a Spaceborn Few", author: "Becky Chambers", status: "saved" }] });
            }
            if (url.includes("/api/relationships")) return json({ relationships: [link] });
            if (url.includes("/api/reading-history/scores")) return json({ scores: [] });
            if (url.includes("/api/reading-history")) return json({ items: historyItems });
            return json({ items: [] });
          };

          const startUrl = new URL("http://bookward.test/?view=decisions&filter=read");
          window.history.replaceState({}, "", startUrl.toString());
          page.url = startUrl;
          mount(ReaderPage, {
            target: document.getElementById("app")!,
            props: { data: initialData, form: null },
          });
          flushSync();
        `,
      },
    });
    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("shows saved links and offers shortlist books without visiting other views", async () => {
    const result = await session.evaluate<{ pill: string; option: string }>(`(async () => {
      const find = async (selector) => {
        for (let i = 0; i < 100 && !document.querySelector(selector); i++) {
          await new Promise((r) => setTimeout(r, 25));
        }
        const found = document.querySelector(selector);
        if (!found) throw new Error("Missing " + selector);
        return found;
      };
      ${OPEN_BOOK_DETAILS}
      await openDetails(401);
      const pill = (await find('[data-book-relationship-pill="1"]')).textContent;
      (await find('[data-book-relationships-toggle="read-401"]')).click();
      const option = (await find('[data-book-relationship-option="candidate:201"]')).textContent;
      return { pill, option };
    })()`);

    expect(result.pill).toContain("Prequel to:");
    expect(result.option).toContain("Record of a Spaceborn Few");
  });

  it("focuses the linked read when its pill is followed", async () => {
    const focused = await session.evaluate<string>(`(async () => {
      document.querySelector('[data-book-relationships-toggle="read-401"]').focus();
      document.querySelector('[data-book-relationship-nav="1"]').click();
      for (let i = 0; i < 40 && document.activeElement?.getAttribute("data-book-relationships-toggle") !== "read-402"; i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      return document.activeElement?.getAttribute("data-book-relationships-toggle") ?? "";
    })()`);

    expect(focused).toBe("read-402");
  });
});

describe("deferred Shortlist focus from a direct load of Reading History", () => {
  async function mountScenario(options: {
    links: Array<Record<string, unknown>>;
    shortlistBooksResponse: Array<Record<string, unknown>>;
    deferSavedHydration?: boolean;
    failFirstSavedHydration?: boolean;
  }) {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_deferred_shortlist_focus_entry.svelte.ts",
      files: {
        "src/routes/__virtual_deferred_shortlist_focus_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          const makeBook = (id: number, title: string, status: string) => ({
            id,
            title,
            author: "Becky Chambers",
            synopsis: "Synopsis for " + title,
            cover_url: "",
            source_url: "https://books.example/" + id,
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2024-05-01",
            published_kind: "published",
            genres: ["Science Fiction"],
            series_label: "Wayfarers #3",
            personal_tags: ["space-opera"],
            score: 94,
            metadata_confidence: 0.95,
            explanation: ["Matches reader taste"],
            reason: "Matches reader taste",
            status,
            recommendation_run_id: status === "recommended" ? "run-nav-1" : "",
          });

          const discoverBooks = [
            makeBook(101, "The Obelisk Gate", "recommended"),
          ];
          const shortlistBooks = ${JSON.stringify(options.shortlistBooksResponse)}.map(
            (entry: { id: number; title: string; status: string }) =>
              makeBook(entry.id, entry.title, entry.status),
          );

          const historyItems = [
            {
              id: 401,
              title: "The Fifth Season",
              author: "N. K. Jemisin",
              additional_authors: "",
              rating: 5,
              read_at: "2026-01-15",
              source: "manual",
              created_at: "2026-01-15T12:00:00Z",
              series_label: "The Broken Earth #1",
              series_name: "The Broken Earth",
              series_volume: "1",
              series_key: "the broken earth",
              rank_score: null,
              algorithm_score: 96,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-nav-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-nav-1",
            books: [...discoverBooks],
            recommendations_has_more: false,
            recommendation_genres: ["Science Fiction", "Fantasy"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: ["Science Fiction", "Fantasy"],
            history: [],
            readCount: 1,
            shortlistCount: shortlistBooks.length,
            candidateCount: 2,
            acceptedCandidateCount: 2,
            priorDecisionCount: 1,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: false,
              decisions: false,
              history: false,
            },
            backupStatus: {
              enabled: false,
              interval_hours: 24,
              retention_count: 7,
              last_success_at: null,
              last_error: null,
              next_backup_at: null,
              backups: [],
            },
            digestReview: { requested: false, ids: [], books: [] },
            sources: [
              {
                id: 7,
                name: "Speculative Review",
                label: "Speculative Review",
                url: "https://example.org/feed.xml",
                kind: "web",
                lifecycle: "permanent",
                enabled: true,
                book_count: 2,
              },
            ],
            filterPresets: [],
            personalTags: ["cozy", "space-opera"],
            profile: {
              goodreads_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
              default_source_enabled: 1,
              librar_url: "",
              librar_connected: 0,
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "ebook",
              source_sync_interval_hours: 24,
              muted_authors: [],
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 90,
                maximum_books: 5,
                only_new: true,
                app_url: "http://bookward.test",
                discord_webhook_set: false,
                email_to: "",
                email_from: "",
                smtp_host: "",
                smtp_port: 587,
                smtp_security: "starttls",
                smtp_username_set: false,
                smtp_password_set: false,
                last_period: "",
                last_delivery: null,
              },
              api_tokens: [],
            },
            initialSourcesView: null,
            initialSettingsView: null,
          };

          const links = ${JSON.stringify(options.links)};
          let savedOverviewRequests = 0;
          let resolveSavedOverview: (() => void) | null = null;
          const deferSaved = ${Boolean(options.deferSavedHydration)};
          const failFirstSaved = ${Boolean(options.failFirstSavedHydration)};

          (window as unknown as Record<string, unknown>).__shortlistFocusTest = {
            getSavedOverviewRequests: () => savedOverviewRequests,
            hasPendingSavedOverview: () => resolveSavedOverview !== null,
            resolveSavedOverview: () => {
              const fn = resolveSavedOverview;
              resolveSavedOverview = null;
              fn?.();
            },
          };

          window.fetch = async (input) => {
            const url = String(input instanceof Request ? input.url : input);
            const json = (body: unknown, status = 200) =>
              new Response(JSON.stringify(body), {
                status,
                headers: { "content-type": "application/json" },
              });
            if (url.includes("/api/overview?view=saved")) {
              savedOverviewRequests += 1;
              if (failFirstSaved && savedOverviewRequests === 1) {
                return json({ message: "Temporary shortlist error" }, 500);
              }
              if (deferSaved) {
                await new Promise<void>((resolve) => {
                  resolveSavedOverview = resolve;
                });
              }
              return json({
                books: shortlistBooks,
                shortlistCount: shortlistBooks.length,
                readCount: 1,
                priorDecisionCount: 1,
              });
            }
            if (url.includes("/api/relationships/books")) {
              return json({ books: [] });
            }
            if (url.includes("/api/relationships")) return json({ relationships: links });
            if (url.includes("/api/reading-history/scores")) return json({ scores: [] });
            if (url.includes("/api/reading-history")) return json({ items: historyItems });
            if (url.includes("/api/lists")) return json({ lists: [] });
            return json({ items: [] });
          };

          const startUrl = new URL("http://bookward.test/?view=decisions&filter=read");
          window.history.replaceState({}, "", startUrl.toString());
          page.url = startUrl;
          mount(ReaderPage, {
            target: document.getElementById("app")!,
            props: { data: initialData, form: null },
          });
          flushSync();
        `,
      },
    });
    const session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
    return session;
  }

  async function waitForExpr(session: CdpBrowserSession, expr: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 100; i++) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${expr});
    })()`);
    expect(ok).toBe(true);
  }

  it("waits for Shortlist hydration, focuses the card, and does not overwrite Shortlist search", async () => {
    const session = await mountScenario({
      links: [
        {
          id: 2,
          relationship_type: "companion",
          note: "",
          source: {
            book_type: "read",
            read_id: 401,
            candidate_id: null,
            title: "The Fifth Season",
            status: "read",
          },
          target: {
            book_type: "candidate",
            read_id: null,
            candidate_id: 201,
            title: "Record of a Spaceborn Few",
            status: "saved",
          },
        },
      ],
      shortlistBooksResponse: [
        { id: 201, title: "Record of a Spaceborn Few", status: "saved" },
      ],
      deferSavedHydration: true,
    });

    try {
      await session.openDetails(401);
      await waitForExpr(
        session,
        `Boolean(document.querySelector('[data-book-relationship-nav="2"]'))`,
      );
      await session.evaluate(
        `document.querySelector('[data-book-relationship-nav="2"]').click()`,
      );

      // While /api/overview?view=saved is still pending, search must NOT be populated
      await waitForExpr(
        session,
        `window.__shortlistFocusTest.hasPendingSavedOverview()`,
      );
      const beforeHydration = await session.evaluate<{
        requests: number;
        searchValue: string;
        cardPresent: boolean;
      }>(`(() => ({
        requests: window.__shortlistFocusTest.getSavedOverviewRequests(),
        searchValue: document.querySelector('input[aria-label="Search shortlist"]')?.value ?? '',
        cardPresent: Boolean(document.querySelector('article[data-book-card="201"]')),
      }))()`);
      expect(beforeHydration.requests).toBe(1);
      expect(beforeHydration.searchValue).toBe("");
      expect(beforeHydration.cardPresent).toBe(false);

      // Resolve Shortlist hydration -> card renders, gets focused, search remains empty
      await session.evaluate(`window.__shortlistFocusTest.resolveSavedOverview()`);
      await waitForExpr(
        session,
        `Boolean(document.activeElement?.closest('article[data-book-card="201"]'))`,
      );

      const afterHydration = await session.evaluate<{
        requests: number;
        searchValue: string;
        focusedCardId: string | null;
      }>(`(() => ({
        requests: window.__shortlistFocusTest.getSavedOverviewRequests(),
        searchValue: document.querySelector('input[aria-label="Search shortlist"]')?.value ?? '',
        focusedCardId: document.activeElement?.closest('article[data-book-card]')?.getAttribute('data-book-card') ?? null,
      }))()`);
      expect(afterHydration.requests).toBe(1);
      expect(afterHydration.searchValue).toBe("");
      expect(afterHydration.focusedCardId).toBe("201");
    } finally {
      await session.close();
    }
  }, 60_000);

  it("falls back to Shortlist title search when the linked candidate is absent after hydration", async () => {
    const session = await mountScenario({
      links: [
        {
          id: 3,
          relationship_type: "companion",
          note: "",
          source: {
            book_type: "read",
            read_id: 401,
            candidate_id: null,
            title: "The Fifth Season",
            status: "read",
          },
          target: {
            book_type: "candidate",
            read_id: null,
            candidate_id: 999,
            title: "Missing Shortlist Book",
            status: "saved",
          },
        },
      ],
      shortlistBooksResponse: [
        { id: 201, title: "Record of a Spaceborn Few", status: "saved" },
      ],
      deferSavedHydration: false,
    });

    try {
      await session.openDetails(401);
      await waitForExpr(
        session,
        `Boolean(document.querySelector('[data-book-relationship-nav="3"]'))`,
      );
      await session.evaluate(
        `document.querySelector('[data-book-relationship-nav="3"]').click()`,
      );

      await waitForExpr(
        session,
        `document.querySelector('input[aria-label="Search shortlist"]')?.value === "Missing Shortlist Book"`,
      );

      const searchValue = await session.evaluate<string>(
        `document.querySelector('input[aria-label="Search shortlist"]')?.value ?? ''`,
      );
      expect(searchValue).toBe("Missing Shortlist Book");
    } finally {
      await session.close();
    }
  }, 60_000);

  it("clears pending Shortlist focus when Shortlist hydration errors so retry does not apply stale fallback", async () => {
    const session = await mountScenario({
      links: [
        {
          id: 4,
          relationship_type: "companion",
          note: "",
          source: {
            book_type: "read",
            read_id: 401,
            candidate_id: null,
            title: "The Fifth Season",
            status: "read",
          },
          target: {
            book_type: "candidate",
            read_id: null,
            candidate_id: 999,
            title: "Missing Shortlist Book",
            status: "saved",
          },
        },
      ],
      shortlistBooksResponse: [
        { id: 201, title: "Record of a Spaceborn Few", status: "saved" },
      ],
      failFirstSavedHydration: true,
    });

    try {
      await session.openDetails(401);
      await waitForExpr(
        session,
        `Boolean(document.querySelector('[data-book-relationship-nav="4"]'))`,
      );
      await session.evaluate(
        `document.querySelector('[data-book-relationship-nav="4"]').click()`,
      );

      await waitForExpr(
        session,
        `Boolean(document.querySelector('[data-slice-retry="saved"]'))`,
      );

      // Retry hydration; stale pendingShortlistFocus must have been cleared on error
      await session.evaluate(
        `document.querySelector('[data-slice-retry="saved"]').click()`,
      );
      await waitForExpr(
        session,
        `Boolean(document.querySelector('article[data-book-card="201"]'))`,
      );
      await new Promise((r) => setTimeout(r, 100));

      const searchValue = await session.evaluate<string>(
        `document.querySelector('input[aria-label="Search shortlist"]')?.value ?? ''`,
      );
      expect(searchValue).toBe("");
    } finally {
      await session.close();
    }
  }, 60_000);

  it("clears pending Shortlist focus if the user leaves Shortlist before hydration finishes", async () => {
    const session = await mountScenario({
      links: [
        {
          id: 5,
          relationship_type: "companion",
          note: "",
          source: {
            book_type: "read",
            read_id: 401,
            candidate_id: null,
            title: "The Fifth Season",
            status: "read",
          },
          target: {
            book_type: "candidate",
            read_id: null,
            candidate_id: 999,
            title: "Missing Shortlist Book",
            status: "saved",
          },
        },
      ],
      shortlistBooksResponse: [
        { id: 201, title: "Record of a Spaceborn Few", status: "saved" },
      ],
      deferSavedHydration: true,
    });

    try {
      await session.openDetails(401);
      await waitForExpr(
        session,
        `Boolean(document.querySelector('[data-book-relationship-nav="5"]'))`,
      );
      await session.evaluate(
        `document.querySelector('[data-book-relationship-nav="5"]').click()`,
      );
      await waitForExpr(
        session,
        `window.__shortlistFocusTest.hasPendingSavedOverview()`,
      );

      // Leave Shortlist for Discover before hydration completes
      await session.evaluate(`(() => {
        const navButtons = Array.from(document.querySelectorAll('nav[aria-label="Primary navigation"] button'));
        const discoverBtn = navButtons.find((btn) => btn.textContent?.includes('Discover'));
        if (!discoverBtn) throw new Error('Missing Discover nav button');
        discoverBtn.click();
      })()`);
      await session.evaluate(`window.__shortlistFocusTest.resolveSavedOverview()`);

      // Navigate back to Shortlist and let hydration finish
      await session.evaluate(`(() => {
        const navButtons = Array.from(document.querySelectorAll('nav[aria-label="Primary navigation"] button'));
        const shortlistBtn = navButtons.find((btn) => btn.textContent?.includes('Shortlist'));
        if (!shortlistBtn) throw new Error('Missing Shortlist nav button');
        shortlistBtn.click();
      })()`);
      await waitForExpr(
        session,
        `window.__shortlistFocusTest.hasPendingSavedOverview()`,
      );
      await session.evaluate(`window.__shortlistFocusTest.resolveSavedOverview()`);
      await waitForExpr(
        session,
        `Boolean(document.querySelector('article[data-book-card="201"]'))`,
      );
      await new Promise((r) => setTimeout(r, 100));

      const searchValue = await session.evaluate<string>(
        `document.querySelector('input[aria-label="Search shortlist"]')?.value ?? ''`,
      );
      expect(searchValue).toBe("");
    } finally {
      await session.close();
    }
  }, 60_000);
});
