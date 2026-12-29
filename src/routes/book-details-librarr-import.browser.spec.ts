import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("BookDetailsModal Librarr import lifecycle", () => {
  let session: CdpBrowserSession;

  const makeSavedBook = (id: number, title: string, author: string) => ({
    id,
    title,
    author,
    narrator: "",
    translator: "",
    setting_places: [],
    setting_periods: [],
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    genres: ["Literary Fiction"],
    series_label: null,
    score: 93,
    metadata_confidence: 0.95,
    explanation: ["Matches reader taste"],
    reason: "Matches reader taste",
    status: "saved",
    recommendation_run_id: "",
  });

  const savedBooks = [
    makeSavedBook(201, "Amber Cartography", "Clara Mendes"),
    makeSavedBook(202, "Silver Meridian", "Tariq Mansour"),
  ];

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

  async function mountSavedView() {
    await session.evaluate(`window.__mountReader()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 2`,
      "two saved cards rendered",
    );
  }

  async function openBookDetails(bookId: number) {
    await session.evaluate(`(() => {
      const btn = document.querySelector('article[data-book-card="${bookId}"] [data-card-action="details"]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing details button for book ${bookId}");
      btn.focus();
      btn.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-book-details="${bookId}"]'))`,
      `BookDetailsModal open for ${bookId}`,
    );
  }

  async function clickImportInDetails(bookId: number) {
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-book-details="${bookId}"] button[data-card-action="import"]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing import button for book ${bookId}");
      btn.focus();
      btn.click();
    })()`);
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_book_details_librarr_import_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_book_details_librarr_import_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          const initialSavedBooks = ${JSON.stringify(savedBooks)};

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-book-details-import-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: initialSavedBooks.map((book) => ({ ...book })),
            recommendations_has_more: false,
            recommendation_genres: ["Literary Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: initialSavedBooks.length,
            candidateCount: 2,
            acceptedCandidateCount: 2,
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
              librar_url: "http://librarr.test",
              librar_connected: 1,
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "http://librarr.test",
              librarr_api_key_set: true,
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

          type DeferredImport = {
            bookId: number;
            resolve: (outcome: {
              result: Record<string, unknown>;
              apply?: () => void;
            }) => void;
          };

          let deferredImports: DeferredImport[] = [];
          let importCalls: number[] = [];

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function resetImportHarness() {
            deferredImports = [];
            importCalls = [];
          }

          (window as unknown as Record<string, unknown>).__mockFormAction = async ({
            action,
            formData,
          }: {
            action: URL;
            formData: FormData;
          }) => {
            if (action.search.includes("importLibrar")) {
              const bookId = Number(formData.get("id"));
              importCalls.push(bookId);
              return await new Promise((resolve) => {
                deferredImports.push({ bookId, resolve });
              });
            }
            return {
              result: { type: "success", status: 200, data: {} },
            };
          };

          function resolveNextImport(options: {
            type: "success" | "failure" | "error";
            status?: number;
            message?: string;
            bookId?: number;
          }) {
            const entry = deferredImports.shift();
            if (!entry) return false;
            const id = options.bookId ?? entry.bookId;
            if (options.type === "error") {
              entry.resolve({
                result: {
                  type: "error",
                  status: options.status ?? 500,
                  error: { message: options.message ?? "Network connection lost." },
                },
              });
              return true;
            }
            if (options.type === "failure") {
              const data = {
                error: true,
                message: options.message ?? "Librarr is unreachable.",
              };
              entry.resolve({
                result: {
                  type: "failure",
                  status: options.status ?? 502,
                  data,
                },
                apply: () => {
                  setHarnessPage({
                    url: page.url,
                    status: options.status ?? 502,
                    error: null,
                    form: data,
                  });
                  flushSync();
                },
              });
              return true;
            }
            const data = {
              message: options.message ?? "Added ebook to the Librarr waitlist.",
              delta: {
                books: [{ id, status: "imported" }],
              },
            };
            entry.resolve({
              result: {
                type: "success",
                status: 200,
                data,
              },
              apply: () => {
                setHarnessPage({
                  url: page.url,
                  status: 200,
                  error: null,
                  form: data,
                });
                flushSync();
              },
            });
            return true;
          }

          function mountReader() {
            const mountUrl = "http://bookward.test/?view=saved";
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            resetImportHarness();
            target.innerHTML = "";
            liveData.value = buildReaderData();
            window.history.replaceState({}, "", mountUrl);
            setHarnessPage({
              url: new URL(mountUrl),
              status: 200,
              error: null,
              form: null,
            });
            activeMount = mount(ReaderPage, {
              target,
              props: {
                get data() {
                  return liveData.value;
                },
                get form() {
                  return page.form;
                },
              },
            });
            flushSync();
          }

          Object.assign(window, {
            __flush: flushSync,
            __mountReader: mountReader,
            __resolveNextImport: resolveNextImport,
            __getImportCalls: () => [...importCalls],
            __getDeferredImportCount: () => deferredImports.length,
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 800 });
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("keeps BookDetailsModal open with pending state, shows inline error on failure with retry focus, and closes after retry succeeds", async () => {
    await mountSavedView();
    await openBookDetails(201);
    await clickImportInDetails(201);

    await waitForCondition(
      `window.__getDeferredImportCount() === 1`,
      "first importLibrar request deferred",
    );

    // Wait past setTimeout tick to confirm modal does not close prematurely.
    await session.evaluate(`new Promise((resolve) => setTimeout(resolve, 60))`);

    const pendingState = await session.evaluate<{
      modalOpen: boolean;
      ariaBusy: string | null;
      ariaDisabled: string | null;
      hasSpinner: boolean;
    }>(`(() => {
      const modal = document.querySelector('[data-book-details="201"]');
      const btn = modal?.querySelector('button[data-card-action="import"]');
      return {
        modalOpen: Boolean(modal),
        ariaBusy: btn?.getAttribute("aria-busy") ?? null,
        ariaDisabled: btn?.getAttribute("aria-disabled") ?? null,
        hasSpinner: Boolean(btn?.querySelector(".animate-spin")),
      };
    })()`);

    expect(pendingState).toEqual({
      modalOpen: true,
      ariaBusy: "true",
      ariaDisabled: "true",
      hasSpinner: true,
    });

    // Server returns fail(502, { message })
    await session.evaluate(`window.__resolveNextImport({
      type: "failure",
      status: 502,
      message: "Librarr returned 502 Bad Gateway.",
    })`);

    await waitForCondition(
      `document.querySelector('[data-book-details="201"] [data-book-details-notice]')?.textContent?.includes("502 Bad Gateway")`,
      "inline error notice visible inside BookDetailsModal",
    );

    const failureState = await session.evaluate<{
      modalOpen: boolean;
      noticeText: string;
      noticeIsError: boolean;
      ariaBusy: string | null;
      ariaDisabled: string | null;
      focusedAction: string | null;
    }>(`(() => {
      const modal = document.querySelector('[data-book-details="201"]');
      const notice = modal?.querySelector("[data-book-details-notice]");
      const btn = modal?.querySelector('button[data-card-action="import"]');
      const active = document.activeElement;
      return {
        modalOpen: Boolean(modal),
        noticeText: notice?.textContent?.trim() ?? "",
        noticeIsError: Boolean(notice?.classList.contains("preset-tonal-error")),
        ariaBusy: btn?.getAttribute("aria-busy") ?? null,
        ariaDisabled: btn?.getAttribute("aria-disabled") ?? null,
        focusedAction: active instanceof HTMLElement ? active.getAttribute("data-card-action") : null,
      };
    })()`);

    expect(failureState).toEqual({
      modalOpen: true,
      noticeText: "Librarr returned 502 Bad Gateway.",
      noticeIsError: true,
      ariaBusy: "false",
      ariaDisabled: "false",
      focusedAction: "import",
    });

    // Immediate retry from the still-open dialog
    await clickImportInDetails(201);
    await waitForCondition(
      `window.__getDeferredImportCount() === 1 && window.__getImportCalls().length === 2`,
      "retry importLibrar request deferred",
    );

    await session.evaluate(`window.__resolveNextImport({
      type: "success",
      message: "Added Amber Cartography to the Librarr waitlist.",
    })`);

    await waitForCondition(
      `!document.querySelector('[data-book-details="201"]')`,
      "BookDetailsModal closed after successful import",
    );

    // Wait a tick for focus reconciliation after close
    await waitForCondition(
      `document.activeElement?.closest?.('article[data-book-card="201"]') !== null && document.activeElement?.getAttribute?.("data-card-action") === "details"`,
      "focus restored to book 201 details opener button",
    );

    const postSuccess = await session.evaluate<{
      modalPresent: boolean;
      toastText: string;
    }>(`(() => ({
      modalPresent: Boolean(document.querySelector("[data-book-details]")),
      toastText: document.body.textContent ?? "",
    }))()`);

    expect(postSuccess.modalPresent).toBe(false);
    expect(postSuccess.toastText).toContain("Added Amber Cartography to the Librarr waitlist.");
  });

  it("keeps BookDetailsModal open on network error and closes cleanly on duplicate waitlist success", async () => {
    await mountSavedView();
    await openBookDetails(201);
    await clickImportInDetails(201);

    await waitForCondition(
      `window.__getDeferredImportCount() === 1`,
      "importLibrar request deferred for network error test",
    );

    await session.evaluate(`window.__resolveNextImport({
      type: "error",
      status: 500,
      message: "Could not reach Librarr.",
    })`);

    await waitForCondition(
      `document.querySelector('[data-book-details="201"] [data-book-details-notice]')?.textContent?.includes("Could not reach Librarr.")`,
      "inline network error notice visible inside BookDetailsModal",
    );

    // Retry and receive duplicate-waitlist success (still status: "imported")
    await clickImportInDetails(201);
    await waitForCondition(
      `window.__getDeferredImportCount() === 1`,
      "retry importLibrar deferred for duplicate waitlist success",
    );

    await session.evaluate(`window.__resolveNextImport({
      type: "success",
      message: "Already on the Librarr waitlist.",
    })`);

    await waitForCondition(
      `!document.querySelector('[data-book-details="201"]')`,
      "BookDetailsModal closed after duplicate waitlist success",
    );

    const bodyText = await session.evaluate<string>(`document.body.textContent ?? ""`);
    expect(bodyText).toContain("Already on the Librarr waitlist.");
  });

  it("does not close a different book's modal when an earlier import resolves mid-flight", async () => {
    await mountSavedView();
    await openBookDetails(201);
    await clickImportInDetails(201);

    await waitForCondition(
      `window.__getDeferredImportCount() === 1`,
      "book 201 import deferred",
    );

    // Close book 201 modal manually and open book 202 modal while 201's import is in flight
    await session.evaluate(`(() => {
      const closeBtn = document.querySelector('[data-book-details="201"] [data-book-details-close]');
      if (!(closeBtn instanceof HTMLButtonElement)) throw new Error("Missing close button");
      closeBtn.click();
    })()`);

    await waitForCondition(
      `!document.querySelector('[data-book-details="201"]')`,
      "book 201 modal closed manually",
    );

    await openBookDetails(202);

    // Now resolve book 201's in-flight import with success
    await session.evaluate(`window.__resolveNextImport({
      type: "success",
      bookId: 201,
      message: "Added Amber Cartography to the Librarr waitlist.",
    })`);

    // Allow microtasks & timers to settle
    await session.evaluate(`new Promise((resolve) => setTimeout(resolve, 60))`);

    const openDetailsId = await session.evaluate<string | null>(
      `document.querySelector("[data-book-details]")?.getAttribute("data-book-details") ?? null`,
    );
    expect(openDetailsId).toBe("202");
  });
});
