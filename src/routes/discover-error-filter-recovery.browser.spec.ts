import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Discover run errors stay intact during filter edits and resume after retry", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];
  let scenario:
    | "refresh"
    | "initial"
    | "filtered"
    | "source-filtered-retry"
    | "source-ssr-failed" = "refresh";
  let unfilteredAttempt = 0;
  let sourceSearchAttempt = 0;
  let sourcePaginationAttempt = 0;

  async function waitForCondition(expression: string, label: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + 5000;
      while (Date.now() < deadline) {
        if (${expression}) return true;
        await new Promise((resolve) => setTimeout(resolve, 20));
      }
      return Boolean(${expression});
    })()`);
    expect(ok, `Timed out waiting for: ${label}`).toBe(true);
  }

  const makeBook = (
    id: number,
    title: string,
    opts: {
      genres?: string[];
      score?: number;
      status?: string;
      runId?: string;
    } = {},
  ) => ({
    id,
    title,
    author: `Author ${id}`,
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    genres: opts.genres ?? ["Science Fiction"],
    series_label: null,
    score: opts.score ?? 92,
    metadata_confidence: 0.95,
    explanation: ["High reader affinity"],
    reason: "High reader affinity",
    status: opts.status ?? "recommended",
    recommendation_run_id:
      (opts.status ?? "recommended") === "recommended"
        ? (opts.runId ?? "run-ssr-1")
        : "",
  });

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_discover_error_filter_entry.svelte.ts",
      files: {
        "src/routes/__virtual_discover_error_filter_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const makeBook = (
            id: number,
            title: string,
            genres: string[] = ["Science Fiction"],
            runId = "run-ssr-1",
          ) => ({
            id,
            title,
            author: "Author " + id,
            synopsis: "Synopsis for " + title,
            cover_url: "",
            source_url: "https://books.example/" + id,
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-04-01",
            published_kind: "published",
            genres,
            series_label: null,
            score: 94,
            metadata_confidence: 0.95,
            explanation: ["High reader affinity"],
            reason: "High reader affinity",
            status: "recommended",
            recommendation_run_id: runId,
          });

          const buildReaderData = (overrides: Record<string, unknown> = {}) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-discover-err-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-ssr-1",
            books: [
              makeBook(101, "Starter Romance", ["Romance"], "run-ssr-1"),
              makeBook(102, "Starter SciFi", ["Science Fiction"], "run-ssr-1"),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Mystery", "Romance", "Science Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: 0,
            candidateCount: 25,
            acceptedCandidateCount: 25,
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
            sources: [
              {
                id: 7,
                name: "Speculative Review",
                label: "Speculative Review",
                url: "https://example.org/feed.xml",
                kind: "web",
                lifecycle: "permanent",
                enabled: 1,
                is_default: 0,
                is_custom: 1,
                last_scanned_at: "2026-06-01T10:00:00Z",
                last_status: "ok",
                filters: { include_genres: [], exclude_genres: [] },
              },
            ],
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
            ...overrides,
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(
            overrides: Record<string, unknown> = {},
            mountUrl = "http://bookward.test/?view=discover",
          ) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildReaderData(overrides);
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
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          if (req.method === "POST" && req.url.search.includes("/decide")) {
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: "Saved.",
                  job_id: "11111111-1111-4111-8111-111111111111",
                  delta: {
                    books: [{ id: 101, status: "saved" }],
                  },
                },
              }),
            };
          }

          if (req.url.pathname.startsWith("/api/jobs/")) {
            return {
              status: 200,
              body: JSON.stringify({
                id: "11111111-1111-4111-8111-111111111111",
                kind: "score",
                status: "complete",
                result: { scored: 4 },
              }),
            };
          }

          if (req.url.pathname === "/api/recommendations") {
            const fullPath = req.url.pathname + req.url.search;
            recommendationsRequests.push(fullPath);
            const search = req.url.searchParams.get("search") ?? "";
            const genre = req.url.searchParams.get("genre") ?? "";
            const sourceId = req.url.searchParams.get("source_id") ?? "";
            const offset = Number(req.url.searchParams.get("offset") ?? "0");
            const isFiltered = Boolean(search || genre || sourceId);

            if (scenario === "source-filtered-retry") {
              if (!isFiltered) {
                return {
                  status: 200,
                  headers: {
                    "x-bookward-has-more": "false",
                    "x-bookward-recommendation-run": "run-unexpected-unfiltered",
                  },
                  body: JSON.stringify({
                    items: [
                      makeBook(999, "Unexpected Unfiltered Book", {
                        runId: "run-unexpected-unfiltered",
                      }),
                    ],
                    has_more: false,
                    recommendation_run_id: "run-unexpected-unfiltered",
                  }),
                };
              }
              if (search.toLowerCase() === "orbit") {
                if (offset === 0) {
                  sourceSearchAttempt += 1;
                  if (sourceSearchAttempt === 1) {
                    return {
                      status: 503,
                      body: JSON.stringify({
                        detail: "Source search temporarily unavailable",
                      }),
                    };
                  }
                  return {
                    status: 200,
                    headers: {
                      "x-bookward-has-more": "true",
                      "x-bookward-recommendation-run": "run-source-search-1",
                    },
                    body: JSON.stringify({
                      items: [
                        makeBook(410, "Orbital Source Result Page 1", {
                          runId: "run-source-search-1",
                        }),
                      ],
                      has_more: true,
                      recommendation_run_id: "run-source-search-1",
                    }),
                  };
                }
                return {
                  status: 200,
                  headers: {
                    "x-bookward-has-more": "false",
                    "x-bookward-recommendation-run": "run-source-search-1",
                  },
                  body: JSON.stringify({
                    items: [
                      makeBook(411, "Orbital Source Result Page 2", {
                        runId: "run-source-search-1",
                      }),
                    ],
                    has_more: false,
                    recommendation_run_id: "run-source-search-1",
                  }),
                };
              }
              if (sourceId === "7" && offset > 0) {
                sourcePaginationAttempt += 1;
                if (sourcePaginationAttempt === 1) {
                  return {
                    status: 503,
                    body: JSON.stringify({
                      detail: "Source pagination temporarily unavailable",
                    }),
                  };
                }
                if (offset === 1) {
                  return {
                    status: 200,
                    headers: {
                      "x-bookward-has-more": "true",
                      "x-bookward-recommendation-run": "run-source-7",
                    },
                    body: JSON.stringify({
                      items: [
                        makeBook(402, "Source Slice Page 2", {
                          runId: "run-source-7",
                        }),
                      ],
                      has_more: true,
                      recommendation_run_id: "run-source-7",
                    }),
                  };
                }
                return {
                  status: 200,
                  headers: {
                    "x-bookward-has-more": "false",
                    "x-bookward-recommendation-run": "run-source-7",
                  },
                  body: JSON.stringify({
                    items: [
                      makeBook(403, "Source Slice Page 3", {
                        runId: "run-source-7",
                      }),
                    ],
                    has_more: false,
                    recommendation_run_id: "run-source-7",
                  }),
                };
              }
            }

            if (scenario === "source-ssr-failed") {
              if (sourceId === "7") {
                return {
                  status: 503,
                  body: JSON.stringify({
                    detail: "SSR source slice fetch failed",
                  }),
                };
              }
              return {
                status: 200,
                headers: {
                  "x-bookward-has-more": "false",
                  "x-bookward-recommendation-run": "run-unfiltered-after-clear",
                },
                body: JSON.stringify({
                  items: [
                    makeBook(501, "Unfiltered Book After Clearing Source", {
                      runId: "run-unfiltered-after-clear",
                    }),
                  ],
                  has_more: false,
                  recommendation_run_id: "run-unfiltered-after-clear",
                }),
              };
            }

            if (!isFiltered) {
              unfilteredAttempt += 1;
              if (scenario === "refresh" && unfilteredAttempt === 1) {
                return {
                  status: 503,
                  body: JSON.stringify({
                    detail: "Refresh temporarily unavailable",
                  }),
                };
              }
              if (scenario === "initial" && unfilteredAttempt === 1) {
                return {
                  status: 503,
                  body: JSON.stringify({
                    detail: "Initial recommendations unavailable",
                  }),
                };
              }
              const runId =
                scenario === "refresh" ? "run-refresh-2" : "run-initial-2";
              const items = [
                makeBook(201, "Fresh Unfiltered Pick", {
                  genres: ["Science Fiction"],
                  runId,
                }),
              ];
              return {
                status: 200,
                headers: {
                  "x-bookward-has-more": "false",
                  "x-bookward-recommendation-run": runId,
                },
                body: JSON.stringify({
                  items,
                  has_more: false,
                  recommendation_run_id: runId,
                }),
              };
            }

            if (scenario === "filtered" && search.toLowerCase() === "broken") {
              return {
                status: 503,
                body: JSON.stringify({
                  detail: "Filtered search failed",
                }),
              };
            }

            const matchedId = search.toLowerCase().includes("hyperion")
              ? 303
              : search.toLowerCase().includes("foundation")
                ? 302
                : search.toLowerCase().includes("working")
                  ? 304
                  : 301;
            const matchedTitle =
              matchedId === 303
                ? "Hyperion Cantos"
                : matchedId === 302
                  ? "Foundation"
                  : matchedId === 304
                    ? "Working Filter Result"
                    : "Dune Messiah";
            const runId =
              scenario === "refresh"
                ? "run-refresh-2"
                : scenario === "initial"
                  ? "run-initial-2"
                  : "run-ssr-1";
            return {
              status: 200,
              headers: {
                "x-bookward-has-more": "false",
                "x-bookward-recommendation-run": runId,
              },
              body: JSON.stringify({
                items: [
                  makeBook(matchedId, matchedTitle, {
                    genres: [genre || "Science Fiction"],
                    runId,
                  }),
                ],
                has_more: false,
                recommendation_run_id: runId,
              }),
            };
          }

          return null;
        },
      },
    );

    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("keeps refresh run errors and retry controls intact during search/genre edits, then runs pending filters on retry", async () => {
    scenario = "refresh";
    unfilteredAttempt = 0;
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="101"]'))`,
      "initial Discover card 101",
    );

    // Save card 101 to complete a score job and trigger startOrRefreshDiscoverRun(true), which fails with 503.
    await session.evaluate(`(() => {
      document.querySelector('[data-book-card="101"] [data-card-action="save"]').click();
    })()`);

    await waitForCondition(
      `(document.body.textContent || "").includes("Refresh temporarily unavailable")`,
      "refresh error alert",
    );

    expect(recommendationsRequests).toEqual([
      "/api/recommendations?status=recommended&limit=24&offset=0",
    ]);

    // Edit search and genre while refresh retry mode is active.
    await session.evaluate(`(() => {
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = "dune";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await session.evaluate(
      `new Promise((resolve) => setTimeout(resolve, 350))`,
    );

    const stateAfterSearchEdit = await session.evaluate<{
      hasError: boolean;
      hasRetryButton: boolean;
      hasFalseEmpty: boolean;
    }>(`(() => {
      const text = document.body.textContent || "";
      const retryBtn = document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button');
      return {
        hasError: text.includes("Refresh temporarily unavailable"),
        hasRetryButton: Boolean(retryBtn && (retryBtn.textContent || "").includes("Try again")),
        hasFalseEmpty: text.includes("No books match these filters"),
      };
    })()`);

    expect(stateAfterSearchEdit.hasError).toBe(true);
    expect(stateAfterSearchEdit.hasRetryButton).toBe(true);
    expect(stateAfterSearchEdit.hasFalseEmpty).toBe(false);
    expect(recommendationsRequests).toHaveLength(1);

    // Edit genre filter as well; error and retry controls must stay visible and no filtered request may fire.
    await session.evaluate(`(() => {
      const genreSelect = Array.from(document.querySelectorAll("select")).find((sel) =>
        Array.from(sel.options).some((opt) => opt.value === "Science Fiction"),
      );
      genreSelect.value = "Science Fiction";
      genreSelect.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);

    await session.evaluate(
      `new Promise((resolve) => setTimeout(resolve, 350))`,
    );

    const stateAfterGenreEdit = await session.evaluate<{
      hasError: boolean;
      hasRetryButton: boolean;
      hasFalseEmpty: boolean;
    }>(`(() => {
      const text = document.body.textContent || "";
      const retryBtn = document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button');
      return {
        hasError: text.includes("Refresh temporarily unavailable"),
        hasRetryButton: Boolean(retryBtn && (retryBtn.textContent || "").includes("Try again")),
        hasFalseEmpty: text.includes("No books match these filters"),
      };
    })()`);

    expect(stateAfterGenreEdit.hasError).toBe(true);
    expect(stateAfterGenreEdit.hasRetryButton).toBe(true);
    expect(stateAfterGenreEdit.hasFalseEmpty).toBe(false);
    expect(recommendationsRequests).toHaveLength(1);

    // Click Try again -> refresh recovers and automatically runs the pending filtered query.
    await session.evaluate(`(() => {
      const retryBtn = document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button');
      retryBtn.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="301"]'))`,
      "filtered card 301 after refresh retry",
    );

    expect(
      recommendationsRequests.some(
        (url) =>
          url.includes("search=dune") && url.includes("genre=Science+Fiction"),
      ),
    ).toBe(true);

    // Subsequent searches continue working normally after recovery.
    await session.evaluate(`(() => {
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = "hyperion";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="303"]'))`,
      "subsequent filtered card 303",
    );

    expect(
      recommendationsRequests.some((url) => url.includes("search=hyperion")),
    ).toBe(true);
  });

  it("keeps initial run errors intact without unfiltered refetches on input, then runs pending filters after retry", async () => {
    scenario = "initial";
    unfilteredAttempt = 0;
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader({
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: true,
      });
    })()`);

    await waitForCondition(
      `(document.body.textContent || "").includes("Initial recommendations unavailable")`,
      "initial run error alert",
    );

    expect(recommendationsRequests).toEqual([
      "/api/recommendations?status=recommended&limit=24&offset=0",
    ]);

    // Edit search and genre while initial retry mode is active.
    await session.evaluate(`(() => {
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = "foundation";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
      const genreSelect = Array.from(document.querySelectorAll("select")).find((sel) =>
        Array.from(sel.options).some((opt) => opt.value === "Science Fiction"),
      );
      genreSelect.value = "Science Fiction";
      genreSelect.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);

    await session.evaluate(
      `new Promise((resolve) => setTimeout(resolve, 350))`,
    );

    // Must not re-fire unfiltered initial fetch or hide the retry button.
    expect(recommendationsRequests).toEqual([
      "/api/recommendations?status=recommended&limit=24&offset=0",
    ]);

    const stateDuringInitialError = await session.evaluate<{
      hasError: boolean;
      hasRetryButton: boolean;
      hasFalseEmpty: boolean;
    }>(`(() => {
      const text = document.body.textContent || "";
      const retryBtn = document.querySelector('[data-empty-view-retry="discover"]');
      return {
        hasError: text.includes("Initial recommendations unavailable"),
        hasRetryButton: Boolean(retryBtn && (retryBtn.textContent || "").includes("Try again")),
        hasFalseEmpty: text.includes("No books match these filters"),
      };
    })()`);

    expect(stateDuringInitialError.hasError).toBe(true);
    expect(stateDuringInitialError.hasRetryButton).toBe(true);
    expect(stateDuringInitialError.hasFalseEmpty).toBe(false);

    // Retry recovers the initial run, and the reactive filter effect runs the pending filter.
    await session.evaluate(`(() => {
      document.querySelector('[data-empty-view-retry="discover"]').click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="302"]'))`,
      "filtered card 302 after initial retry",
    );

    expect(
      recommendationsRequests.some(
        (url) =>
          url.includes("search=foundation") &&
          url.includes("genre=Science+Fiction"),
      ),
    ).toBe(true);
  });

  it("preserves filtered error on trailing whitespace and clears it when editing to a new filter key", async () => {
    scenario = "filtered";
    unfilteredAttempt = 0;
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="101"]'))`,
      "healthy Discover card 101",
    );

    // Trigger a filtered error for "broken".
    await session.evaluate(`(() => {
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = "broken";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForCondition(
      `(document.body.textContent || "").includes("Filtered search failed")`,
      "filtered error alert",
    );

    const requestCountAfterFilteredError = recommendationsRequests.length;

    // Appending trailing whitespace keeps the same activeDiscoverFilterKey, so the error stays visible.
    await session.evaluate(`(() => {
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = "broken ";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await session.evaluate(
      `new Promise((resolve) => setTimeout(resolve, 350))`,
    );

    const errorAfterWhitespace = await session.evaluate<boolean>(
      `(document.body.textContent || "").includes("Filtered search failed")`,
    );
    expect(errorAfterWhitespace).toBe(true);
    expect(recommendationsRequests).toHaveLength(requestCountAfterFilteredError);

    // Changing to a new filter key clears the error and fetches the new results.
    await session.evaluate(`(() => {
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = "working";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="304"]'))`,
      "filtered card 304 after new filter key",
    );

    const errorAfterNewKey = await session.evaluate<boolean>(
      `(document.body.textContent || "").includes("Filtered search failed")`,
    );
    expect(errorAfterNewKey).toBe(false);
  });

  it("retries failed filtered pagination and filtered search on /?source=<id> without getting stuck in loading", async () => {
    scenario = "source-filtered-retry";
    unfilteredAttempt = 0;
    sourceSearchAttempt = 0;
    sourcePaginationAttempt = 0;
    recommendationsRequests.length = 0;

    const initialSourceBook = makeBook(401, "Source Slice Page 1", {
      runId: "run-source-7",
    });

    await session.evaluate(`(() => {
      window.__mountReader(
        {
          recommendation_run_id: "",
          books: [],
          recommendations_has_more: false,
          discover_source_slice: {
            source_id: 7,
            items: [${JSON.stringify(initialSourceBook)}],
            has_more: true,
            recommendation_run_id: "run-source-7",
          },
          discover_source_notice: null,
        },
        "http://bookward.test/?source=7",
      );
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="401"]'))`,
      "SSR hydrated source card 401",
    );

    // 1. Trigger filtered pagination (via Load more button if sentinel has not already intersected) -> fails with 503.
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-pagination-footer] button');
      if (btn && (btn.textContent || "").includes("Load more")) {
        btn.click();
      }
    })()`);

    await waitForCondition(
      `(document.body.textContent || "").includes("Source pagination temporarily unavailable")`,
      "filtered pagination error banner",
    );

    // Click Try again -> must retry filtered pagination (source_id=7&offset=1), clear loading, and render card 402.
    await session.evaluate(`(() => {
      const retryBtn = document.querySelector('[data-discover-footer-retry], [data-empty-view-retry="discover"], [data-pagination-footer] button');
      retryBtn.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="402"]'))`,
      "filtered pagination card 402 after Try again",
    );

    expect(
      recommendationsRequests.some((url) => !url.includes("source_id=7")),
    ).toBe(false);
    expect(
      await session.evaluate<boolean>(
        `(document.body.textContent || "").includes("Searching recommendations")`,
      ),
    ).toBe(false);

    // Subsequent Load more still works after Try again succeeds (click if sentinel has not already loaded card 403).
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-pagination-footer] button');
      if (btn && (btn.textContent || "").includes("Load more")) {
        btn.click();
      }
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="403"]'))`,
      "filtered pagination card 403 after second Load more",
    );

    // 2. Run a filtered search on /?source=7 -> fails with 503.
    await session.evaluate(`(() => {
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = "orbit";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForCondition(
      `(document.body.textContent || "").includes("Source search temporarily unavailable")`,
      "filtered search error banner",
    );

    // Click Try again -> must retry filtered search (source_id=7&search=orbit), clear loading, and render card 410.
    await session.evaluate(`(() => {
      const retryBtn = document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button');
      retryBtn.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="410"]'))`,
      "filtered search card 410 after Try again",
    );

    expect(
      recommendationsRequests.some((url) => !url.includes("source_id=7")),
    ).toBe(false);
    expect(
      await session.evaluate<boolean>(
        `(document.body.textContent || "").includes("Searching recommendations")`,
      ),
    ).toBe(false);

    // Load more works for the recovered filtered search as well.
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-pagination-footer] button');
      if (btn && (btn.textContent || "").includes("Load more")) {
        btn.click();
      }
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="411"]'))`,
      "filtered search card 411 after Load more",
    );
  });

  it("starts an unfiltered Discover run when clearing the source filter after a failed SSR source fetch", async () => {
    scenario = "source-ssr-failed";
    unfilteredAttempt = 0;
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader(
        {
          recommendation_run_id: "",
          books: [],
          recommendations_has_more: false,
          recommendedCandidateCount: 0,
          discover_source_slice: null,
          discover_source_notice: null,
        },
        "http://bookward.test/?source=7",
      );
    })()`);

    await waitForCondition(
      `(document.body.textContent || "").includes("SSR source slice fetch failed")`,
      "client source fetch error after failed SSR source slice",
    );

    // While source filter is active, no unfiltered run should have been triggered.
    expect(
      recommendationsRequests.every((url) => url.includes("source_id=7")),
    ).toBe(true);

    // Clear the source filter via the Clear source button (or source select).
    await session.evaluate(`(() => {
      const clearBtn = Array.from(document.querySelectorAll("button")).find((el) =>
        (el.textContent || "").includes("Clear source"),
      );
      if (clearBtn) {
        clearBtn.click();
        return;
      }
      const sourceSelect = Array.from(document.querySelectorAll("select")).find((el) =>
        Array.from(el.options).some((opt) => opt.textContent?.includes("Speculative Review")),
      );
      sourceSelect.value = "";
      sourceSelect.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-book-card="501"]'))`,
      "unfiltered book 501 after clearing source filter",
    );

    const stateAfterClear = await session.evaluate<{
      hasBook: boolean;
      hasCaughtUp: boolean;
    }>(`(() => {
      const text = document.body.textContent || "";
      return {
        hasBook: text.includes("Unfiltered Book After Clearing Source"),
        hasCaughtUp: text.includes("You are all caught up"),
      };
    })()`);

    expect(stateAfterClear.hasBook).toBe(true);
    expect(stateAfterClear.hasCaughtUp).toBe(false);
    expect(
      recommendationsRequests.some((url) => !url.includes("source_id=")),
    ).toBe(true);
  });
});
