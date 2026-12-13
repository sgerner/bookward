import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("inline personal note editor and local note search on Shortlist and History cards", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_book_notes_entry.svelte.ts",
      files: {
        "src/routes/__virtual_book_notes_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { goto } from "$app/navigation";
          import ReaderPage from "./+page.svelte";

          const makeBook = (
            id: number,
            title: string,
            author: string,
            status: string,
            score: number,
            note = "",
          ) => ({
            id,
            title,
            author,
            synopsis: "Synopsis for " + title,
            cover_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
            source_url: "https://books.example/" + id,
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-03-01",
            published_kind: "published",
            genres: ["Sci-Fi"],
            series_label: null,
            score,
            metadata_confidence: 0.95,
            explanation: ["Matches your speculative fiction shelf."],
            reason: "Matches your speculative fiction shelf.",
            status,
            note,
            recommendation_run_id: status === "recommended" ? "run-notes-1001" : "",
          });

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-notes-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-notes-1001",
            books: [
              makeBook(101, "Ancillary Justice", "Ann Leckie", "recommended", 96, ""),
              makeBook(
                201,
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                "saved",
                94,
                "Winter cabin trip shortlist",
              ),
              makeBook(202, "A Psalm for the Wild-Built", "Becky Chambers", "saved", 91, ""),
              makeBook(203, "Piranesi", "Susanna Clarke", "imported", 90, ""),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [
              makeBook(
                301,
                "Station Eleven",
                "Emily St. John Mandel",
                "maybe_later",
                88,
                "Book club autumn pick",
              ),
              makeBook(302, "Hyperion", "Dan Simmons", "rejected", 82, ""),
            ],
            decisions_has_more: false,
            decision_genres: ["Sci-Fi"],
            history: [
              { id: 401, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: 3,
            candidateCount: 6,
            acceptedCandidateCount: 6,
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
              librarr_media_type: "audiobook",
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
            },
            catalog_quality: {
              total: 6,
              accepted: 6,
              pending: 0,
              rejected: 0,
              high_confidence: 6,
              low_confidence: 0,
            },
            muted_authors: [],
            api_tokens: [],
            initialView: "saved",
            activeView: "saved",
          };

          const noteCalls: Array<{ url: string; method: string; body: string }> = [];
          let failNextNoteSave = false;

          const realFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/recommendations/") && url.endsWith("/note")) {
              const body = typeof init?.body === "string" ? init.body : "";
              noteCalls.push({ url, method: init?.method ?? "GET", body });
              if (failNextNoteSave) {
                failNextNoteSave = false;
                return new Response(
                  JSON.stringify({ message: "Engine temporarily unavailable." }),
                  { status: 502, headers: { "content-type": "application/json" } },
                );
              }
              const parsed = JSON.parse(body || "{}") as { note?: string };
              const idMatch = new RegExp("/recommendations/(\\\\d+)/note$").exec(url);
              return new Response(
                JSON.stringify({
                  id: Number(idMatch?.[1] ?? 0),
                  note: typeof parsed.note === "string" ? parsed.note : "",
                  status: "saved",
                  job_id: null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/recommendations")) {
              const parsedUrl = new URL(url, window.location.origin);
              const search = (parsedUrl.searchParams.get("search") ?? "").trim().toLowerCase();
              const status = parsedUrl.searchParams.get("status") ?? "";
              const pool =
                status === "decisions" || status === "maybe_later" || status === "rejected"
                  ? initialData.decisions
                  : initialData.books;
              const items = pool.filter((item) => {
                if (status === "maybe_later" || status === "rejected") {
                  if (item.status !== status) return false;
                }
                if (!search) return true;
                return (
                  item.title + " " + item.author + " " + item.synopsis + " " + item.note
                )
                  .toLowerCase()
                  .includes(search);
              });
              return new Response(
                JSON.stringify({ items, has_more: false, recommendation_run_id: "" }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return realFetch(input, init);
          };

          (window as unknown as Record<string, unknown>).__bookNotesHarness = {
            getNoteCalls: () => noteCalls,
            setFailNextNoteSave: (next: boolean) => {
              failNextNoteSave = next;
            },
            goToView: async (view: string) => {
              await goto("/?view=" + view);
              flushSync();
            },
          };

          const target = document.getElementById("app") ?? document.body;
          mount(ReaderPage, {
            target,
            props: { data: initialData as never, form: null },
          });
          flushSync();
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("renders saved note display, compact Add note trigger, inline editing, error alert, clearing, and note search", async () => {
    const initialState = await session.evaluate<{
      savedNoteText: string;
      hasEditButton: boolean;
      hasAddButtonFor202: boolean;
      hasAddButtonFor203: boolean;
      hasFormInitially: boolean;
    }>(`(async () => {
      await window.__bookNotesHarness.goToView('saved');
      await new Promise((r) => setTimeout(r, 40));
      const display = document.querySelector('[data-book-note-display="201"]');
      return {
        savedNoteText: display?.querySelector('p')?.textContent?.trim() ?? '',
        hasEditButton: Boolean(document.querySelector('[data-edit-book-note="201"]')),
        hasAddButtonFor202: Boolean(document.querySelector('[data-add-book-note="202"]')),
        hasAddButtonFor203: Boolean(document.querySelector('[data-add-book-note="203"]')),
        hasFormInitially: Boolean(document.querySelector('[data-book-note-form]')),
      };
    })()`);

    expect(initialState.savedNoteText).toBe("Winter cabin trip shortlist");
    expect(initialState.hasEditButton).toBe(true);
    expect(initialState.hasAddButtonFor202).toBe(true);
    expect(initialState.hasAddButtonFor203).toBe(true);
    expect(initialState.hasFormInitially).toBe(false);

    // Local search on Shortlist matches personal note text.
    const searchMatch = await session.evaluate<number[]>(`(async () => {
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      input.value = 'cabin trip';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 40));
      return Array.from(document.querySelectorAll('[data-book-card]')).map((el) => Number(el.getAttribute('data-book-card')));
    })()`);
    expect(searchMatch).toEqual([201]);

    // Clear search so all Shortlist cards are visible again.
    await session.evaluate(`(async () => {
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      input.value = '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 40));
    })()`);

    // Click Add note on card 202, test error alert on failure, then succeed on retry.
    const errorFlow = await session.evaluate<{
      alertText: string;
      stillOpen: boolean;
    }>(`(async () => {
      const addBtn = document.querySelector('[data-add-book-note="202"]');
      addBtn.click();
      await new Promise((r) => setTimeout(r, 30));
      const textarea = document.getElementById('book-note-202');
      textarea.value = 'Recommended by Sam for tea-time reading';
      textarea.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      window.__bookNotesHarness.setFailNextNoteSave(true);
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 60));
      const alertEl = document.querySelector('[data-book-note-form="202"] [role="alert"]');
      return {
        alertText: alertEl?.textContent?.trim() ?? '',
        stillOpen: Boolean(document.querySelector('[data-book-note-form="202"]')),
      };
    })()`);
    expect(errorFlow.alertText).toContain("Engine temporarily unavailable.");
    expect(errorFlow.stillOpen).toBe(true);

    // Retry Save note and verify saved note display state.
    const savedFlow = await session.evaluate<{
      displayedNote: string;
      formClosed: boolean;
    }>(`(async () => {
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 60));
      const display = document.querySelector('[data-book-note-display="202"]');
      return {
        displayedNote: display?.querySelector('p')?.textContent?.trim() ?? '',
        formClosed: !document.querySelector('[data-book-note-form="202"]'),
      };
    })()`);
    expect(savedFlow.displayedNote).toBe("Recommended by Sam for tea-time reading");
    expect(savedFlow.formClosed).toBe(true);

    // Edit note on card 201 and Clear it -> collapses back to compact Add note trigger.
    const clearedFlow = await session.evaluate<{
      hasAddButton: boolean;
      hasDisplay: boolean;
    }>(`(async () => {
      document.querySelector('[data-edit-book-note="201"]').click();
      await new Promise((r) => setTimeout(r, 30));
      document.querySelector('[data-clear-book-note="201"]').click();
      await new Promise((r) => setTimeout(r, 60));
      return {
        hasAddButton: Boolean(document.querySelector('[data-add-book-note="201"]')),
        hasDisplay: Boolean(document.querySelector('[data-book-note-display="201"]')),
      };
    })()`);
    expect(clearedFlow.hasAddButton).toBe(true);
    expect(clearedFlow.hasDisplay).toBe(false);

    // Switch to History (decisions) and verify maybe_later and rejected note controls + note search.
    const historyState = await session.evaluate<{
      note301: string;
      hasAdd302: boolean;
      filteredIds: number[];
    }>(`(async () => {
      await window.__bookNotesHarness.goToView('decisions');
      await new Promise((r) => setTimeout(r, 60));
      const note301 = document.querySelector('[data-book-note-display="301"] p')?.textContent?.trim() ?? '';
      const hasAdd302 = Boolean(document.querySelector('[data-add-book-note="302"]'));
      const input = document.querySelector('input[aria-label="Search past decisions"]');
      input.value = 'book club';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 400));
      const filteredIds = Array.from(document.querySelectorAll('[data-book-card]')).map((el) => Number(el.getAttribute('data-book-card')));
      return { note301, hasAdd302, filteredIds };
    })()`);
    expect(historyState.note301).toBe("Book club autumn pick");
    expect(historyState.hasAdd302).toBe(true);
    expect(historyState.filteredIds).toEqual([301]);

    // Switch to Discover and verify recommended cards do NOT show note controls.
    const discoverState = await session.evaluate<{
      cardIds: number[];
      noteControlCount: number;
    }>(`(async () => {
      await window.__bookNotesHarness.goToView('discover');
      await new Promise((r) => setTimeout(r, 60));
      return {
        cardIds: Array.from(document.querySelectorAll('[data-book-card]')).map((el) => Number(el.getAttribute('data-book-card'))),
        noteControlCount: document.querySelectorAll('[data-add-book-note], [data-book-note-display], [data-book-note-form]').length,
      };
    })()`);
    expect(discoverState.cardIds).toEqual([101]);
    expect(discoverState.noteControlCount).toBe(0);
  });
});
