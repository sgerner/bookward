import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Shortlist time filters and saved views panel in Chromium", () => {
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
      status: "imported",
      librarr_problem: {
        status: "missing",
        reason: "Still downloading after 24 hours.",
        media_type: "audiobook",
      },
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
      entryFile: "src/routes/__virtual_shortlist_time_filters_entry.svelte.ts",
      files: {
        "src/routes/__virtual_shortlist_time_filters_entry.svelte.ts": `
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
              profile_id: "profile-shortlist-time-1",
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
              librar_connected: 1,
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
    await session.evaluate("localStorage.clear(); window.__mountReader()");
    await waitForTitles(savedBooks.map((book) => book.title));
  }

  async function waitForTitles(titles: string[]) {
    await waitForCondition(
      `JSON.stringify([...document.querySelectorAll("article h2")].map((el) => el.textContent.trim()).sort()) === ${JSON.stringify(JSON.stringify([...titles].sort()))}`,
      `shortlist showing ${titles.join(", ")}`,
    );
  }

  async function click(selector: string) {
    await waitForCondition(
      `Boolean(document.querySelector('${selector}'))`,
      selector,
    );
    await session.evaluate(`document.querySelector('${selector}').click()`);
  }

  async function change(selector: string, value: string) {
    await waitForCondition(
      `Boolean(document.querySelector('${selector}'))`,
      selector,
    );
    await session.evaluate(`(() => {
      const field = document.querySelector('${selector}');
      field.value = '${value}';
      field.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
  }

  async function addFilter(id: string) {
    await click("[data-shortlist-filter-menu]");
    await click(`[data-shortlist-filter-option="${id}"]`);
  }

  const allTitles = savedBooks.map((book) => book.title);

  it("puts a book Librarr could not deliver first and offers another search", async () => {
    await mountFresh();
    const card = await session.evaluate<{
      title: string;
      badge: string;
      reason: string;
      action: string;
      label: string;
      otherAction: string;
    }>(`(() => {
      const [first, second] = document.querySelectorAll("article");
      const action = first.querySelector('[data-card-action="librarr"]');
      return {
        title: first.querySelector("h2").textContent.trim(),
        badge: first.querySelector("[data-librarr-problem-badge]")?.textContent.trim(),
        reason: first.querySelector("[data-librarr-problem-reason]")?.textContent.trim(),
        action: action.textContent.trim(),
        label: action.getAttribute("aria-label"),
        otherAction: second.querySelector('[data-card-action="librarr"]').textContent.trim(),
      };
    })()`);
    expect(card).toEqual({
      title: "Undated Backlog Mystery",
      badge: "Audiobook hasn't arrived",
      reason: "Still downloading after 24 hours.",
      action: "Search again",
      label: "Search again: Undated Backlog Mystery by Author Five",
      otherAction: "Find",
    });
  });

  it("leaves a custom order as the reader arranged it", async () => {
    await mountFresh();
    await session.evaluate(`(() => {
      const label = [...document.querySelectorAll("label")].find((el) =>
        el.textContent.includes("Sort by for shortlist"));
      const select = label.control ?? label.querySelector("select");
      select.value = "custom";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForCondition(
      'document.querySelector("[data-shortlist-reorder-bar]") !== null',
      "custom order controls",
    );
    const positions = await session.evaluate<string[]>(
      `[...document.querySelectorAll("[data-shortlist-position-input]")].map((el) => el.value)`,
    );
    expect(positions).toEqual(savedBooks.map((_, index) => `#${index + 1}`));
  });

  it("filters by time on the shortlist and clears when the filter is hidden", async () => {
    await mountFresh();
    await addFilter("waiting");

    await change("[data-shortlist-waiting-filter]", "6_to_12m");
    await waitForTitles(["Stale Owned Audio Short"]);
    await change("[data-shortlist-waiting-filter]", "unknown");
    await waitForTitles(["Undated Backlog Mystery"]);

    await click("[data-shortlist-clear-filters]");
    await waitForTitles(allTitles);

    await change("[data-shortlist-waiting-filter]", "over_1y");
    await waitForTitles(["Year Old Long Fantasy"]);
    await click('[data-shortlist-filter-option="waiting"]');
    await waitForTitles(allTitles);
    await waitForCondition(
      'document.querySelector("[data-shortlist-waiting-filter]") === null',
      "waiting filter hidden",
    );
  });

  it("filters semantic search results by time on the shortlist", async () => {
    await mountFresh();
    await session.evaluate(`(() => {
      document.querySelector('[data-semantic-search-toggle]').click();
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      input.value = "atmospheric mystery";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForTitles(allTitles);
    await addFilter("waiting");
    await change("[data-shortlist-waiting-filter]", "over_1y");
    await waitForTitles(["Year Old Long Fantasy"]);
  });

  it("filters by time to finish using the reader's saved speeds", async () => {
    await mountFresh();
    await addFilter("finish");

    // At 60 pages an hour and 2x audio, 220 pages takes 3h 40m and the
    // 480-minute audiobook takes exactly 4h.
    await change("[data-shortlist-pages-per-hour]", "60");
    await change("[data-shortlist-audio-speed]", "2");
    await change("[data-shortlist-finish-filter]", "under_4h");
    await waitForTitles(["Recent Print Short"]);

    // An emptied field goes back to the saved speed.
    await change("[data-shortlist-pages-per-hour]", "");
    const speeds = `[
      document.querySelector("[data-shortlist-pages-per-hour]")?.value,
      document.querySelector("[data-shortlist-audio-speed]")?.value,
    ].join()`;
    expect(await session.evaluate<string>(speeds)).toBe("60,2");
    expect(
      JSON.parse(
        await session.evaluate<string>(
          'localStorage.getItem("bookward-reading-speed-v1:profile-shortlist-time-1")',
        ),
      ),
    ).toEqual({ pagesPerHour: 60, audioPlaybackSpeed: 2 });

    // The filter and speeds come back after a reload; the selection does not.
    await session.evaluate("window.__mountReader()");
    await waitForTitles(allTitles);
    await waitForCondition(`${speeds} === "60,2"`, "saved speeds restored");
  });

  it("keeps saved views behind a button", async () => {
    await mountFresh();
    const toggle = "[data-shortlist-panel-toggle=views]";
    const expanded = () =>
      session.evaluate<string>(
        `document.querySelector("${toggle}").getAttribute("aria-expanded")`,
      );
    expect(
      await session.evaluate<boolean>(
        'document.querySelector("[data-saved-views-bar]") === null',
      ),
    ).toBe(true);
    expect(await expanded()).toBe("false");

    await click(toggle);
    await waitForCondition(
      'Boolean(document.querySelector("#shortlist-panel-views [data-open-save-view-btn]"))',
      "saved views panel open",
    );
    expect(await expanded()).toBe("true");

    await click(toggle);
    await waitForCondition(
      'document.querySelector("[data-saved-views-bar]") === null',
      "saved views panel closed",
    );
  });

  it("opens Lists, Saved views and Print & export in the same place, one at a time", async () => {
    await mountFresh();
    const tops: number[] = [];
    for (const panel of ["lists", "views", "export"]) {
      await click(`[data-shortlist-panel-toggle=${panel}]`);
      await waitForCondition(
        `Array.from(document.querySelectorAll('[id^="shortlist-panel-"]')).map((el) => el.id).join() === "shortlist-panel-${panel}"`,
        `only the ${panel} panel open`,
      );
      expect(
        await session.evaluate<string[]>(
          `Array.from(document.querySelectorAll('[data-shortlist-panel-toggle][aria-expanded="true"]')).map((el) => el.getAttribute("data-shortlist-panel-toggle"))`,
        ),
      ).toEqual([panel]);
      tops.push(
        await session.evaluate<number>(
          `Math.round(document.getElementById("shortlist-panel-${panel}").getBoundingClientRect().top + window.scrollY)`,
        ),
      );
    }
    expect(new Set(tops).size).toBe(1);

    await click("[data-shortlist-panel-toggle=export]");
    await waitForCondition(
      `document.querySelector('[id^="shortlist-panel-"]') === null`,
      "all panels closed",
    );
  });
});
