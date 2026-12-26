import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  OPEN_BOOK_DETAILS,
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Discover content warning reconciliation, offset accuracy, refill, and badge clearing", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];
  const overviewRequests: string[] = [];
  const contentWarningPutRequests: Array<{
    bookId: number;
    content_warnings: string | null;
  }> = [];
  let contentWarningTermsState: Array<{ key: string; name: string }> = [];
  let contentWarningModeState: "flag" | "hide" = "flag";
  let bookNotesState: Record<number, string | null> = {};
  let scenario:
    | "filtered-load-more"
    | "drained-filtered"
    | "clear-final-term"
    | "relax-hide-mode"
    | "shortlist-note-clear-unhide" = "filtered-load-more";

  async function waitForCondition(expression: string, label: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + 5000;
      while (Date.now() < deadline) {
        if (${expression}) return true;
        await new Promise((resolve) => setTimeout(resolve, 20));
      }
      return Boolean(${expression});
    })()`);
    if (!ok) {
      const debugText = await session.evaluate<string>(
        `JSON.stringify({ href: location.href, text: document.body.innerText.slice(0, 600) })`,
      );
      expect(ok, `Timed out waiting for: ${label}\nPage: ${debugText}`).toBe(
        true,
      );
    }
  }

  const makeBook = (
    id: number,
    title: string,
    author: string,
    opts: {
      synopsis?: string;
      genres?: string[];
      score?: number;
      status?: string;
      runId?: string;
      content_warnings?: string | null;
      matched_content_warnings?: string[];
    } = {},
  ) => ({
    id,
    title,
    author,
    synopsis: opts.synopsis ?? `Synopsis for ${title}`,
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
    score: opts.score ?? 94,
    metadata_confidence: 0.95,
    explanation: ["High reader affinity"],
    reason: "High reader affinity",
    status: opts.status ?? "recommended",
    content_warnings: opts.content_warnings ?? null,
    matched_content_warnings: opts.matched_content_warnings ?? [],
    recommendation_run_id:
      (opts.status ?? "recommended") === "recommended"
        ? (opts.runId ?? "run-ssr-1")
        : "",
  });

  async function addContentWarningTermInSettings(termName: string) {
    await waitForCondition(
      `Boolean(document.getElementById('settings-content-warning-input'))`,
      "Content warning term input visible in Settings",
    );
    const submitted = await session.evaluate<boolean>(`(() => {
      const input = document.getElementById('settings-content-warning-input');
      const form = input?.closest('form');
      if (!(input instanceof HTMLInputElement) || !(form instanceof HTMLFormElement)) {
        return false;
      }
      input.value = ${JSON.stringify(termName)};
      input.dispatchEvent(new Event('input', { bubbles: true }));
      form.requestSubmit();
      return true;
    })()`);
    expect(submitted, `Expected to submit content warning term ${termName}`).toBe(
      true,
    );
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_discover_cw_reconcile_entry.svelte.ts",
      files: {
        "src/routes/__virtual_discover_cw_reconcile_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const buildReaderData = (overrides: Record<string, unknown> = {}) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-discover-cw-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-ssr-1",
            books: [],
            recommendations_has_more: true,
            recommendation_genres: ["Fantasy", "Science Fiction"],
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
              followed_authors: [],
              muted_authors: [],
              muted_series: [],
              muted_genres: [],
              content_warning_terms: [],
              content_warning_mode: "flag",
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
            const base = buildReaderData();
            liveData.value = {
              ...base,
              ...overrides,
              profile: {
                ...base.profile,
                ...((overrides.profile as Record<string, unknown>) ?? {}),
              },
            };
            window.history.replaceState({}, "", mountUrl);
            setHarnessPage({
              url: new URL(mountUrl),
              shallow: null,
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
            __navigateTo: async (urlStr: string) => {
              await goto(urlStr, { shallow: true, replaceState: true });
              flushSync();
            },
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          const cwPutMatch = req.url.pathname.match(
            /^\/api\/recommendations\/(\d+)\/content-warnings$/,
          );
          if (req.method === "PUT" && cwPutMatch) {
            const bookId = Number(cwPutMatch[1]);
            const parsed = JSON.parse(req.postData ?? "{}") as {
              content_warnings?: string | null;
            };
            const value =
              typeof parsed.content_warnings === "string" &&
              parsed.content_warnings.trim()
                ? parsed.content_warnings.trim()
                : null;
            bookNotesState[bookId] = value;
            contentWarningPutRequests.push({
              bookId,
              content_warnings: value,
            });
            return {
              status: 200,
              body: JSON.stringify({ content_warnings: value }),
            };
          }

          if (
            req.method === "POST" &&
            req.url.search.includes("/addContentWarning")
          ) {
            const termMatch = req.postData?.match(
              /name="term"\r?\n\r?\n([^\r\n]+)/,
            );
            const rawName = termMatch?.[1]?.trim() ?? "";
            const key = rawName.toLowerCase();
            if (
              key &&
              !contentWarningTermsState.some((entry) => entry.key === key)
            ) {
              contentWarningTermsState = [
                ...contentWarningTermsState,
                { key, name: rawName },
              ];
            }
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Added content warning term ${rawName}.`,
                  delta: {
                    profile: {
                      content_warning_terms: contentWarningTermsState,
                      content_warning_mode: contentWarningModeState,
                    },
                  },
                },
              }),
            };
          }

          if (
            req.method === "POST" &&
            req.url.search.includes("/removeContentWarning")
          ) {
            const keyMatch = req.postData?.match(
              /name="key"\r?\n\r?\n([^\r\n]+)/,
            );
            const removedKey = keyMatch?.[1]?.trim() ?? "";
            contentWarningTermsState = contentWarningTermsState.filter(
              (entry) => entry.key !== removedKey,
            );
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Removed content warning term.`,
                  delta: {
                    profile: {
                      content_warning_terms: contentWarningTermsState,
                      content_warning_mode: contentWarningModeState,
                    },
                  },
                },
              }),
            };
          }

          if (
            req.method === "POST" &&
            req.url.search.includes("/setContentWarningMode")
          ) {
            const modeMatch = req.postData?.match(
              /name="mode"\r?\n\r?\n([^\r\n]+)/,
            );
            const nextMode =
              modeMatch?.[1]?.trim() === "hide" ? "hide" : "flag";
            contentWarningModeState = nextMode;
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Content warning mode updated to ${nextMode}.`,
                  delta: {
                    profile: {
                      content_warning_mode: contentWarningModeState,
                    },
                  },
                },
              }),
            };
          }

          if (req.url.pathname === "/api/overview") {
            const urlKey = `${req.url.pathname}${req.url.search}`;
            overviewRequests.push(urlKey);
            const view = req.url.searchParams.get("view") ?? "";

            if (view === "discover" && scenario === "relax-hide-mode") {
              const hasWarTerm = contentWarningTermsState.some(
                (entry) => entry.key === "war",
              );
              const hideWar = contentWarningModeState === "hide" && hasWarTerm;
              const books = hideWar
                ? [
                    makeBook(402, "Always Visible Book", "Becky Chambers", {
                      runId: "run-relaxed-1",
                    }),
                  ]
                : [
                    makeBook(401, "Previously Hidden Book", "Tamsyn Muir", {
                      synopsis: "A gripping chronicle of interstellar war.",
                      matched_content_warnings: hasWarTerm ? ["War"] : [],
                      runId: "run-relaxed-1",
                    }),
                    makeBook(402, "Always Visible Book", "Becky Chambers", {
                      runId: "run-relaxed-1",
                    }),
                  ];
              return {
                status: 200,
                body: JSON.stringify({
                  books,
                  recommendations_has_more: false,
                  recommendation_run_id: "run-relaxed-1",
                  recommendation_genres: ["Fantasy", "Science Fiction"],
                }),
              };
            }

            if (
              view === "discover" &&
              scenario === "shortlist-note-clear-unhide"
            ) {
              return {
                status: 200,
                body: JSON.stringify({
                  books: [
                    makeBook(502, "Refreshed Discover Book", "Becky Chambers", {
                      runId: "run-note-clear-1",
                    }),
                  ],
                  recommendations_has_more: false,
                  recommendation_run_id: "run-note-clear-1",
                  recommendation_genres: ["Fantasy", "Science Fiction"],
                }),
              };
            }

            return {
              status: 200,
              body: JSON.stringify({
                books: [],
                recommendations_has_more: false,
                recommendation_run_id: "run-ssr-1",
                recommendation_genres: ["Fantasy", "Science Fiction"],
              }),
            };
          }

          if (req.url.pathname === "/api/recommendations") {
            const urlKey = `${req.url.pathname}${req.url.search}`;
            recommendationsRequests.push(urlKey);
            const offset = Number(req.url.searchParams.get("offset") ?? "0");
            const genre = req.url.searchParams.get("genre") ?? "";

            if (
              scenario === "filtered-load-more" &&
              genre === "Science Fiction"
            ) {
              const hideWar =
                contentWarningModeState === "hide" &&
                contentWarningTermsState.some((entry) => entry.key === "war");
              const pool = hideWar
                ? [
                    makeBook(102, "SciFi To Keep", "Becky Chambers", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-1",
                    }),
                    makeBook(103, "Next SciFi Book", "Ursula K. Le Guin", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-1",
                    }),
                    makeBook(104, "Final SciFi Book", "Octavia Butler", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-1",
                    }),
                  ]
                : [
                    makeBook(101, "SciFi To Hide", "Tamsyn Muir", {
                      synopsis: "A chronicle of interstellar war.",
                      genres: ["Science Fiction"],
                      runId: "run-filtered-1",
                    }),
                    makeBook(102, "SciFi To Keep", "Becky Chambers", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-1",
                    }),
                    makeBook(103, "Next SciFi Book", "Ursula K. Le Guin", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-1",
                    }),
                    makeBook(104, "Final SciFi Book", "Octavia Butler", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-1",
                    }),
                  ];
              const slice = pool.slice(offset, offset + 2);
              const hasMore = offset + slice.length < pool.length;
              return {
                status: 200,
                headers: {
                  "x-bookward-has-more": String(hasMore),
                  "x-bookward-recommendation-run": "run-filtered-1",
                },
                body: JSON.stringify({
                  items: slice,
                  has_more: hasMore,
                  recommendation_run_id: "run-filtered-1",
                }),
              };
            }

            if (
              scenario === "drained-filtered" &&
              genre === "Science Fiction"
            ) {
              const hideWar =
                contentWarningModeState === "hide" &&
                contentWarningTermsState.some((entry) => entry.key === "war");
              const pool = hideWar
                ? [
                    makeBook(202, "Refilled SciFi Book", "Becky Chambers", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-2",
                    }),
                  ]
                : [
                    makeBook(201, "Only SciFi Book", "Tamsyn Muir", {
                      synopsis: "A novel about interstellar war.",
                      genres: ["Science Fiction"],
                      runId: "run-filtered-2",
                    }),
                    makeBook(202, "Refilled SciFi Book", "Becky Chambers", {
                      genres: ["Science Fiction"],
                      runId: "run-filtered-2",
                    }),
                  ];
              const slice = pool.slice(offset, offset + 1);
              const hasMore = offset + slice.length < pool.length;
              return {
                status: 200,
                headers: {
                  "x-bookward-has-more": String(hasMore),
                  "x-bookward-recommendation-run": "run-filtered-2",
                },
                body: JSON.stringify({
                  items: slice,
                  has_more: hasMore,
                  recommendation_run_id: "run-filtered-2",
                }),
              };
            }

            return {
              status: 200,
              headers: {
                "x-bookward-has-more": "false",
                "x-bookward-recommendation-run": "run-ssr-1",
              },
              body: JSON.stringify({
                items: [],
                has_more: false,
                recommendation_run_id: "run-ssr-1",
              }),
            };
          }

          if (req.url.pathname === "/api/reading-history/scores") {
            return { status: 200, body: JSON.stringify({ scores: [] }) };
          }
          if (req.url.pathname === "/api/reading-history/started-series") {
            return { status: 200, body: JSON.stringify({ items: [] }) };
          }
          if (req.url.pathname === "/api/reading-history") {
            return { status: 200, body: JSON.stringify({ items: [] }) };
          }

          return null;
        },
      },
    );

    await session.loadBundle(bundle);
    await session.evaluate(`(() => {
      const style = document.createElement("style");
      style.textContent = "[data-book-card] { min-height: 950px; }";
      document.head.appendChild(style);
    })()`);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("prunes hidden books from filtered Discover and lowers filtered offset so Load more skips no unhidden recommendations", async () => {
    scenario = "filtered-load-more";
    recommendationsRequests.length = 0;
    contentWarningTermsState = [];
    contentWarningModeState = "hide";

    await session.evaluate(
      `window.__mountReader(${JSON.stringify({
        books: [
          makeBook(100, "Unfiltered Fantasy Book", "Ursula K. Le Guin", {
            genres: ["Fantasy"],
          }),
        ],
        recommendations_has_more: false,
        profile: {
          content_warning_terms: contentWarningTermsState,
          content_warning_mode: contentWarningModeState,
        },
      })}, "http://bookward.test/?view=discover&genre=Science+Fiction")`,
    );

    await waitForCondition(
      `document.body.innerText.includes("SciFi To Hide") && document.body.innerText.includes("SciFi To Keep")`,
      "Initial filtered Discover books rendered",
    );
    expect(recommendationsRequests).toHaveLength(1);

    // Add "War" term in Settings while Hide mode is active.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=settings")`,
    );
    await addContentWarningTermInSettings("War");
    await waitForCondition(
      `Boolean(document.querySelector('button[data-remove-content-warning="war"]'))`,
      "War warning term added in Settings",
    );

    // Return to filtered Discover -> SciFi To Hide must be pruned immediately without refetching, and SciFi To Keep stays.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=discover&genre=Science+Fiction")`,
    );
    await waitForCondition(
      `!document.body.innerText.includes("SciFi To Hide") && document.body.innerText.includes("SciFi To Keep")`,
      "Hidden book pruned from filtered Discover while unhidden book stays",
    );
    expect(recommendationsRequests).toHaveLength(1);

    // Click Load more -> must send offset=1 (2 initial - 1 pruned = 1), not offset=2.
    const clickedLoadMore = await session.evaluate<boolean>(`(() => {
      const btn = Array.from(document.querySelectorAll('button')).find((el) =>
        el.textContent?.includes('Load more'),
      );
      if (!(btn instanceof HTMLElement)) return false;
      btn.click();
      return true;
    })()`);
    expect(clickedLoadMore).toBe(true);

    await waitForCondition(
      `document.body.innerText.includes("Next SciFi Book")`,
      "Next unhidden SciFi book loaded without skipping",
    );

    expect(recommendationsRequests).toHaveLength(2);
    const loadMoreUrl = new URL(
      recommendationsRequests[1],
      "http://bookward.test",
    );
    expect(loadMoreUrl.searchParams.get("offset")).toBe("1");
  });

  it("refills a drained filtered Discover slice from offset=0 when Hide mode prunes the only visible book", async () => {
    scenario = "drained-filtered";
    recommendationsRequests.length = 0;
    contentWarningTermsState = [];
    contentWarningModeState = "hide";

    await session.evaluate(
      `window.__mountReader(${JSON.stringify({
        books: [
          makeBook(200, "Unfiltered Fantasy Book", "Ursula K. Le Guin", {
            genres: ["Fantasy"],
          }),
        ],
        recommendations_has_more: false,
        profile: {
          content_warning_terms: contentWarningTermsState,
          content_warning_mode: contentWarningModeState,
        },
      })}, "http://bookward.test/?view=discover&genre=Science+Fiction")`,
    );

    await waitForCondition(
      `document.body.innerText.includes("Only SciFi Book")`,
      "Only filtered SciFi book rendered",
    );
    expect(recommendationsRequests).toHaveLength(1);

    // Add "War" term in Settings to drain the filtered slice.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=settings")`,
    );
    await addContentWarningTermInSettings("War");
    await waitForCondition(
      `Boolean(document.querySelector('button[data-remove-content-warning="war"]'))`,
      "War term added in Settings",
    );

    // Return to filtered Discover -> drained slice reloads at offset=0 and displays Refilled SciFi Book.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=discover&genre=Science+Fiction")`,
    );
    await waitForCondition(
      `!document.body.innerText.includes("Only SciFi Book") && document.body.innerText.includes("Refilled SciFi Book") && !document.body.innerText.includes("You are all caught up")`,
      "Drained filtered Discover slice refilled cleanly",
    );

    expect(recommendationsRequests).toHaveLength(2);
    const refillUrl = new URL(
      recommendationsRequests[1],
      "http://bookward.test",
    );
    expect(refillUrl.searchParams.get("offset")).toBe("0");
  });

  it("clears stale server-hydrated content note badges across Discover, Shortlist, and Digest immediately when deleting the final warning term", async () => {
    scenario = "clear-final-term";
    recommendationsRequests.length = 0;
    overviewRequests.length = 0;
    contentWarningTermsState = [{ key: "war", name: "War" }];
    contentWarningModeState = "flag";

    const discoverBook = makeBook(301, "Discover War Book", "Tamsyn Muir", {
      synopsis: "A novel about interstellar war.",
      matched_content_warnings: ["War"],
      status: "recommended",
    });
    const shortlistBook = makeBook(302, "Shortlist War Book", "Becky Chambers", {
      synopsis: "A shortlist book about war.",
      matched_content_warnings: ["War"],
      status: "saved",
    });
    const digestBook = makeBook(303, "Digest War Book", "Ursula K. Le Guin", {
      synopsis: "A digest book about war.",
      matched_content_warnings: ["War"],
      status: "recommended",
    });

    await session.evaluate(
      `window.__mountReader(${JSON.stringify({
        books: [discoverBook, shortlistBook],
        recommendations_has_more: false,
        shortlistCount: 1,
        digestReview: {
          requested: true,
          period: "2026-W16",
          ids: [303],
          books: [digestBook],
        },
        profile: {
          content_warning_terms: contentWarningTermsState,
          content_warning_mode: contentWarningModeState,
        },
      })}, "http://bookward.test/?view=discover")`,
    );

    await waitForCondition(
      `Boolean(document.querySelector('[data-content-warning-badge="301"]'))`,
      "Discover card initially shows content warning badge",
    );

    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=settings")`,
    );

    await waitForCondition(
      `Boolean(document.querySelector('button[data-remove-content-warning="war"]'))`,
      "Remove content warning term button visible in Settings",
    );

    const removed = await session.evaluate<boolean>(`(() => {
      const btn = document.querySelector('button[data-remove-content-warning="war"]');
      if (!(btn instanceof HTMLElement)) return false;
      btn.click();
      return true;
    })()`);
    expect(removed).toBe(true);

    await waitForCondition(
      `Boolean(document.querySelector('[data-content-warning-terms-empty]'))`,
      "Content warning terms list becomes empty in Settings",
    );

    // Check Discover: badge must be gone without page reload.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=discover")`,
    );
    await waitForCondition(
      `document.body.innerText.includes("Discover War Book") && !document.querySelector('[data-content-warning-badge="301"]')`,
      "Discover card clears stale content warning badge",
    );

    // Check Shortlist: badge must be gone without page reload.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=saved")`,
    );
    await waitForCondition(
      `document.body.innerText.includes("Shortlist War Book") && !document.querySelector('[data-content-warning-badge="302"]')`,
      "Shortlist card clears stale content warning badge",
    );

    // Check Digest review: badge must be gone without page reload.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=discover&digest=1&digest_period=2026-W16")`,
    );
    await waitForCondition(
      `document.body.innerText.includes("Digest War Book") && !document.querySelector('[data-content-warning-badge="303"]')`,
      "Digest review card clears stale content warning badge",
    );
  });

  it("invalidates cached Discover slices when relaxing Hide mode or removing a term in Hide mode", async () => {
    scenario = "relax-hide-mode";
    overviewRequests.length = 0;
    contentWarningTermsState = [
      { key: "war", name: "War" },
      { key: "spiders", name: "Spiders" },
    ];
    contentWarningModeState = "hide";

    await session.evaluate(
      `window.__mountReader(${JSON.stringify({
        books: [makeBook(402, "Always Visible Book", "Becky Chambers")],
        recommendations_has_more: false,
        profile: {
          content_warning_terms: contentWarningTermsState,
          content_warning_mode: contentWarningModeState,
        },
      })}, "http://bookward.test/?view=discover")`,
    );

    await waitForCondition(
      `document.body.innerText.includes("Always Visible Book") && !document.body.innerText.includes("Previously Hidden Book")`,
      "Initial Discover shows only unhidden book",
    );

    // 1) Remove the matching term ("war") while staying in Hide mode.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=settings")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector('button[data-remove-content-warning="war"]'))`,
      "Remove war term button visible in Settings",
    );
    await session.evaluate(`(() => {
      const btn = document.querySelector('button[data-remove-content-warning="war"]');
      if (btn instanceof HTMLElement) btn.click();
    })()`);

    await waitForCondition(
      `!document.querySelector('button[data-remove-content-warning="war"]')`,
      "War term removed from Settings",
    );

    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=discover")`,
    );
    await waitForCondition(
      `document.body.innerText.includes("Previously Hidden Book")`,
      "Previously hidden book returns after removing term in Hide mode",
    );
    expect(
      overviewRequests.some((url) => url.includes("view=discover")),
    ).toBe(true);

    // 2) Re-mount in Hide mode and switch Hide -> Flag.
    overviewRequests.length = 0;
    contentWarningTermsState = [{ key: "war", name: "War" }];
    contentWarningModeState = "hide";

    await session.evaluate(
      `window.__mountReader(${JSON.stringify({
        books: [makeBook(402, "Always Visible Book", "Becky Chambers")],
        recommendations_has_more: false,
        profile: {
          content_warning_terms: contentWarningTermsState,
          content_warning_mode: contentWarningModeState,
        },
      })}, "http://bookward.test/?view=discover")`,
    );

    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=settings")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector('button[data-content-warning-mode="flag"]'))`,
      "Flag mode button visible in Settings",
    );
    await session.evaluate(`(() => {
      const btn = document.querySelector('button[data-content-warning-mode="flag"]');
      if (btn instanceof HTMLElement) btn.click();
    })()`);
    await waitForCondition(
      `document.querySelector('button[data-content-warning-mode="flag"]')?.getAttribute('aria-pressed') === 'true'`,
      "Mode switched to Flag",
    );

    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=discover")`,
    );
    await waitForCondition(
      `document.body.innerText.includes("Previously Hidden Book") && Boolean(document.querySelector('[data-content-warning-badge="401"]'))`,
      "Previously hidden book returns with Flag badge after switching Hide to Flag",
    );
    expect(
      overviewRequests.some((url) => url.includes("view=discover")),
    ).toBe(true);
  });

  it("invalidates cached Discover slices when clearing a matching content warning note on a shortlisted book in Hide mode", async () => {
    scenario = "shortlist-note-clear-unhide";
    overviewRequests.length = 0;
    contentWarningPutRequests.length = 0;
    bookNotesState = { 501: "Contains war themes" };
    contentWarningTermsState = [{ key: "war", name: "War" }];
    contentWarningModeState = "hide";

    await session.evaluate(
      `window.__mountReader(${JSON.stringify({
        books: [
          makeBook(501, "Shortlisted Book With Note", "Tamsyn Muir", {
            status: "saved",
            content_warnings: "Contains war themes",
            matched_content_warnings: ["War"],
          }),
          makeBook(500, "Existing Discover Book", "Ursula K. Le Guin", {
            status: "recommended",
          }),
        ],
        shortlistCount: 1,
        recommendations_has_more: false,
        profile: {
          content_warning_terms: contentWarningTermsState,
          content_warning_mode: contentWarningModeState,
        },
      })}, "http://bookward.test/?view=saved")`,
    );

    await session.evaluate(`(async () => { ${OPEN_BOOK_DETAILS} await openDetails(501); })()`);
    await waitForCondition(
      `Boolean(document.querySelector('button[data-edit-book-content-warnings="501"]'))`,
      "Edit content note button visible on Shortlist card",
    );

    await session.evaluate(`(() => {
      const btn = document.querySelector('button[data-edit-book-content-warnings="501"]');
      if (btn instanceof HTMLElement) btn.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('button[data-clear-book-content-warnings="501"]'))`,
      "Clear content note button visible",
    );

    await session.evaluate(`(() => {
      const btn = document.querySelector('button[data-clear-book-content-warnings="501"]');
      if (btn instanceof HTMLElement) btn.click();
    })()`);

    await waitForCondition(
      `!document.querySelector('[data-content-warning-badge="501"]')`,
      "Content warning badge cleared after clearing note",
    );
    expect(contentWarningPutRequests).toEqual([
      { bookId: 501, content_warnings: null },
    ]);

    // Returning to Discover must re-hydrate because clearing the note un-hid the book in Hide mode.
    await session.evaluate(
      `window.__navigateTo("http://bookward.test/?view=discover")`,
    );
    await waitForCondition(
      `document.body.innerText.includes("Refreshed Discover Book")`,
      "Discover re-hydrated after clearing hiding note",
    );
    expect(
      overviewRequests.some((url) => url.includes("view=discover")),
    ).toBe(true);
  });
});
