import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("+page.svelte Open Library availability in Book Details in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_openlibrary_availability_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_openlibrary_availability_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          window.history.replaceState({}, "", "http://bookward.test/?view=discover");
          page.url = new URL("http://bookward.test/?view=discover");
          page.shallow = null;

          const discoverBooks = [
            {
              id: 101,
              title: "Piranesi",
              author: "Susanna Clarke",
              synopsis: "A house of endless halls and tides.",
              cover_url: "",
              source_url: "https://books.example/101",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2020-09-15",
              published_kind: "published",
              genres: ["Fantasy"],
              series_label: null,
              score: 96,
              metadata_confidence: 0.95,
              explanation: ["Matched reader taste"],
              reason: "Matched reader taste",
              status: "recommended",
              isbn13: "9780143127741",
              isbn10: "0143127748",
              recommendation_run_id: "run-ol-1",
            },
            {
              id: 102,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              synopsis: "An envoy visits a winter planet.",
              cover_url: "",
              source_url: "https://books.example/102",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "1969-03-01",
              published_kind: "published",
              genres: ["Science Fiction"],
              series_label: null,
              score: 92,
              metadata_confidence: 0.94,
              explanation: ["Matched reader taste"],
              reason: "Matched reader taste",
              status: "recommended",
              isbn13: "9780385547345",
              isbn10: null,
              recommendation_run_id: "run-ol-1",
            },
            {
              id: 103,
              title: "Unindexed Manuscript",
              author: "Unknown Author",
              synopsis: "A book with no ISBN metadata.",
              cover_url: "",
              source_url: "",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2024-01-01",
              published_kind: "published",
              genres: ["Mystery"],
              series_label: null,
              score: 84,
              metadata_confidence: 0.85,
              explanation: ["Matched reader taste"],
              reason: "Matched reader taste",
              status: "recommended",
              isbn13: null,
              isbn10: null,
              recommendation_run_id: "run-ol-1",
            },
          ];

          const shortlistBooks = [
            {
              id: 201,
              title: "Saved Classic",
              author: "Mary Shelley",
              synopsis: "A shortlisted public domain classic.",
              cover_url: "",
              source_url: "https://books.example/201",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "1818-01-01",
              published_kind: "published",
              genres: ["Classics"],
              series_label: null,
              score: 94,
              metadata_confidence: 0.96,
              explanation: ["Matched reader taste"],
              reason: "Matched reader taste",
              status: "saved",
              isbn13: "9780593356159",
              isbn10: null,
            },
          ];

          const availability: Record<string, [string, string]> = {
            "9780143127741": ["free_to_read", "https://openlibrary.org/books/OL1M/Piranesi"],
            "9780385547345": ["borrowable", "https://archive.org/details/lefthandofdarkness"],
          };
          const availabilityRequests: string[] = [];
          const releases: Record<string, () => void> = {};
          const originalFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const urlStr = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(urlStr, window.location.origin);
            if (parsed.pathname === "/api/books/openlibrary-availability") {
              availabilityRequests.push(parsed.search);
              const isbn = parsed.searchParams.get("isbn") ?? "";
              await new Promise<void>((resolve) => { releases[isbn] = resolve; });
              const [status, item_url] = availability[isbn];
              return new Response(
                JSON.stringify({
                  items: { [isbn]: { isbn, status, label: "", item_url } },
                  truncated: false,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (parsed.pathname === "/api/overview") {
              const view = parsed.searchParams.get("view") ?? "discover";
              return new Response(
                JSON.stringify({
                  recommendation_run_id: view === "discover" ? "run-ol-1" : "",
                  recommendations: view === "discover" ? discoverBooks : [],
                  saved: view === "saved" ? shortlistBooks : [],
                  decisions: [],
                  recommendations_has_more: false,
                  decisions_has_more: false,
                  recommendation_genres: ["Fantasy", "Science Fiction", "Mystery"],
                  decision_genres: [],
                  read_count: 4,
                  shortlist_count: shortlistBooks.length,
                  candidate_count: 4,
                  accepted_candidate_count: 4,
                  prior_decision_count: 1,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return originalFetch(input, init);
          };

          const root = document.createElement("div");
          document.body.appendChild(root);
          mount(ReaderPage, {
            target: root,
            props: {
              data: {
                user: {
                  id: 1,
                  username: "reader",
                  display_name: "Reader",
                  role: "admin",
                  profile_id: "profile-alpha",
                  must_change_password: false,
                  auth_methods: ["password"],
                },
                restoreFenced: false,
                restoreFenceDetail: "",
                recommendation_run_id: "run-ol-1",
                books: [...discoverBooks, ...shortlistBooks],
                recommendations_has_more: false,
                recommendation_genres: ["Fantasy", "Science Fiction", "Mystery"],
                decisions: [],
                decisions_has_more: false,
                decision_genres: [],
                history: [],
                readCount: 4,
                shortlistCount: shortlistBooks.length,
                candidateCount: 4,
                acceptedCandidateCount: 4,
                priorDecisionCount: 1,
                preparation: { active: false, scanning: false, scoring: false },
                hydrated: {
                  discover: true,
                  saved: true,
                  decisions: false,
                  history: false,
                },
                backupStatus: null,
                catalogQuality: null,
                digestReview: { requested: false, ids: [], books: [] },
                sources: [{ id: 1, name: "Curated", url: "https://books.example/feed", enabled: true }],
                profile: {
                  goodreads_url: "",
                  goodreads_rss_last_sync_at: "",
                  goodreads_rss_last_status: "",
                  goodreads_rss_last_attempt_at: "",
                  goodreads_rss_last_error: "",
                  default_source_id: 1,
                  default_source_enabled: 1,
                  librar_url: "",
                  librar_connected: 0,
                  embedding_backend: "local",
                  embedding_model: "hashing-768",
                  embedding_url: "",
                  embedding_api_key_set: false,
                  nyt_api_key_set: false,
                  google_books_api_key_set: false,
                  librarr_url: "",
                  librarr_api_key_set: false,
                  librarr_media_type: "ebook",
                  source_sync_interval_hours: 24,
                  external_link_templates: [
                    {
                      id: "open-library",
                      label: "Open Library",
                      url_template: "https://openlibrary.org/search?q={query}",
                      enabled: true,
                    },
                    {
                      id: "worldcat",
                      label: "WorldCat",
                      url_template: "https://search.worldcat.org/search?q={query}",
                      enabled: true,
                    },
                  ],
                  digest: {
                    enabled: false,
                    channels: [],
                    day: 1,
                    time: "08:00",
                    timezone: "UTC",
                    minimum_score: 75,
                    maximum_books: 5,
                    only_new: true,
                    app_url: "http://bookward.test",
                    discord_webhook_set: false,
                    email_to: "",
                    email_from: "",
                    smtp_host: "",
                    smtp_port: 587,
                  },
                },
                readingChallenges: [],
                readingChallengeShortlistBooks: [],
                customLists: [],
              },
              form: null,
            } as never,
          });
          flushSync();
          (window as unknown as Record<string, unknown>).__olHarness = {
            availabilityRequests,
            release: (isbn: string) => releases[isbn](),
          };
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  // Shared by the steps below, which run in order on one page.
  const helpers = `
    const pause = (ms = 300) => new Promise((r) => setTimeout(r, ms));
    const until = async (check) => {
      const deadline = Date.now() + 5000;
      while (!check()) {
        if (Date.now() > deadline) throw new Error("Timed out: " + check);
        await pause(20);
      }
    };
    const harness = window.__olHarness;
    const card = (id) => document.querySelector('[data-book-card="' + id + '"]');
    const open = async (id) => {
      await until(() => card(id));
      card(id).querySelector('[data-card-action="details"]').click();
      await until(() => document.querySelector('[data-book-details="' + id + '"]'));
      await pause();
    };
    const close = async () => {
      document.querySelector('[data-book-details-close]').click();
      await until(() => !document.querySelector('[data-book-details]'));
    };
    const links = () => [...document.querySelectorAll('a[href*="openlibrary.org/books"], a[href*="archive.org"]')]
      .map((a) => [a.getAttribute("aria-label"), a.getAttribute("href"), a.target, a.rel]);
  `;
  const piranesi = [
    "Free to read: Piranesi",
    "https://openlibrary.org/books/OL1M/Piranesi",
    "_blank",
    "noreferrer",
  ];

  it("sends no lookup while browsing Discover or Shortlist", async () => {
    const requests = await session.evaluate<string[]>(`
      (async () => {
        ${helpers}
        await until(() => card(101));
        await pause();
        [...document.querySelectorAll('nav[aria-label="Primary navigation"] button')]
          .find((button) => button.textContent.includes("Shortlist")).click();
        await until(() => card(201));
        await pause();
        [...document.querySelectorAll('nav[aria-label="Primary navigation"] button')]
          .find((button) => button.textContent.includes("Discover")).click();
        await until(() => card(101));
        await pause();
        return harness.availabilityRequests;
      })()
    `);
    expect(requests).toEqual([]);
  });

  it("looks up only the open book and never shows a late answer on another", async () => {
    const result = await session.evaluate<{
      opened: string[];
      otherBook: string[][];
      otherBookAnswered: string[][];
      reopened: string[][];
      requests: string[];
    }>(`
      (async () => {
        ${helpers}
        await open(101);
        const opened = [...harness.availabilityRequests];
        await close();
        await open(102);
        harness.release("9780143127741");
        await pause();
        const otherBook = links();
        harness.release("9780385547345");
        await until(() => links().length > 0);
        const otherBookAnswered = links();
        await close();
        await open(101);
        const reopened = links();
        await close();
        await open(103);
        return { opened, otherBook, otherBookAnswered, reopened, requests: harness.availabilityRequests };
      })()
    `);

    expect(result.opened).toEqual(["?isbn=9780143127741"]);
    expect(result.otherBook).toEqual([]);
    expect(result.otherBookAnswered).toEqual([
      [
        "Borrow on Open Library: The Left Hand of Darkness",
        "https://archive.org/details/lefthandofdarkness",
        "_blank",
        "noreferrer",
      ],
    ]);
    expect(result.reopened).toEqual([piranesi]);
    // Reopening reuses the answer, and a book without an ISBN asks nothing.
    expect(result.requests).toEqual(["?isbn=9780143127741", "?isbn=9780385547345"]);
  });
});
