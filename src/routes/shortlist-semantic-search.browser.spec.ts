import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  OPEN_BOOK_DETAILS,
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Shortlist semantic search forwards ownership/format filters, paginates, and renders loading/error states", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];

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

  const makeSavedBook = (
    index: number,
    opts: { owned?: boolean; book_format?: "print" | "ebook" | "audiobook" | null } = {},
  ) => {
    const id = 500 + index;
    const owned = opts.owned ?? index % 2 === 1;
    const formats: Array<"print" | "ebook" | "audiobook"> = [
      "audiobook",
      "ebook",
      "print",
    ];
    const book_format =
      opts.book_format !== undefined ? opts.book_format : formats[(index - 1) % 3];
    return {
      id,
      title: `Shortlist Book ${String(index).padStart(2, "0")}`,
      author: `Author ${index}`,
      synopsis: `An atmospheric mystery tale number ${index}`,
      cover_url: "",
      source_url: `https://books.example/saved/${id}`,
      source_id: 7,
      source_name: "Speculative Review",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2025-06-01",
      published_kind: "published",
      genres: ["Mystery"],
      series_label: null,
      score: 95 - index * 0.5,
      metadata_confidence: 0.95,
      explanation: ["Saved for later"],
      reason: "Saved for later",
      status: "saved",
      owned,
      book_format,
      recommendation_run_id: "",
    };
  };

  const allSavedBooks = Array.from({ length: 30 }, (_, idx) => makeSavedBook(idx + 1));

  let failNextInitial = false;
  let failNextPage2 = false;
  let holdNextRequest = false;
  let releaseHeldRequest: (() => void) | null = null;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_shortlist_semantic_entry.svelte.ts",
      files: {
        "src/routes/__virtual_shortlist_semantic_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const allSavedBooks = ${JSON.stringify(allSavedBooks)};

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-shortlist-sem-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: allSavedBooks,
            recommendations_has_more: false,
            recommendation_genres: ["Mystery"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: allSavedBooks.length,
            candidateCount: 30,
            acceptedCandidateCount: 30,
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
            recommendationsRequests.push(url.search);
            if (holdNextRequest) {
              holdNextRequest = false;
              await new Promise<void>((resolve) => {
                releaseHeldRequest = resolve;
              });
            }
            const offset = Number(url.searchParams.get("offset") ?? "0");
            const limit = Number(url.searchParams.get("limit") ?? "24");
            const ownedOnly = url.searchParams.get("owned_only") === "true";
            const bookFormat = url.searchParams.get("book_format") ?? "";

            if (offset === 0 && failNextInitial) {
              failNextInitial = false;
              return {
                status: 503,
                body: JSON.stringify({
                  detail: "Semantic search service temporarily unavailable.",
                }),
              };
            }
            if (offset > 0 && failNextPage2) {
              failNextPage2 = false;
              return {
                status: 503,
                body: JSON.stringify({
                  detail: "Could not load more shortlist results.",
                }),
              };
            }

            const filtered = allSavedBooks.filter((book) => {
              if (ownedOnly && !book.owned) return false;
              if (bookFormat && book.book_format !== bookFormat) return false;
              return true;
            });
            const pageItems = filtered.slice(offset, offset + limit);
            const hasMore = offset + pageItems.length < filtered.length;
            return {
              status: 200,
              headers: {
                "x-bookward-has-more": hasMore ? "true" : "false",
              },
              body: JSON.stringify({
                items: pageItems,
                has_more: hasMore,
                semantic_search: {
                  requested_mode: "semantic",
                  effective_mode: "semantic",
                  status: "active",
                  reason: null,
                  literal_candidates: 1,
                },
              }),
            };
          }
          if (
            url.pathname.startsWith("/api/books/") &&
            url.pathname.endsWith("/metadata")
          ) {
            const parsedBody = req.postData ? JSON.parse(req.postData) : {};
            return {
              status: 200,
              body: JSON.stringify({
                owned: parsedBody.owned ?? false,
                book_format: parsedBody.book_format ?? null,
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

  it("shows loading spinner during pending/in-flight semantic search, paginates 30 books with Load more, and recovers from pagination error", async () => {
    recommendationsRequests.length = 0;
    failNextInitial = false;
    failNextPage2 = false;
    holdNextRequest = true;

    await session.evaluate(`window.__mountReader()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 30`,
      "initial 30 saved books rendered",
    );

    // Enable Semantic mode and type a mood query that does NOT literally match book titles.
    await session.evaluate(`(() => {
      document.querySelector('[data-semantic-search-toggle]').click();
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      input.value = "cozy wintry mood";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    // Immediately while debouncing / in-flight, spinner should render instead of false empty state.
    await waitForCondition(
      `document.querySelector('[aria-busy="true"]')?.textContent?.includes('Searching your shortlist') && !document.body.textContent.includes('No shortlist books match these filters')`,
      "loading spinner visible without false empty state",
    );

    // Wait for the held request to arrive, then release it.
    await waitForCondition(
      `true`,
      "noop",
    );
    const deadline = Date.now() + 4000;
    while (!releaseHeldRequest && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 25));
    }
    expect(releaseHeldRequest).not.toBeNull();
    releaseHeldRequest?.();
    releaseHeldRequest = null;

    // First page of 24 books renders with Load more button.
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 24 && document.querySelector('[data-pagination-footer] button')?.textContent?.includes('Load more shortlist results')`,
      "first 24 semantic results and Load more shortlist results button rendered",
    );
    await waitForCondition(
      `document.querySelector('[data-semantic-search-notice]')?.textContent?.includes('Semantic search is on. We searched 1 book by text because its index wasn’t ready.')`,
      "partial semantic coverage status rendered",
    );
    await waitForCondition(
      `Array.from(document.querySelectorAll('[role="status"][aria-live="polite"]')).some(el => el.textContent.includes('We searched 1 book by text'))`,
      "the persistent status region announces partial search coverage",
    );

    // Trigger a pagination error on page 2 and verify inline error recovery without wiping page 1.
    failNextPage2 = true;
    await session.evaluate(`document.querySelector('[data-shortlist-panel-toggle="export"]').click()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-shortlist-print-checklist-btn]'))`,
      "print and export actions shown",
    );
    // Only one page is loaded, so the checklist actions must be blocked.
    await waitForCondition(
      `document.querySelector('[data-shortlist-print-checklist-btn]').disabled && document.querySelector('[data-shortlist-copy-checklist-btn]').disabled && document.querySelector('[data-shortlist-checklist-partial]') !== null`,
      "checklist actions blocked while results are partial",
    );

    await session.evaluate(`document.querySelector('[data-pagination-footer] button').click()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 24 && document.querySelector('[data-pagination-footer] [role="alert"]')?.textContent?.includes('Could not load more shortlist results.') && document.querySelector('[data-pagination-footer] button')?.textContent?.includes('Try again')`,
      "pagination error alert shown while keeping first 24 cards",
    );

    // Click Try again in pagination footer to fetch offset=24 and append remaining 6 books.
    await session.evaluate(`document.querySelector('[data-pagination-footer] button').click()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 30 && document.querySelector('[data-pagination-footer]') === null`,
      "all 30 semantic results loaded and pagination footer hidden",
    );

    // With every result loaded, copy works and reports visibly, here as a failure.
    await session.evaluate(`Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined })`);
    await session.evaluate(`document.querySelector('[data-shortlist-copy-checklist-btn]').click()`);
    await waitForCondition(
      `document.querySelector('[data-shortlist-checklist-status]')?.textContent?.includes('Copy failed.') && document.querySelector('[data-shortlist-checklist-partial]') === null`,
      "visible copy failure message",
    );

    const page2Request = recommendationsRequests.find((q) => q.includes("offset=24"));
    expect(page2Request).toBeTruthy();
    expect(page2Request).toContain("status=saved");
    expect(page2Request).toContain("search_mode=semantic");
    expect(page2Request).toContain("limit=24");
  }, 30_000);

  it("renders InlineAlert and working Try again button when initial Shortlist semantic query returns HTTP 503", async () => {
    recommendationsRequests.length = 0;
    failNextInitial = true;
    failNextPage2 = false;
    holdNextRequest = false;

    await session.evaluate(`window.__mountReader()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 30`,
      "initial 30 saved books rendered",
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-semantic-search-toggle]').click();
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      input.value = "haunting sea voyage";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForCondition(
      `document.querySelector('[data-empty-view-retry="saved"]') !== null && document.body.textContent.includes('Semantic search service temporarily unavailable.') && !document.body.textContent.includes('No shortlist books match these filters')`,
      "inline error alert and Try again button rendered on 503",
    );

    // Click Try again and verify recovery.
    await session.evaluate(`document.querySelector('[data-empty-view-retry="saved"]').click()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 24 && document.querySelector('[data-empty-view-retry="saved"]') === null`,
      "shortlist semantic results restored after Try again",
    );
  }, 30_000);

  it("forwards owned_only and book_format to /api/recommendations and applies optimistic card edits immediately", async () => {
    recommendationsRequests.length = 0;
    failNextInitial = false;
    failNextPage2 = false;
    holdNextRequest = false;

    await session.evaluate(`window.__mountReader()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 30`,
      "initial 30 saved books rendered",
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-semantic-search-toggle]').click();
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      input.value = "atmospheric mystery";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 24`,
      "initial semantic search results rendered",
    );

    await session.evaluate(`document.querySelector('[data-shortlist-filter-menu]').click()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-shortlist-filter-option="availability"]'))`,
      "availability filter option",
    );
    await session.evaluate(`document.querySelector('[data-shortlist-filter-option="availability"]').click()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-shortlist-owned-only]'))`,
      "availability filter shown",
    );
    await session.evaluate(`document.querySelector('[data-shortlist-filter-option="format"]').click()`);
    // Toggle Owned only -> should request owned_only=true and return only 15 owned books.
    await session.evaluate(`document.querySelector('[data-shortlist-owned-only]').click()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 15`,
      "owned-only semantic results rendered (15 books)",
    );
    const ownedReq = recommendationsRequests.at(-1) ?? "";
    expect(ownedReq).toContain("owned_only=true");
    expect(ownedReq).toContain("search_mode=semantic");

    // Select Audiobook format -> should request owned_only=true&book_format=audiobook and return only 5 matching books.
    await session.evaluate(`(() => {
      const select = [...document.querySelectorAll('select')].find((el) =>
        [...el.options].some((o) => o.value === 'audiobook') &&
        [...el.options].some((o) => o.textContent === 'Any format')
      );
      select.value = 'audiobook';
      select.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 5`,
      "owned + audiobook semantic results rendered (5 books)",
    );
    const ownedAudioReq = recommendationsRequests.at(-1) ?? "";
    expect(ownedAudioReq).toContain("owned_only=true");
    expect(ownedAudioReq).toContain("book_format=audiobook");

    // Optimistic card edit: toggle Owned off on the first visible card -> leaves the list immediately (5 -> 4).
    await session.evaluate(`(async () => {
      ${OPEN_BOOK_DETAILS}
      const firstCard = document.querySelector('article[data-book-card]');
      await openDetails(firstCard.dataset.bookCard);
      const ownedBtn = [...firstCard.querySelectorAll('button')].find((b) =>
        (b.getAttribute('aria-label') || '').includes('Mark ') && (b.getAttribute('aria-label') || '').includes('as not owned')
      );
      ownedBtn.click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-book-details-close]').click();
    })()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 4`,
      "card removed immediately after optimistic owned toggle",
    );

    // Optimistic card edit: change Format on the next visible card from audiobook to print -> leaves the list immediately (4 -> 3).
    await session.evaluate(`(async () => {
      ${OPEN_BOOK_DETAILS}
      const firstCard = document.querySelector('article[data-book-card]');
      await openDetails(firstCard.dataset.bookCard);
      const formatSelect = firstCard.querySelector('[data-book-format-select]');
      formatSelect.value = 'print';
      formatSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 40));
      if (!document.querySelector('[data-book-details]')) throw new Error('Details closed mid-edit');
      document.querySelector('[data-book-details-close]').click();
    })()`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 3`,
      "card removed immediately after optimistic format change",
    );
    // The edited card is gone, so focus moves to the card that took its place.
    await waitForCondition(
      `document.activeElement?.getAttribute('data-card-action') === 'details'`,
      "focus handed to a remaining card",
    );
  }, 30_000);

  it("sends the award filter with semantic shortlist requests", async () => {
    recommendationsRequests.length = 0;
    failNextInitial = false;
    holdNextRequest = false;

    await session.evaluate(`window.__mountReader()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-shortlist-filter-menu]'))`,
      "shortlist filter row",
    );
    await session.evaluate(`document.querySelector('[data-shortlist-filter-menu]').click()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-shortlist-filter-option="awards"]'))`,
      "awards filter option",
    );
    await session.evaluate(`document.querySelector('[data-shortlist-filter-option="awards"]').click()`);
    await waitForCondition(
      `Boolean(document.querySelector('input[data-award-filter="saved"]'))`,
      "awards filter shown",
    );
    await session.evaluate(`(() => {
      const award = document.querySelector('input[data-award-filter="saved"]');
      award.value = "Zebra";
      award.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-semantic-search-toggle]').click();
      const input = document.querySelector('input[aria-label="Search shortlist"]');
      input.value = "cozy wintry mood";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await expect
      .poll(() => new URLSearchParams(recommendationsRequests.at(-1) ?? "").get("award"))
      .toBe("Zebra");
  }, 30_000);
});
