import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("openStartedSeriesInView clears incompatible Discover and Shortlist filters", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_started_series_nav_entry.svelte.ts",
      files: {
        "src/routes/__virtual_started_series_nav_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { goto } from "$app/navigation";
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
            history: historyItems,
            readCount: 2,
            shortlistCount: 1,
            candidateCount: 2,
            acceptedCandidateCount: 2,
            priorDecisionCount: 2,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: true,
              decisions: true,
              history: true,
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

          const win = window as unknown as Record<string, unknown>;
          win.__recommendationQueries = [] as string[];
          win.__navigateTo = async (urlStr: string) => {
            await goto(urlStr, { shallow: true, replaceState: true });
            flushSync();
          };

          window.fetch = async (input) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/reading-history/started-series")) {
              return new Response(JSON.stringify({ items: startedSeriesItems }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history")) {
              return new Response(JSON.stringify({ items: historyItems }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/recommendations")) {
              (win.__recommendationQueries as string[]).push(url);
              const parsed = new URL(url, window.location.origin);
              const status = parsed.searchParams.get("status");
              const items = status === "saved" ? shortlistBooks : discoverBooks;
              return new Response(
                JSON.stringify({ items, has_more: false, recommendation_run_id: "run-nav-1" }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }
            return new Response(JSON.stringify({ items: [] }), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          const startUrl = new URL(
            "http://bookward.test/?view=discover&genre=Mystery&series_mode=standalone&source=7&length=short&author_familiarity=new_authors&similar_to_read=401",
          );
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

  it("clears stale Discover filters and applies the series search query when clicking View in Discover", async () => {
    const result = await session.evaluate<{
      heading: string;
      params: Record<string, string>;
      searchInputValue: string;
    }>(`(async () => {
      // Navigate to Reading History so Started series panel mounts while Discover filters remain in state
      await window.__navigateTo('/?view=decisions&filter=read');
      for (let i = 0; i < 60 && !document.querySelector('[data-started-series-discover="the broken earth"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const discoverBtn = document.querySelector('[data-started-series-discover="the broken earth"]');
      if (!discoverBtn) {
        throw new Error('View in Discover button not found');
      }
      discoverBtn.click();
      await new Promise((r) => setTimeout(r, 60));
      const url = new URL(window.location.href);
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      return {
        heading: document.querySelector('[data-view-heading]')?.textContent?.trim() ?? '',
        params: Object.fromEntries(url.searchParams.entries()),
        searchInputValue: searchInput ? searchInput.value : '',
      };
    })()`);

    expect(result.heading).toBe("Find your next favorite.");
    expect(result.params.q).toBe("The Broken Earth");
    expect(result.params.genre).toBeUndefined();
    expect(result.params.series_mode).toBeUndefined();
    expect(result.params.source).toBeUndefined();
    expect(result.params.length).toBeUndefined();
    expect(result.params.author_familiarity).toBeUndefined();
    expect(result.params.similar_to_read).toBeUndefined();
    expect(result.searchInputValue).toBe("The Broken Earth");
  });

  it("clears stale Shortlist filters including savedTag and applies the series search query when clicking View in Shortlist", async () => {
    const result = await session.evaluate<{
      heading: string;
      params: Record<string, string>;
      searchInputValue: string;
    }>(`(async () => {
      // Seed stale Shortlist filters in state via URL navigation
      await window.__navigateTo('/?view=saved&genre=Mystery&series_mode=standalone&length=short&author_familiarity=read_authors&tag=cozy');
      await new Promise((r) => setTimeout(r, 30));
      // Switch to Reading History and click View in Shortlist
      await window.__navigateTo('/?view=decisions&filter=read');
      for (let i = 0; i < 60 && !document.querySelector('[data-started-series-shortlist="wayfarers"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const shortlistBtn = document.querySelector('[data-started-series-shortlist="wayfarers"]');
      if (!shortlistBtn) {
        throw new Error('View in Shortlist button not found');
      }
      shortlistBtn.click();
      await new Promise((r) => setTimeout(r, 60));
      const url = new URL(window.location.href);
      const searchInput = document.querySelector('input[aria-label="Search shortlist"]');
      return {
        heading: document.querySelector('[data-view-heading]')?.textContent?.trim() ?? '',
        params: Object.fromEntries(url.searchParams.entries()),
        searchInputValue: searchInput ? searchInput.value : '',
      };
    })()`);

    expect(result.heading).toBe("Your shortlist.");
    expect(result.params.view).toBe("saved");
    expect(result.params.q).toBe("Wayfarers");
    expect(result.params.genre).toBeUndefined();
    expect(result.params.series_mode).toBeUndefined();
    expect(result.params.length).toBeUndefined();
    expect(result.params.author_familiarity).toBeUndefined();
    expect(result.params.tag).toBeUndefined();
    expect(result.searchInputValue).toBe("Wayfarers");
  });
});
