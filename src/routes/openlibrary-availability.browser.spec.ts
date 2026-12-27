import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("+page.svelte Open Library Read API badges and links in Chromium", () => {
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

          const availabilityRequests: string[] = [];
          let releaseAvailability = () => {};
          const availabilityGate = new Promise<void>((resolve) => {
            releaseAvailability = resolve;
          });
          const originalFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const urlStr = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(urlStr, window.location.origin);
            if (parsed.pathname === "/api/books/openlibrary-availability") {
              availabilityRequests.push(parsed.pathname + parsed.search);
              await availabilityGate;
              return new Response(
                JSON.stringify({
                  items: {
                    "9780143127741": {
                      isbn: "9780143127741",
                      status: "free_to_read",
                      label: "Free to read",
                      item_url: "https://openlibrary.org/books/OL1M/Piranesi",
                      cached: false,
                    },
                    "9780385547345": {
                      isbn: "9780385547345",
                      status: "borrowable",
                      label: "Borrow on Open Library",
                      item_url: "https://archive.org/details/lefthandofdarkness",
                      cached: true,
                    },
                    "9780593356159": {
                      isbn: "9780593356159",
                      status: "free_to_read",
                      label: "Free to read",
                      item_url: "https://archive.org/details/frankenstein",
                      cached: true,
                    },
                  },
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
                books: discoverBooks,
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
                  saved: false,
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
            releaseAvailability: () => releaseAvailability(),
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

  it("does not ask again for ISBNs still being looked up", async () => {
    const requestCount = await session.evaluate<number>(`
      (async () => {
        const pause = (ms) => new Promise((r) => setTimeout(r, ms));
        while (window.__olHarness.availabilityRequests.length === 0) await pause(20);
        // Opening a book moves its ISBN to the front of the lookup list.
        document.querySelector('[data-book-card="102"] [data-card-action="details"]').click();
        await pause(300);
        document.querySelector('[role="dialog"] button[aria-label^="Close"]').click();
        await pause(300);
        const count = window.__olHarness.availabilityRequests.length;
        window.__olHarness.releaseAvailability();
        return count;
      })()
    `);
    expect(requestCount).toBe(1);
  });

  it("renders Free to read and Borrow on Open Library badges on Discover cards and Book Details modal", async () => {
    const cardState = await session.evaluate<{
      freeBadge: { text: string; href: string; target: string; rel: string } | null;
      borrowBadge: { text: string; href: string; target: string; rel: string } | null;
      thirdCardBadges: number;
      requests: string[];
    }>(`
      (async () => {
        const deadline = Date.now() + 5000;
        while (Date.now() < deadline) {
          if (document.querySelector('[data-openlibrary-availability-badge="free_to_read"]')) break;
          await new Promise((r) => setTimeout(r, 30));
        }
        const freeEl = document.querySelector('[data-openlibrary-availability-badge="free_to_read"]');
        const borrowEl = document.querySelector('[data-openlibrary-availability-badge="borrowable"]');
        const thirdCard = document.querySelector('[data-book-card="103"]');
        return {
          freeBadge: freeEl ? {
            text: (freeEl.textContent || '').trim(),
            href: freeEl.getAttribute('href') || '',
            target: freeEl.getAttribute('target') || '',
            rel: freeEl.getAttribute('rel') || '',
          } : null,
          borrowBadge: borrowEl ? {
            text: (borrowEl.textContent || '').trim(),
            href: borrowEl.getAttribute('href') || '',
            target: borrowEl.getAttribute('target') || '',
            rel: borrowEl.getAttribute('rel') || '',
          } : null,
          thirdCardBadges: thirdCard ? thirdCard.querySelectorAll('[data-openlibrary-availability-badge]').length : -1,
          requests: window.__olHarness.availabilityRequests,
        };
      })()
    `);

    expect(cardState.requests.length).toBe(1);
    expect(cardState.requests[0]).toContain("9780143127741");
    expect(cardState.requests[0]).toContain("9780385547345");
    expect(cardState.freeBadge).toEqual({
      text: "Free to read",
      href: "https://openlibrary.org/books/OL1M/Piranesi",
      target: "_blank",
      rel: "noreferrer",
    });
    expect(cardState.borrowBadge).toEqual({
      text: "Borrow on Open Library",
      href: "https://archive.org/details/lefthandofdarkness",
      target: "_blank",
      rel: "noreferrer",
    });
    expect(cardState.thirdCardBadges).toBe(0);

    // Open Book Details modal for Piranesi and verify direct link beside ExternalLookupControl
    const detailState = await session.evaluate<{
      detailLink: { text: string; href: string; target: string; rel: string } | null;
      hasExternalLookup: boolean;
    }>(`
      (async () => {
        const detailsBtn = document.querySelector('[data-book-card="101"] [data-card-action="details"]');
        detailsBtn?.click();
        const deadline = Date.now() + 5000;
        while (Date.now() < deadline) {
          if (document.querySelector('[data-openlibrary-availability-detail-link="free_to_read"]')) break;
          await new Promise((r) => setTimeout(r, 30));
        }
        const link = document.querySelector('[data-openlibrary-availability-detail-link="free_to_read"]');
        const lookupBtn = document.querySelector('[aria-controls="external-lookup-panel-discover-101"]');
        return {
          detailLink: link ? {
            text: (link.textContent || '').trim(),
            href: link.getAttribute('href') || '',
            target: link.getAttribute('target') || '',
            rel: link.getAttribute('rel') || '',
          } : null,
          hasExternalLookup: Boolean(lookupBtn),
        };
      })()
    `);

    expect(detailState.detailLink).toEqual({
      text: "Free to read",
      href: "https://openlibrary.org/books/OL1M/Piranesi",
      target: "_blank",
      rel: "noreferrer",
    });
    expect(detailState.hasExternalLookup).toBe(true);
  });
});
