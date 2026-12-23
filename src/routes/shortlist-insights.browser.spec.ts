import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Shortlist insights panel and staleness filter pills in Chromium", () => {
  let session: CdpBrowserSession;

  async function waitForCondition(expression: string, label: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + 6000;
      while (Date.now() < deadline) {
        if (${expression}) return true;
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      return Boolean(${expression});
    })()`);
    expect(ok, `Timed out waiting for: ${label}`).toBe(true);
  }

  const DAY_MS = 86_400_000;
  const isoDaysAgo = (days: number) =>
    new Date(Date.now() - days * DAY_MS).toISOString();

  const savedBooks = [
    {
      id: 701,
      title: "Recent Print Short",
      author: "Author One",
      synopsis: "A brisk recent mystery.",
      cover_url: "",
      source_url: "https://books.example/saved/701",
      source_id: 7,
      source_name: "Demo Feed",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2025-04-01",
      published_kind: "published",
      page_count: 220,
      genres: ["Mystery", "Thriller"],
      series_label: null,
      score: 94,
      metadata_confidence: 0.95,
      explanation: ["Saved for later"],
      reason: "Saved for later",
      status: "saved",
      owned: true,
      book_format: "print",
      moods: ["tense", "mysterious"],
      pace: "fast",
      saved_at: isoDaysAgo(10),
      recommendation_run_id: "",
    },
    {
      id: 702,
      title: "Quarter Ebook Medium",
      author: "Author Two",
      synopsis: "A reflective speculative novel.",
      cover_url: "",
      source_url: "https://books.example/saved/702",
      source_id: 7,
      source_name: "Demo Feed",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2024-09-01",
      published_kind: "published",
      page_count: 380,
      genres: ["Sci-Fi"],
      series_label: null,
      score: 91,
      metadata_confidence: 0.95,
      explanation: ["Saved for later"],
      reason: "Saved for later",
      status: "saved",
      owned: false,
      book_format: "ebook",
      moods: ["reflective"],
      pace: "medium",
      saved_at: isoDaysAgo(90),
      recommendation_run_id: "",
    },
    {
      id: 703,
      title: "Stale Owned Audio Short",
      author: "Author Three",
      synopsis: "A short owned audiobook waiting over six months.",
      cover_url: "",
      source_url: "https://books.example/saved/703",
      source_id: 7,
      source_name: "Demo Feed",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2024-02-01",
      published_kind: "published",
      page_count: 250,
      audio_minutes: 480,
      genres: ["Mystery", "Sci-Fi"],
      series_label: null,
      score: 89,
      metadata_confidence: 0.95,
      explanation: ["Saved for later"],
      reason: "Saved for later",
      status: "saved",
      owned: true,
      book_format: "audiobook",
      moods: ["mysterious", "dark"],
      pace: "medium",
      saved_at: isoDaysAgo(210),
      recommendation_run_id: "",
    },
    {
      id: 704,
      title: "Year Old Long Fantasy",
      author: "Author Four",
      synopsis: "An epic fantasy waiting more than a year.",
      cover_url: "",
      source_url: "https://books.example/saved/704",
      source_id: 7,
      source_name: "Demo Feed",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2023-05-01",
      published_kind: "published",
      page_count: 620,
      genres: ["Fantasy"],
      series_label: null,
      score: 86,
      metadata_confidence: 0.95,
      explanation: ["Saved for later"],
      reason: "Saved for later",
      status: "saved",
      owned: false,
      book_format: null,
      moods: ["dark"],
      pace: "slow",
      saved_at: isoDaysAgo(420),
      recommendation_run_id: "",
    },
    {
      id: 705,
      title: "Undated Backlog Mystery",
      author: "Author Five",
      synopsis: "A book with no saved_at timestamp or page count.",
      cover_url: "",
      source_url: "https://books.example/saved/705",
      source_id: 7,
      source_name: "Demo Feed",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2023-11-01",
      published_kind: "published",
      page_count: null,
      genres: ["Mystery"],
      series_label: null,
      score: 83,
      metadata_confidence: 0.95,
      explanation: ["Saved for later"],
      reason: "Saved for later",
      status: "saved",
      owned: true,
      book_format: "audiobook",
      moods: ["mysterious"],
      pace: "fast",
      saved_at: null,
      recommendation_run_id: "",
    },
  ];

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_shortlist_insights_entry.svelte.ts",
      files: {
        "src/routes/__virtual_shortlist_insights_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const savedBooks = ${JSON.stringify(savedBooks)};

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-shortlist-insights-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: savedBooks,
            recommendations_has_more: false,
            recommendation_genres: ["Mystery", "Sci-Fi", "Fantasy", "Thriller"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: savedBooks.length,
            candidateCount: savedBooks.length,
            acceptedCandidateCount: savedBooks.length,
            priorDecisionCount: 0,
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
            sources: [],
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
          });

          let mounted: ReturnType<typeof mount> | null = null;

          (window as unknown as Record<string, unknown>).__mountReader = () => {
            if (mounted) {
              unmount(mounted);
              mounted = null;
            }
            const target = document.getElementById("app")!;
            target.innerHTML = "";
            const mountUrl = "http://bookward.test/?view=saved";
            window.history.replaceState({}, "", mountUrl);
            setHarnessPage({
              url: new URL(mountUrl),
              status: 200,
              error: null,
              form: null,
            });
            mounted = mount(ReaderPage, {
              target,
              props: {
                data: buildReaderData(),
                form: null,
              },
            });
            flushSync();
          };
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          const url = req.url;
          if (url.pathname === "/api/recommendations") {
            return {
              status: 200,
              headers: { "x-bookward-has-more": "false" },
              body: JSON.stringify({
                items: savedBooks,
                has_more: false,
                semantic_search: {
                  requested_mode: "semantic",
                  effective_mode: "semantic",
                  status: "active",
                },
              }),
            };
          }
          return null;
        },
      },
    );

    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function mountFresh() {
    await session.evaluate("window.__mountReader()");
    await waitForCondition(
      'Boolean(document.querySelector("[data-shortlist-insights]"))',
      "Shortlist insights card rendered",
    );
  }

  async function visibleCardTitles(): Promise<string[]> {
    return session.evaluate<string[]>(`
      Array.from(document.querySelectorAll("article h2"))
        .map((el) => (el.textContent ?? "").trim())
        .filter(Boolean)
    `);
  }

  it("renders collapsed header summary and toggles owned-unread filter in place", async () => {
    await mountFresh();

    const headerSummary = await session.evaluate<string>(
      'document.querySelector("[data-shortlist-insights-summary]")?.textContent?.trim() ?? ""',
    );
    expect(headerSummary).toContain("5 saved");
    expect(headerSummary).toContain("3 owned (60%)");
    expect(headerSummary).toContain("2 waiting 6+ mo");

    // Starts collapsed
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-insights-toggle]")?.getAttribute("aria-expanded") ?? ""',
      ),
    ).toBe("false");
    expect(
      await session.evaluate<boolean>(
        'Boolean(document.querySelector("[data-shortlist-insights-body]"))',
      ),
    ).toBe(false);

    expect(await visibleCardTitles()).toHaveLength(5);

    // Click owned-unread pill in collapsed header
    await session.evaluate(
      'document.querySelector("[data-shortlist-insight-owned]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 3',
      "Owned-unread filter narrowed shortlist to 3 books",
    );

    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-insight-owned]")?.getAttribute("aria-pressed") ?? ""',
      ),
    ).toBe("true");
    // Synchronized with existing toolbar "Owned only" button
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-owned-only]")?.getAttribute("aria-pressed") ?? ""',
      ),
    ).toBe("true");

    // Click again to clear
    await session.evaluate(
      'document.querySelector("[data-shortlist-insight-owned]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 5',
      "Shortlist restored to 5 books",
    );
  });

  it("expands to show all breakdown pills, filters by saved-age buckets, combines filters, and clears cleanly", async () => {
    await mountFresh();

    // Expand insights panel
    await session.evaluate(
      'document.querySelector("[data-shortlist-insights-toggle]")?.click()',
    );
    await waitForCondition(
      'Boolean(document.querySelector("[data-shortlist-insights-body]"))',
      "Insights body expanded",
    );
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-insights-toggle]")?.getAttribute("aria-expanded") ?? ""',
      ),
    ).toBe("true");

    // Verify Unknown date bucket is visible
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-insight-age=\\"unknown\\"]")?.textContent?.trim() ?? ""',
      ),
    ).toContain("Unknown date");

    // Click 6-12 months pill
    await session.evaluate(
      'document.querySelector("[data-shortlist-insight-age=\\"6_to_12m\\"]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 1',
      "6-12 months filter narrowed to 1 book",
    );
    expect(await visibleCardTitles()).toEqual(["Stale Owned Audio Short"]);
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-active-age-bar]")?.textContent?.trim() ?? ""',
      ),
    ).toContain("6-12 months");

    // Switch directly to 1+ year bucket without losing counts
    await session.evaluate(
      'document.querySelector("[data-shortlist-insight-age=\\"over_1y\\"]")?.click()',
    );
    await waitForCondition(
      'document.querySelector("article h2")?.textContent?.trim() === "Year Old Long Fantasy"',
      "Switched directly to 1+ year bucket",
    );

    // Switch to Unknown date bucket
    await session.evaluate(
      'document.querySelector("[data-shortlist-insight-age=\\"unknown\\"]")?.click()',
    );
    await waitForCondition(
      'document.querySelector("article h2")?.textContent?.trim() === "Undated Backlog Mystery"',
      "Switched to Unknown date bucket",
    );

    // Clear age filter via active-filter bar
    await session.evaluate(
      'document.querySelector("[data-clear-shortlist-age]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 5',
      "Cleared age filter",
    );
    expect(
      await session.evaluate<boolean>(
        'Boolean(document.querySelector("[data-shortlist-active-age-bar]"))',
      ),
    ).toBe(false);

    // Combine owned + audiobook + short + 6-12 months
    await session.evaluate(`(() => {
      document.querySelector("[data-shortlist-insight-owned]")?.click();
      document.querySelector("[data-shortlist-insight-format=\\"audiobook\\"]")?.click();
      document.querySelector("[data-shortlist-insight-length=\\"short\\"]")?.click();
      document.querySelector("[data-shortlist-insight-age=\\"6_to_12m\\"]")?.click();
    })()`);
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 1 && document.querySelector("article h2")?.textContent?.trim() === "Stale Owned Audio Short"',
      "Combined composition pills narrowed to Stale Owned Audio Short",
    );

    // Click Clear filters to reset savedAgeBucket and all other filters
    await session.evaluate(
      'document.querySelector("[data-shortlist-insights-clear-filters]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 5',
      "Clear filters restored all 5 books",
    );
    expect(
      await session.evaluate<boolean>(
        'Boolean(document.querySelector("[data-shortlist-active-age-bar]"))',
      ),
    ).toBe(false);
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-owned-only]")?.getAttribute("aria-pressed") ?? ""',
      ),
    ).toBe("false");
  });

  it("filters reconciled semantic search results by saved-age bucket without errors", async () => {
    await mountFresh();

    // Activate semantic search mode and type a query
    await session.evaluate(`(() => {
      document.querySelector('[data-semantic-search-toggle]')?.click();
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      if (input instanceof HTMLInputElement) {
        input.value = "atmospheric mystery";
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    })()`);

    await waitForCondition(
      'document.querySelectorAll("article h2").length === 5',
      "Semantic search results loaded",
    );

    // Expand insights and filter to 1+ year while semantic search is active
    await session.evaluate(
      'document.querySelector("[data-shortlist-insights-toggle]")?.click()',
    );
    await waitForCondition(
      'Boolean(document.querySelector("[data-shortlist-insight-age=\\"over_1y\\"]"))',
      "Expanded insights while semantic search active",
    );
    await session.evaluate(
      'document.querySelector("[data-shortlist-insight-age=\\"over_1y\\"]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 1 && document.querySelector("article h2")?.textContent?.trim() === "Year Old Long Fantasy"',
      "Saved-age pill filtered reconciled semantic results",
    );
  });

  it("adjusts local reading/audio speeds, persists to localStorage, filters by time budget, and sorts by quickest finish", async () => {
    await session.evaluate('localStorage.removeItem("bookward-reading-speed-v1")');
    await mountFresh();

    // Expand insights panel
    await session.evaluate(
      'document.querySelector("[data-shortlist-insights-toggle]")?.click()',
    );
    await waitForCondition(
      'Boolean(document.querySelector("[data-shortlist-speed-controls]"))',
      "Speed controls visible inside expanded shortlist insights",
    );

    // Default audio total: 480m = 8h at 1x
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-audio-totals]")?.textContent?.trim() ?? ""',
      ),
    ).toContain("8h at 1x");

    // Change reading speed to 60 p/hr and audio speed to 2.0x
    await session.evaluate(`(() => {
      const pagesInput = document.querySelector('[data-shortlist-pages-per-hour]');
      if (pagesInput instanceof HTMLInputElement) {
        pagesInput.value = '60';
        pagesInput.dispatchEvent(new Event('input', { bubbles: true }));
        pagesInput.dispatchEvent(new Event('change', { bubbles: true }));
      }
      const audioSelect = document.querySelector('[data-shortlist-audio-speed]');
      if (audioSelect instanceof HTMLSelectElement) {
        audioSelect.value = '2';
        audioSelect.dispatchEvent(new Event('change', { bubbles: true }));
      }
    })()`);

    // Audio total now shows 8h at 1x · 4h at 2.0x
    await waitForCondition(
      '(document.querySelector("[data-shortlist-audio-totals]")?.textContent ?? "").includes("4h at 2.0x")',
      "Playback-adjusted audio hours updated to 4h at 2.0x",
    );
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-audio-totals]")?.textContent?.trim() ?? ""',
      ),
    ).toContain("8h at 1x");

    // Verify localStorage persistence
    const storedRaw = await session.evaluate<string>(
      'localStorage.getItem("bookward-reading-speed-v1") ?? ""',
    );
    expect(JSON.parse(storedRaw)).toEqual({
      pagesPerHour: 60,
      audioPlaybackSpeed: 2,
    });

    // Click Under 4h time-budget chip:
    // At 60 p/hr & 2.0x: Recent Print Short (220p = 220m = 3h 40m -> under_4h),
    // Stale Owned Audio Short (480m / 2 = 240m = 4h -> 4_to_8h)
    await session.evaluate(
      'document.querySelector("[data-shortlist-insight-time-budget=\\"under_4h\\"]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 1',
      "Under 4h time-budget chip narrowed shortlist to 1 book",
    );
    expect(await visibleCardTitles()).toEqual(["Recent Print Short"]);
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-active-time-budget-bar]")?.textContent?.trim() ?? ""',
      ),
    ).toContain("Under 4h");

    // Clear time-budget filter
    await session.evaluate(
      'document.querySelector("[data-clear-shortlist-time-budget]")?.click()',
    );
    await waitForCondition(
      'document.querySelectorAll("article h2").length === 5',
      "Cleared time-budget filter restored all 5 books",
    );

    // Sort by Quickest finish:
    // At 60 p/hr & 2.0x:
    // 701 Recent Print Short: 220m
    // 703 Stale Owned Audio Short: 240m
    // 702 Quarter Ebook Medium: 380m
    // 704 Year Old Long Fantasy: 620m
    // 705 Undated Backlog Mystery: null (last)
    await session.evaluate(`(() => {
      const selects = [...document.querySelectorAll('select')];
      const sortSelect = selects.find((el) => el.querySelector('option[value="quickest_finish"]'));
      if (sortSelect instanceof HTMLSelectElement) {
        sortSelect.value = 'quickest_finish';
        sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
      }
    })()`);
    await waitForCondition(
      'document.querySelectorAll("article h2")[1]?.textContent?.trim() === "Stale Owned Audio Short"',
      "Shortlist sorted by quickest finish using saved speed preferences",
    );
    expect(await visibleCardTitles()).toEqual([
      "Recent Print Short",
      "Stale Owned Audio Short",
      "Quarter Ebook Medium",
      "Year Old Long Fantasy",
      "Undated Backlog Mystery",
    ]);

    // Remount fresh (simulating page reload) and verify localStorage speeds persist
    await mountFresh();
    await session.evaluate(
      'document.querySelector("[data-shortlist-insights-toggle]")?.click()',
    );
    await waitForCondition(
      'Boolean(document.querySelector("[data-shortlist-pages-per-hour]"))',
      "Re-expanded insights after reload",
    );
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-pages-per-hour]")?.value ?? ""',
      ),
    ).toBe("60");
    expect(
      await session.evaluate<string>(
        'document.querySelector("[data-shortlist-audio-speed]")?.value ?? ""',
      ),
    ).toBe("2");

    await session.evaluate('localStorage.removeItem("bookward-reading-speed-v1")');
  });
});
