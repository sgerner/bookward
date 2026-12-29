import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  OPEN_BOOK_DETAILS,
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
          import SettingsView from "../lib/components/reader/SettingsView.svelte";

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
              settings: true,
            },
            backupStatus: {
              enabled: false,
              interval_hours: 24,
              retention_count: 7,
              last_success_at: null,
              last_error: null,
              next_backup_at: null,
              backups: [
                {
                  id: "snap-notes-1",
                  created_at: "2026-03-01T00:00:00Z",
                  trigger: "manual",
                  size_bytes: 2048,
                },
              ],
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
              api_tokens: [],
              muted_authors: [],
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
            initialSettingsView: SettingsView,
          };

          const noteCalls: Array<{ url: string; method: string; body: string }> = [];
          let failNextNoteSave = false;
          let holdNextNoteSave = false;
          let deferredNoteResolvers: Array<{
            resolve: (response: Response) => void;
            note: string;
            id: number;
          }> = [];

          const realFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/recommendations/") && url.endsWith("/note")) {
              const body = typeof init?.body === "string" ? init.body : "";
              noteCalls.push({ url, method: init?.method ?? "GET", body });
              const parsed = JSON.parse(body || "{}") as { note?: string };
              const idMatch = new RegExp("/recommendations/(\\\\d+)/note$").exec(url);
              const noteText = typeof parsed.note === "string" ? parsed.note : "";
              const bookId = Number(idMatch?.[1] ?? 0);
              if (holdNextNoteSave) {
                holdNextNoteSave = false;
                return await new Promise<Response>((resolve) => {
                  deferredNoteResolvers.push({ resolve, note: noteText, id: bookId });
                });
              }
              if (failNextNoteSave) {
                failNextNoteSave = false;
                return new Response(
                  JSON.stringify({ message: "Engine temporarily unavailable." }),
                  { status: 502, headers: { "content-type": "application/json" } },
                );
              }
              return new Response(
                JSON.stringify({
                  id: bookId,
                  note: noteText,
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
                  ? pageProps.data.decisions
                  : pageProps.data.books;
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

          const pageProps = $state({
            data: initialData,
            form: null as Record<string, unknown> | null,
          });

          (window as unknown as Record<string, unknown>).__mockFormAction = async ({
            action,
          }: {
            action: URL;
          }) => {
            if (action.search.includes("restoreBackup")) {
              return {
                result: {
                  type: "success",
                  status: 200,
                  data: {
                    message: "Backup restored.",
                    reloadWorkspace: false,
                  },
                },
              };
            }
            return {
              result: { type: "success", status: 200, data: {} },
            };
          };

          (window as unknown as Record<string, unknown>).__bookNotesHarness = {
            getNoteCalls: () => noteCalls,
            setFailNextNoteSave: (next: boolean) => {
              failNextNoteSave = next;
            },
            setHoldNextNoteSave: (next: boolean) => {
              holdNextNoteSave = next;
            },
            getDeferredCount: () => deferredNoteResolvers.length,
            resolveNextDeferredNoteSave: (options?: {
              ok?: boolean;
              note?: string;
              errorMessage?: string;
            }) => {
              const entry = deferredNoteResolvers.shift();
              if (!entry) return false;
              if (options?.ok === false) {
                entry.resolve(
                  new Response(
                    JSON.stringify({
                      message: options.errorMessage ?? "Stale save failed.",
                    }),
                    { status: 502, headers: { "content-type": "application/json" } },
                  ),
                );
                return true;
              }
              entry.resolve(
                new Response(
                  JSON.stringify({
                    id: entry.id,
                    note: options?.note ?? entry.note,
                    status: "saved",
                    job_id: null,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                ),
              );
              return true;
            },
            switchProfile: (
              nextProfileId: string,
              nextBooks?: Array<{
                id: number;
                title: string;
                author: string;
                status: string;
                score: number;
                note?: string;
              }>,
            ) => {
              const books = nextBooks
                ? nextBooks.map((b) =>
                    makeBook(b.id, b.title, b.author, b.status, b.score, b.note ?? ""),
                  )
                : initialData.books.map((b) => ({ ...b }));
              pageProps.data = {
                ...initialData,
                user: {
                  ...initialData.user,
                  profile_id: nextProfileId,
                },
                books,
              };
              flushSync();
            },
            goToView: async (view: string) => {
              await goto("/?view=" + view);
              flushSync();
            },
          };

          const target = document.getElementById("app") ?? document.body;
          mount(ReaderPage, {
            target,
            props: pageProps as never,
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
      ${OPEN_BOOK_DETAILS}
      await window.__bookNotesHarness.goToView('saved');
      await new Promise((r) => setTimeout(r, 40));
      await openDetails(201);
      const savedNoteText = document.querySelector('[data-book-note-display="201"] p')?.textContent?.trim() ?? '';
      const hasEditButton = Boolean(document.querySelector('[data-edit-book-note="201"]'));
      const hasFormInitially = Boolean(document.querySelector('[data-book-note-form]'));
      await openDetails(202);
      const hasAddButtonFor202 = Boolean(document.querySelector('[data-add-book-note="202"]'));
      await openDetails(203);
      const hasAddButtonFor203 = Boolean(document.querySelector('[data-add-book-note="203"]'));
      document.querySelector('[data-book-details-close]').click();
      return { savedNoteText, hasEditButton, hasAddButtonFor202, hasAddButtonFor203, hasFormInitially };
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
      ${OPEN_BOOK_DETAILS}
      await openDetails(202);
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
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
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
      ${OPEN_BOOK_DETAILS}
      await openDetails(301);
      const note301 = document.querySelector('[data-book-note-display="301"] p')?.textContent?.trim() ?? '';
      await openDetails(302);
      const hasAdd302 = Boolean(document.querySelector('[data-add-book-note="302"]'));
      document.querySelector('[data-book-details-close]').click();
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
      ${OPEN_BOOK_DETAILS}
      await openDetails(101);
      return {
        cardIds: Array.from(document.querySelectorAll('[data-book-card]')).map((el) => Number(el.getAttribute('data-book-card'))),
        noteControlCount: document.querySelectorAll('[data-add-book-note], [data-book-note-display], [data-book-note-form]').length,
      };
    })()`);
    expect(discoverState.cardIds).toEqual([101]);
    expect(discoverState.noteControlCount).toBe(0);
  });

  it("restores focus across Escape, Cancel, Save, and Clear exits and announces save, clear, and error outcomes", async () => {
    const result = await session.evaluate<{
      escapeActiveAttr: string | null;
      cancelActiveAttr: string | null;
      validationActiveId: string | null;
      validationAlertText: string;
      saveErrorActiveId: string | null;
      saveErrorAlertText: string;
      saveSuccessActiveAttr: string | null;
      saveSuccessStatusText: string;
      clearSuccessActiveAttr: string | null;
      clearSuccessStatusText: string;
      nonStealingActiveAriaLabel: string | null;
      nonStealingSavedNote: string;
    }>(`(async () => {
      ${OPEN_BOOK_DETAILS}
      window.__bookNotesHarness.switchProfile('profile-focus-1', [
        { id: 201, title: 'The Left Hand of Darkness', author: 'Ursula K. Le Guin', status: 'saved', score: 94, note: 'Winter cabin trip shortlist' },
        { id: 202, title: 'A Psalm for the Wild-Built', author: 'Becky Chambers', status: 'saved', score: 91, note: '' },
      ]);
      await window.__bookNotesHarness.goToView('saved');
      await new Promise((r) => setTimeout(r, 40));

      const readLiveRegions = (role) =>
        Array.from(document.querySelectorAll('#main-content [role="' + role + '"]'))
          .map((el) => el.textContent?.trim() ?? '')
          .filter(Boolean)
          .join(' | ');

      // 1. Escape exit on a card with an existing note -> focus returns to [data-edit-book-note="201"]
      await openDetails(201);
      document.querySelector('[data-edit-book-note="201"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const textarea201 = document.getElementById('book-note-201');
      textarea201.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await new Promise((r) => setTimeout(r, 40));
      const escapeActiveAttr = document.activeElement?.getAttribute('data-edit-book-note') ?? null;

      // 2. Cancel exit on a card without a saved note -> focus returns to [data-add-book-note="202"]
      await openDetails(202);
      document.querySelector('[data-add-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const cancelBtn202 = document.querySelector('[data-cancel-book-note="202"]');
      cancelBtn202.focus();
      cancelBtn202.click();
      await new Promise((r) => setTimeout(r, 40));
      const cancelActiveAttr = document.activeElement?.getAttribute('data-add-book-note') ?? null;

      // 3. Validation error (> 10,000 chars) -> focus stays on #book-note-202 and announces error
      document.querySelector('[data-add-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const textarea202 = document.getElementById('book-note-202');
      textarea202.value = 'x'.repeat(10005);
      textarea202.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 50));
      const validationActiveId = document.activeElement?.id ?? null;
      const validationAlertText = readLiveRegions('alert');

      // 4. Server save error -> focus stays on #book-note-202 and announces error
      textarea202.value = 'Tea-time reading pick';
      textarea202.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      window.__bookNotesHarness.setFailNextNoteSave(true);
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 60));
      const saveErrorActiveId = document.activeElement?.id ?? null;
      const saveErrorAlertText = readLiveRegions('alert');

      // 5. Save exit -> focus restores to [data-edit-book-note="202"] and announces success
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 60));
      const saveSuccessActiveAttr = document.activeElement?.getAttribute('data-edit-book-note') ?? null;
      const saveSuccessStatusText = readLiveRegions('status');

      // 6. Clear exit -> focus restores to [data-add-book-note="202"] and announces cleared
      document.querySelector('[data-edit-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));
      document.querySelector('[data-clear-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 60));
      const clearSuccessActiveAttr = document.activeElement?.getAttribute('data-add-book-note') ?? null;
      const clearSuccessStatusText = readLiveRegions('status');

      // 7. Non-stealing focus during async save -> moving focus outside the form keeps focus there
      document.querySelector('[data-add-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const textareaAsync = document.getElementById('book-note-202');
      textareaAsync.value = 'Async save without stealing focus';
      textareaAsync.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      window.__bookNotesHarness.setHoldNextNoteSave(true);
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const searchInput = document.querySelector('[data-book-details-close]');
      searchInput.focus();
      window.__bookNotesHarness.resolveNextDeferredNoteSave({ ok: true });
      await new Promise((r) => setTimeout(r, 60));
      const nonStealingActiveAriaLabel = document.activeElement?.getAttribute('aria-label') ?? null;
      const nonStealingSavedNote = document.querySelector('[data-book-note-display="202"] p')?.textContent?.trim() ?? '';

      return {
        escapeActiveAttr,
        cancelActiveAttr,
        validationActiveId,
        validationAlertText,
        saveErrorActiveId,
        saveErrorAlertText,
        saveSuccessActiveAttr,
        saveSuccessStatusText,
        clearSuccessActiveAttr,
        clearSuccessStatusText,
        nonStealingActiveAriaLabel,
        nonStealingSavedNote,
      };
    })()`);

    expect(result.escapeActiveAttr).toBe("201");
    expect(result.cancelActiveAttr).toBe("202");
    expect(result.validationActiveId).toBe("book-note-202");
    expect(result.validationAlertText).toContain("10,000");
    expect(result.saveErrorActiveId).toBe("book-note-202");
    expect(result.saveErrorAlertText).toContain("Engine temporarily unavailable.");
    expect(result.saveSuccessActiveAttr).toBe("202");
    expect(result.saveSuccessStatusText).toContain("Saved personal note for A Psalm for the Wild-Built.");
    expect(result.clearSuccessActiveAttr).toBe("202");
    expect(result.clearSuccessStatusText).toContain("Cleared personal note for A Psalm for the Wild-Built.");
    expect(result.nonStealingActiveAriaLabel).toBe("Close details for A Psalm for the Wild-Built");
    expect(result.nonStealingSavedNote).toBe("Async save without stealing focus");
  });

  it("resets note state on profile switch and discards stale in-flight saves after profile switches and backup restores", async () => {
    const result = await session.evaluate<{
      formClosedOnSwitch: boolean;
      profile2NoteAfterStaleSuccess: string;
      profile2HasAddAfterStaleSuccess: boolean;
      profile2StatusAfterStaleSuccess: string;
      profile2AlertAfterStaleError: string;
      profile2FormOpenAfterStaleError: boolean;
      profile2ActiveAriaLabel: string | null;
      backupNoteAfterStaleSuccess: string;
      backupHasAddAfterStaleSuccess: boolean;
      backupStatusAfterStaleSuccess: string;
      backupActiveAriaLabel: string | null;
    }>(`(async () => {
      ${OPEN_BOOK_DETAILS}
      const readLiveRegions = (role) =>
        Array.from(document.querySelectorAll('#main-content [role="' + role + '"]'))
          .map((el) => el.textContent?.trim() ?? '')
          .filter(Boolean)
          .join(' | ');

      // Start on profile-stale-1 with an open draft and an in-flight save on book 202
      window.__bookNotesHarness.switchProfile('profile-stale-1', [
        { id: 201, title: 'The Left Hand of Darkness', author: 'Ursula K. Le Guin', status: 'saved', score: 94, note: 'Profile 1 saved' },
        { id: 202, title: 'A Psalm for the Wild-Built', author: 'Becky Chambers', status: 'saved', score: 91, note: '' },
      ]);
      await window.__bookNotesHarness.goToView('saved');
      await new Promise((r) => setTimeout(r, 40));

      await openDetails(202);
      document.querySelector('[data-add-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const textarea1 = document.getElementById('book-note-202');
      textarea1.value = 'Profile 1 in-flight note';
      textarea1.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      window.__bookNotesHarness.setHoldNextNoteSave(true);
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));

      // Also start a second deferred save on card 201 that will fail after profile switch
      await openDetails(201);
      document.querySelector('[data-edit-book-note="201"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const textarea201 = document.getElementById('book-note-201');
      textarea201.value = 'Profile 1 failing note';
      textarea201.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      window.__bookNotesHarness.setHoldNextNoteSave(true);
      document.querySelector('[data-save-book-note="201"]').click();
      await new Promise((r) => setTimeout(r, 30));

      // Switch to profile-stale-2 before either in-flight save settles
      window.__bookNotesHarness.switchProfile('profile-stale-2', [
        { id: 201, title: 'The Left Hand of Darkness', author: 'Ursula K. Le Guin', status: 'saved', score: 94, note: 'Profile 2 original note' },
        { id: 202, title: 'A Psalm for the Wild-Built', author: 'Becky Chambers', status: 'saved', score: 91, note: '' },
      ]);
      await new Promise((r) => setTimeout(r, 40));
      const formClosedOnSwitch = !document.querySelector('[data-book-note-form]');

      const searchInput = document.querySelector('input[aria-label="Search shortlist"]');
      searchInput.focus();

      // Settle both stale saves (1st succeeds, 2nd fails)
      window.__bookNotesHarness.resolveNextDeferredNoteSave({ ok: true, note: 'Profile 1 in-flight note' });
      window.__bookNotesHarness.resolveNextDeferredNoteSave({ ok: false, errorMessage: 'Stale profile 1 error' });
      await new Promise((r) => setTimeout(r, 60));

      const profile2StatusAfterStaleSuccess = readLiveRegions('status');
      const profile2AlertAfterStaleError = readLiveRegions('alert');
      const profile2FormOpenAfterStaleError = Boolean(document.querySelector('[data-book-note-form]'));
      const profile2ActiveAriaLabel = document.activeElement?.getAttribute('aria-label') ?? null;
      await openDetails(202);
      const profile2NoteAfterStaleSuccess = document.querySelector('[data-book-note-display="202"] p')?.textContent?.trim() ?? '';
      const profile2HasAddAfterStaleSuccess = Boolean(document.querySelector('[data-add-book-note="202"]'));

      // Now verify backup restore invalidates an in-flight save on the SAME profile
      await openDetails(202);
      document.querySelector('[data-add-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));
      const textareaRestore = document.getElementById('book-note-202');
      textareaRestore.value = 'Pre-restore in-flight note';
      textareaRestore.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      window.__bookNotesHarness.setHoldNextNoteSave(true);
      document.querySelector('[data-save-book-note="202"]').click();
      await new Promise((r) => setTimeout(r, 30));

      // Trigger restore-backup in Settings view
      await window.__bookNotesHarness.goToView('settings');
      await new Promise((r) => setTimeout(r, 60));
      const restoreForm = document.querySelector('form[action="?/restoreBackup"]');
      const confirmInput = restoreForm.querySelector('input[name="confirm"]');
      confirmInput.value = 'RESTORE';
      confirmInput.dispatchEvent(new Event('input', { bubbles: true }));
      restoreForm.dispatchEvent(new SubmitEvent('submit', { bubbles: true, cancelable: true }));
      await new Promise((r) => setTimeout(r, 60));

      // Return to Shortlist, focus search input, and settle the pre-restore in-flight save
      await window.__bookNotesHarness.goToView('saved');
      await new Promise((r) => setTimeout(r, 40));
      const searchAfterRestore = document.querySelector('input[aria-label="Search shortlist"]');
      searchAfterRestore.focus();
      window.__bookNotesHarness.resolveNextDeferredNoteSave({ ok: true, note: 'Pre-restore in-flight note' });
      await new Promise((r) => setTimeout(r, 60));

      const backupStatusAfterStaleSuccess = readLiveRegions('status');
      const backupActiveAriaLabel = document.activeElement?.getAttribute('aria-label') ?? null;
      await openDetails(202);
      const backupNoteAfterStaleSuccess = document.querySelector('[data-book-note-display="202"] p')?.textContent?.trim() ?? '';
      const backupHasAddAfterStaleSuccess = Boolean(document.querySelector('[data-add-book-note="202"]'));

      return {
        formClosedOnSwitch,
        profile2NoteAfterStaleSuccess,
        profile2HasAddAfterStaleSuccess,
        profile2StatusAfterStaleSuccess,
        profile2AlertAfterStaleError,
        profile2FormOpenAfterStaleError,
        profile2ActiveAriaLabel,
        backupNoteAfterStaleSuccess,
        backupHasAddAfterStaleSuccess,
        backupStatusAfterStaleSuccess,
        backupActiveAriaLabel,
      };
    })()`);

    expect(result.formClosedOnSwitch).toBe(true);
    expect(result.profile2NoteAfterStaleSuccess).toBe("");
    expect(result.profile2HasAddAfterStaleSuccess).toBe(true);
    expect(result.profile2StatusAfterStaleSuccess).not.toContain("Saved personal note");
    expect(result.profile2AlertAfterStaleError).not.toContain("Stale profile 1 error");
    expect(result.profile2FormOpenAfterStaleError).toBe(false);
    expect(result.profile2ActiveAriaLabel).toBe("Search shortlist");

    expect(result.backupNoteAfterStaleSuccess).toBe("");
    expect(result.backupHasAddAfterStaleSuccess).toBe(true);
    expect(result.backupStatusAfterStaleSuccess).not.toContain("Saved personal note");
    expect(result.backupActiveAriaLabel).toBe("Search shortlist");
  });

  it("aligns Add note, Edit note, and Save note accessible names with their exact visible labels", async () => {
    await session.evaluate(`(async () => {
      window.__bookNotesHarness.switchProfile('profile-a11y-1', [
        { id: 201, title: 'The Left Hand of Darkness', author: 'Ursula K. Le Guin', status: 'saved', score: 94, note: 'Winter cabin trip shortlist' },
        { id: 202, title: 'A Psalm for the Wild-Built', author: 'Becky Chambers', status: 'saved', score: 91, note: '' },
      ]);
      await window.__bookNotesHarness.goToView('saved');
      await new Promise((r) => setTimeout(r, 40));
      ${OPEN_BOOK_DETAILS}
      await openDetails(202);
    })()`);

    const addNoteAx = await session.getAxSummary('[data-add-book-note="202"]');
    const addNoteVisible = await session.evaluate<string>(
      `(document.querySelector('[data-add-book-note="202"]')?.innerText ?? '').replace(/\\s+/g, ' ').trim()`,
    );
    expect(addNoteVisible).toBe("Add note");
    expect(addNoteAx.name).toBe("Add note for A Psalm for the Wild-Built");
    expect(addNoteAx.name.startsWith(addNoteVisible)).toBe(true);

    await session.evaluate(`(async () => {
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
    })()`);

    const editNoteAx = await session.getAxSummary('[data-edit-book-note="201"]');
    const editNoteVisible = await session.evaluate<string>(
      `(document.querySelector('[data-edit-book-note="201"]')?.innerText ?? '').replace(/\\s+/g, ' ').trim()`,
    );
    expect(editNoteVisible).toBe("Edit note");
    expect(editNoteAx.name).toBe("Edit note for The Left Hand of Darkness");
    expect(editNoteAx.name.startsWith(editNoteVisible)).toBe(true);

    await session.evaluate(`(async () => {
      document.querySelector('[data-edit-book-note="201"]').click();
      await new Promise((r) => setTimeout(r, 30));
    })()`);

    const saveNoteAx = await session.getAxSummary('[data-save-book-note="201"]');
    const saveNoteVisible = await session.evaluate<string>(
      `(document.querySelector('[data-save-book-note="201"]')?.innerText ?? '').replace(/\\s+/g, ' ').trim()`,
    );
    expect(saveNoteVisible).toBe("Save note");
    expect(saveNoteAx.name).toBe("Save note for The Left Hand of Darkness");
    expect(saveNoteAx.name.startsWith(saveNoteVisible)).toBe(true);
  });
});
