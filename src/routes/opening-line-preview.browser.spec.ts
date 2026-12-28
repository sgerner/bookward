import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("+page.svelte Opening line and Read preview in Book Details in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_opening_line_preview_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_opening_line_preview_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          window.history.replaceState({}, "", "http://bookward.test/?view=discover");
          page.url = new URL("http://bookward.test/?view=discover");
          page.shallow = null;

          const discoverBooks = [
            {
              id: 301,
              title: "Piranesi",
              author: "Susanna Clarke",
              synopsis:
                "Piranesi's house is no ordinary building: its rooms are infinite, its corridors endless, its walls are lined with thousands upon thousands of statues.",
              opening_sentence:
                "When the Moon rose in the Third Northern Hall I went to the Ninth Vestibule to witness the joining of three Tides.",
              preview_url:
                "https://books.google.com/books?id=piranesi-preview&printsec=frontcover",
              cover_url: "",
              source_url: "https://books.example/301",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2020-09-15",
              published_kind: "published",
              page_count: 272,
              genres: ["Fantasy", "Literary Fiction"],
              series_label: null,
              score: 94,
              metadata_confidence: 0.96,
              explanation: ["Atmospheric world-building"],
              reason: "Atmospheric world-building",
              status: "recommended",
              isbn13: null,
              isbn10: null,
              recommendation_run_id: "run-preview-1",
            },
            {
              id: 302,
              title: "Duplicate Opening Line Book",
              author: "Sample Author",
              synopsis: "Call me Ishmael.",
              opening_sentence: "Call me Ishmael.",
              preview_url: null,
              cover_url: "",
              source_url: "https://books.example/302",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "1851-10-18",
              published_kind: "published",
              genres: ["Classics"],
              series_label: null,
              score: 88,
              metadata_confidence: 0.9,
              explanation: ["Matched reader taste"],
              reason: "Matched reader taste",
              status: "recommended",
              isbn13: "9780142437247",
              isbn10: null,
              recommendation_run_id: "run-preview-1",
            },
            {
              id: 303,
              title: "No Sample Metadata Book",
              author: "Quiet Author",
              synopsis: "Only a synopsis with no opening line or preview.",
              opening_sentence: null,
              preview_url: null,
              cover_url: "",
              source_url: "https://books.example/303",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2024-02-01",
              published_kind: "published",
              genres: ["Fiction"],
              series_label: null,
              score: 82,
              metadata_confidence: 0.85,
              explanation: ["Matched reader taste"],
              reason: "Matched reader taste",
              status: "recommended",
              isbn13: null,
              isbn10: null,
              recommendation_run_id: "run-preview-1",
            },
          ];

          const originalFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const urlStr =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.toString()
                  : input.url;
            const parsed = new URL(urlStr, window.location.origin);
            if (parsed.pathname === "/api/books/openlibrary-availability") {
              const isbn = parsed.searchParams.get("isbn") ?? "";
              if (isbn === "9780142437247") {
                return new Response(
                  JSON.stringify({
                    items: {
                      [isbn]: {
                        isbn,
                        status: "borrowable",
                        label: "Borrow on Open Library",
                        item_url: "https://archive.org/details/mobydick-borrow",
                      },
                    },
                    truncated: false,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              return new Response(
                JSON.stringify({ items: {}, truncated: false }),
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
                recommendation_run_id: "run-preview-1",
                books: discoverBooks,
                recommendations_has_more: false,
                recommendation_genres: ["Fantasy", "Literary Fiction", "Classics", "Fiction"],
                decisions: [],
                decisions_has_more: false,
                decision_genres: [],
                history: [],
                readCount: 4,
                shortlistCount: 0,
                candidateCount: 3,
                acceptedCandidateCount: 3,
                priorDecisionCount: 0,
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
                sources: [
                  { id: 1, name: "Curated", url: "https://books.example/feed", enabled: true },
                ],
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
                  external_link_templates: [],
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
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  const helpers = `
    const pause = (ms = 200) => new Promise((r) => setTimeout(r, ms));
    const until = async (check) => {
      const deadline = Date.now() + 5000;
      while (!check()) {
        if (Date.now() > deadline) throw new Error("Timed out: " + check);
        await pause(20);
      }
    };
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
  `;

  it("renders Opening line callout and stored Read preview link in BookDetailsModal, hides duplicate opening lines, and omits absent sections", async () => {
    const result = await session.evaluate<{
      cardHasOpeningLine: boolean;
      piranesiOpeningLine: string | null;
      piranesiPreviewHref: string | null;
      piranesiPreviewLabel: string | null;
      duplicateHasOpeningLine: boolean;
      duplicatePreviewHref: string | null;
      duplicatePreviewStatus: string | null;
      emptyHasOpeningLine: boolean;
      emptyHasPreviewLink: boolean;
    }>(`
      (async () => {
        ${helpers}
        await until(() => card(301));
        const cardHasOpeningLine = Boolean(card(301).querySelector('[data-book-details-opening-line]'));

        await open(301);
        const openingEl = document.querySelector('[data-book-details-opening-line]');
        const previewEl = document.querySelector('[data-book-details-preview-link]');
        const piranesiOpeningLine = openingEl ? openingEl.textContent.trim() : null;
        const piranesiPreviewHref = previewEl ? previewEl.getAttribute('href') : null;
        const piranesiPreviewLabel = previewEl ? previewEl.getAttribute('aria-label') : null;
        await close();

        await open(302);
        await until(() => document.querySelector('[data-openlibrary-availability-detail-link]'));
        const duplicateHasOpeningLine = Boolean(document.querySelector('[data-book-details-opening-line]'));
        const olPreviewEl = document.querySelector('[data-openlibrary-availability-detail-link]');
        const duplicatePreviewHref = olPreviewEl ? olPreviewEl.getAttribute('href') : null;
        const duplicatePreviewStatus = olPreviewEl ? olPreviewEl.getAttribute('data-openlibrary-availability-detail-link') : null;
        await close();

        await open(303);
        const emptyHasOpeningLine = Boolean(document.querySelector('[data-book-details-opening-line]'));
        const emptyHasPreviewLink = Boolean(document.querySelector('[data-book-details-preview-link], [data-openlibrary-availability-detail-link]'));
        await close();

        return {
          cardHasOpeningLine,
          piranesiOpeningLine,
          piranesiPreviewHref,
          piranesiPreviewLabel,
          duplicateHasOpeningLine,
          duplicatePreviewHref,
          duplicatePreviewStatus,
          emptyHasOpeningLine,
          emptyHasPreviewLink,
        };
      })()
    `);

    expect(result.cardHasOpeningLine).toBe(false);
    expect(result.piranesiOpeningLine).toContain("Opening line");
    expect(result.piranesiOpeningLine).toContain("When the Moon rose in the Third Northern Hall");
    expect(result.piranesiPreviewHref).toBe(
      "https://books.google.com/books?id=piranesi-preview&printsec=frontcover",
    );
    expect(result.piranesiPreviewLabel).toBe("Read preview: Piranesi");

    expect(result.duplicateHasOpeningLine).toBe(false);
    expect(result.duplicatePreviewHref).toBe("https://archive.org/details/mobydick-borrow");
    expect(result.duplicatePreviewStatus).toBe("borrowable");

    expect(result.emptyHasOpeningLine).toBe(false);
    expect(result.emptyHasPreviewLink).toBe(false);
  });
});
