import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Discover author muting reconciles offsets, refills drained slices, and matches co-author primary keys", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];
  const overviewRequests: string[] = [];
  const muteRequests: Array<{ author: string }> = [];
  const followRequests: Array<{ author: string }> = [];
  let mutedAuthorsState: Array<{ key: string; name: string }> = [];
  let followedAuthorsState: Array<{ key: string; name: string }> = [];
  let historyState: Array<Record<string, unknown>> = [];
  let failNextMute = false;
  let scenario:
    | "partial-load-more"
    | "drained-unfiltered"
    | "drained-filtered"
    | "coauthor-optimistic"
    | "follow-unmute-discover"
    | "follow-non-muted"
    | "follow-unmute-filtered" = "partial-load-more";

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
        `JSON.stringify({ href: location.href, text: document.body.innerText.slice(0, 500) })`,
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
      genres?: string[];
      score?: number;
      status?: string;
      runId?: string;
    } = {},
  ) => ({
    id,
    title,
    author,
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
    score: opts.score ?? 94,
    metadata_confidence: 0.95,
    explanation: ["High reader affinity"],
    reason: "High reader affinity",
    status: opts.status ?? "recommended",
    recommendation_run_id:
      (opts.status ?? "recommended") === "recommended"
        ? (opts.runId ?? "run-ssr-1")
        : "",
  });

  const makeHistoryItem = (id: number, title: string, author: string) => ({
    id,
    title,
    author,
    additional_authors: "",
    rating: 5,
    read_at: "2026-01-15",
    source: "manual",
    created_at: "2026-01-15T12:00:00Z",
    series_label: null,
    series_name: null,
    series_volume: null,
    series_key: null,
    rank_score: null,
    algorithm_score: 96,
    algorithm_explanation: [],
    metadata_confidence: 1,
  });

  async function clickMuteAuthorOnCard(bookTitle: string) {
    const opened = await session.evaluate<boolean>(`(() => {
      const cards = Array.from(document.querySelectorAll('[data-book-card]'));
      const card = cards.find((el) => el.textContent?.includes(${JSON.stringify(bookTitle)}));
      if (!card) return false;
      const trigger = card.querySelector('button[aria-haspopup="dialog"]');
      if (!(trigger instanceof HTMLElement)) return false;
      trigger.click();
      return true;
    })()`);
    expect(opened, `Expected card menu trigger for ${bookTitle}`).toBe(true);

    await waitForCondition(
      `Boolean(document.querySelector('button[data-card-action="mute-author"]'))`,
      `Mute author button visible for ${bookTitle}`,
    );

    const clicked = await session.evaluate<boolean>(`(() => {
      const btn = document.querySelector('button[data-card-action="mute-author"]');
      if (!(btn instanceof HTMLElement)) return false;
      btn.click();
      return true;
    })()`);
    expect(clicked, `Expected to click mute-author for ${bookTitle}`).toBe(true);
  }

  async function clickFollowAuthorInHistory(authorKey: string) {
    await waitForCondition(
      `Boolean(document.querySelector('button[data-taste-follow-author=${JSON.stringify(authorKey)}]'))`,
      `Follow author button visible in Reading History for ${authorKey}`,
    );

    const clicked = await session.evaluate<boolean>(`(() => {
      const btn = document.querySelector('button[data-taste-follow-author=${JSON.stringify(authorKey)}]');
      if (!(btn instanceof HTMLElement)) return false;
      btn.click();
      return true;
    })()`);
    expect(
      clicked,
      `Expected to click follow author button in Reading History for ${authorKey}`,
    ).toBe(true);
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_discover_mute_reconcile_entry.svelte.ts",
      files: {
        "src/routes/__virtual_discover_mute_reconcile_entry.svelte.ts": `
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
              profile_id: "profile-discover-mute-1",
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
          if (req.method === "POST" && req.url.search.includes("/muteAuthor")) {
            const authorMatch = req.postData?.match(
              /name="author"\r?\n\r?\n([^\r\n]+)/,
            );
            const author = authorMatch?.[1]?.trim() ?? "";
            muteRequests.push({ author });

            if (failNextMute) {
              failNextMute = false;
              return {
                status: 200,
                body: JSON.stringify({
                  type: "failure",
                  status: 500,
                  data: { message: "Temporary mute failure" },
                }),
              };
            }

            const primaryName = author.split(/\s*(?:;|\/|\band\b|&|\+)\s*/i)[0]?.trim() || author;
            const primaryKey = primaryName
              .normalize("NFKD")
              .replace(/[\u0300-\u036f]/g, "")
              .toLowerCase()
              .replace(/[^a-z0-9\s]/g, " ")
              .replace(/\s+/g, " ")
              .trim();

            if (!mutedAuthorsState.some((entry) => entry.key === primaryKey)) {
              mutedAuthorsState = [
                ...mutedAuthorsState,
                { key: primaryKey, name: primaryName },
              ];
            }

            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Muted ${primaryName}. Hidden from Discover and weekly digests.`,
                  undo_muted_author: { key: primaryKey, name: primaryName },
                  undo_label: `muting ${primaryName}`,
                  delta: {
                    profile: {
                      muted_authors: mutedAuthorsState,
                    },
                  },
                },
              }),
            };
          }

          if (
            req.method === "POST" &&
            req.url.search.includes("/followAuthor")
          ) {
            const authorMatch = req.postData?.match(
              /name="author"\r?\n\r?\n([^\r\n]+)/,
            );
            const author = authorMatch?.[1]?.trim() ?? "";
            followRequests.push({ author });

            const primaryName =
              author.split(/\s*(?:;|\/|\band\b|&|\+)\s*/i)[0]?.trim() || author;
            const primaryKey = primaryName
              .normalize("NFKD")
              .replace(/[\u0300-\u036f]/g, "")
              .toLowerCase()
              .replace(/[^a-z0-9\s]/g, " ")
              .replace(/\s+/g, " ")
              .trim();

            if (
              !followedAuthorsState.some((entry) => entry.key === primaryKey)
            ) {
              followedAuthorsState = [
                ...followedAuthorsState,
                { key: primaryKey, name: primaryName },
              ];
            }
            mutedAuthorsState = mutedAuthorsState.filter(
              (entry) => entry.key !== primaryKey,
            );

            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Following ${primaryName}.`,
                  undo_followed_author: {
                    key: primaryKey,
                    name: primaryName,
                    action: "follow",
                  },
                  undo_label: `following ${primaryName}`,
                  delta: {
                    profile: {
                      followed_authors: followedAuthorsState,
                      muted_authors: mutedAuthorsState,
                    },
                  },
                },
              }),
            };
          }

          if (req.url.pathname === "/api/reading-history/scores") {
            return {
              status: 200,
              body: JSON.stringify({ scores: [] }),
            };
          }

          if (req.url.pathname === "/api/reading-history/started-series") {
            return {
              status: 200,
              body: JSON.stringify({ items: [] }),
            };
          }

          if (req.url.pathname === "/api/reading-history") {
            return {
              status: 200,
              body: JSON.stringify({ items: historyState }),
            };
          }

          if (req.url.pathname === "/api/overview") {
            const urlKey = `${req.url.pathname}${req.url.search}`;
            overviewRequests.push(urlKey);
            const view = req.url.searchParams.get("view") ?? "";

            if (view === "discover") {
              if (scenario === "follow-unmute-discover") {
                const isMuted = mutedAuthorsState.some(
                  (entry) => entry.key === "tamsyn muir",
                );
                const books = isMuted
                  ? [
                      makeBook(502, "Still Visible Book", "Becky Chambers", {
                        runId: "run-refreshed-1",
                      }),
                    ]
                  : [
                      makeBook(501, "Unmuted Author Return", "Tamsyn Muir", {
                        runId: "run-refreshed-1",
                      }),
                      makeBook(502, "Still Visible Book", "Becky Chambers", {
                        runId: "run-refreshed-1",
                      }),
                    ];
                return {
                  status: 200,
                  body: JSON.stringify({
                    books,
                    recommendations_has_more: false,
                    recommendation_run_id: "run-refreshed-1",
                    recommendation_genres: ["Fantasy", "Science Fiction"],
                  }),
                };
              }

              if (scenario === "follow-unmute-filtered") {
                return {
                  status: 200,
                  body: JSON.stringify({
                    books: [
                      makeBook(700, "Fantasy Unfiltered", "Ursula K. Le Guin", {
                        genres: ["Fantasy"],
                        runId: "run-filtered-refresh-1",
                      }),
                    ],
                    recommendations_has_more: false,
                    recommendation_run_id: "run-filtered-refresh-1",
                    recommendation_genres: ["Fantasy", "Science Fiction"],
                  }),
                };
              }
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

            if (scenario === "partial-load-more") {
              // Post-mute server list: [Unmuted Keep (idx 0), Next Unmuted Book (idx 1), Final Book (idx 2)]
              const postMutePool = [
                makeBook(102, "Unmuted Keep", "Becky Chambers"),
                makeBook(104, "Next Unmuted Book", "Ursula K. Le Guin"),
                makeBook(105, "Final Book", "Octavia Butler"),
              ];
              const slice = postMutePool.slice(offset, offset + 2);
              const hasMore = offset + slice.length < postMutePool.length;
              return {
                status: 200,
                headers: {
                  "x-bookward-has-more": String(hasMore),
                  "x-bookward-recommendation-run": "run-ssr-1",
                },
                body: JSON.stringify({
                  items: slice,
                  has_more: hasMore,
                  recommendation_run_id: "run-ssr-1",
                }),
              };
            }

            if (scenario === "drained-unfiltered") {
              const postMutePool = [
                makeBook(203, "Refilled Unfiltered Book", "Becky Chambers"),
              ];
              const slice = postMutePool.slice(offset, offset + 2);
              return {
                status: 200,
                headers: {
                  "x-bookward-has-more": "false",
                  "x-bookward-recommendation-run": "run-ssr-1",
                },
                body: JSON.stringify({
                  items: slice,
                  has_more: false,
                  recommendation_run_id: "run-ssr-1",
                }),
              };
            }

            if (scenario === "drained-filtered") {
              if (genre === "Science Fiction") {
                const isMuted = mutedAuthorsState.some(
                  (entry) => entry.key === "tamsyn muir",
                );
                const pool = isMuted
                  ? [
                      makeBook(302, "Refilled SciFi Book", "Becky Chambers", {
                        genres: ["Science Fiction"],
                      }),
                    ]
                  : [
                      makeBook(301, "Only SciFi Book", "Tamsyn Muir", {
                        genres: ["Science Fiction"],
                      }),
                      makeBook(302, "Refilled SciFi Book", "Becky Chambers", {
                        genres: ["Science Fiction"],
                      }),
                    ];
                const slice = pool.slice(offset, offset + 1);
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
            }

            if (scenario === "follow-unmute-filtered") {
              if (genre === "Science Fiction") {
                const isMuted = mutedAuthorsState.some(
                  (entry) => entry.key === "tamsyn muir",
                );
                const pool = isMuted
                  ? [
                      makeBook(702, "Other SciFi Book", "Becky Chambers", {
                        genres: ["Science Fiction"],
                        runId: "run-filtered-refresh-1",
                      }),
                    ]
                  : [
                      makeBook(701, "Restored SciFi Book", "Tamsyn Muir", {
                        genres: ["Science Fiction"],
                        runId: "run-filtered-refresh-1",
                      }),
                      makeBook(702, "Other SciFi Book", "Becky Chambers", {
                        genres: ["Science Fiction"],
                        runId: "run-filtered-refresh-1",
                      }),
                    ];
                return {
                  status: 200,
                  headers: {
                    "x-bookward-has-more": "false",
                    "x-bookward-recommendation-run": "run-filtered-refresh-1",
                  },
                  body: JSON.stringify({
                    items: pool.slice(offset, offset + 10),
                    has_more: false,
                    recommendation_run_id: "run-filtered-refresh-1",
                  }),
                };
              }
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

  it("lowers Discover offset after muting a subset of visible books so Load more skips no unmuted items", async () => {
    scenario = "partial-load-more";
    recommendationsRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];

    const initialBooks = [
      makeBook(101, "Muted Book One", "Tamsyn Muir"),
      makeBook(102, "Unmuted Keep", "Becky Chambers"),
      makeBook(103, "Muted Book Two", "Tamsyn Muir"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: initialBooks,
      recommendations_has_more: true,
    })})`);

    await waitForCondition(
      `document.body.innerText.includes("Muted Book One") && document.body.innerText.includes("Unmuted Keep")`,
      "Initial Discover books rendered",
    );

    await clickMuteAuthorOnCard("Muted Book One");

    await waitForCondition(
      `!document.body.innerText.includes("Muted Book One") && !document.body.innerText.includes("Muted Book Two") && document.body.innerText.includes("Unmuted Keep") && document.body.innerText.includes("Muted Tamsyn Muir")`,
      "Muted author books removed and toast shown while Unmuted Keep remains",
    );

    // No extra automatic request should fire because Unmuted Keep still remains visible.
    expect(recommendationsRequests).toEqual([]);

    // Click Load more -> must send offset=1 (3 initial - 2 pruned = 1), not offset=3.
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
      `document.body.innerText.includes("Next Unmuted Book")`,
      "Next Unmuted Book loaded without skipping",
    );

    expect(recommendationsRequests).toHaveLength(1);
    const loadMoreUrl = new URL(recommendationsRequests[0], "http://bookward.test");
    expect(loadMoreUrl.searchParams.get("offset")).toBe("1");
  });

  it("refills an unfiltered Discover page from offset=0 when muting the last visible author while hasMore is true", async () => {
    scenario = "drained-unfiltered";
    recommendationsRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];

    const initialBooks = [
      makeBook(201, "Last Author Book One", "Tamsyn Muir"),
      makeBook(202, "Last Author Book Two", "Tamsyn Muir"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: initialBooks,
      recommendations_has_more: true,
    })})`);

    await waitForCondition(
      `document.body.innerText.includes("Last Author Book One")`,
      "Initial unfiltered books rendered",
    );

    await clickMuteAuthorOnCard("Last Author Book One");

    await waitForCondition(
      `document.body.innerText.includes("Refilled Unfiltered Book") && !document.body.innerText.includes("You are all caught up")`,
      "Drained unfiltered Discover slice automatically refilled",
    );

    expect(recommendationsRequests).toHaveLength(1);
    const refillUrl = new URL(recommendationsRequests[0], "http://bookward.test");
    expect(refillUrl.searchParams.get("offset")).toBe("0");
  });

  it("refills a filtered Discover page from offset=0 when muting the last visible author while filtered hasMore is true", async () => {
    scenario = "drained-filtered";
    recommendationsRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [
        makeBook(300, "Fantasy Unfiltered", "Ursula K. Le Guin", {
          genres: ["Fantasy"],
        }),
      ],
      recommendations_has_more: false,
    })})`);

    // Select Science Fiction genre filter.
    const selectedGenre = await session.evaluate<boolean>(`(() => {
      const selects = Array.from(document.querySelectorAll('select'));
      const genreSelect = selects.find((el) =>
        Array.from(el.options).some((opt) => opt.value === 'Science Fiction'),
      );
      if (!genreSelect) return false;
      genreSelect.value = 'Science Fiction';
      genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    })()`);
    expect(selectedGenre).toBe(true);

    await waitForCondition(
      `document.body.innerText.includes("Only SciFi Book")`,
      "Filtered Science Fiction book loaded",
    );

    recommendationsRequests.length = 0;
    await clickMuteAuthorOnCard("Only SciFi Book");

    await waitForCondition(
      `document.body.innerText.includes("Refilled SciFi Book") && !document.body.innerText.includes("No books match these filters")`,
      "Drained filtered Discover slice automatically refilled",
    );

    expect(recommendationsRequests).toHaveLength(1);
    const refillUrl = new URL(recommendationsRequests[0], "http://bookward.test");
    expect(refillUrl.searchParams.get("offset")).toBe("0");
    expect(refillUrl.searchParams.get("genre")).toBe("Science Fiction");
  });

  it("optimistically mutes only the primary contributor on co-authored books and rolls back cleanly on failure", async () => {
    scenario = "coauthor-optimistic";
    recommendationsRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];

    const initialBooks = [
      makeBook(401, "Co-Authored Novel", "Tamsyn Muir & Guest Editor"),
      makeBook(402, "Primary Author Solo", "Tamsyn Muir"),
      makeBook(403, "Guest Editor Solo", "Guest Editor"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: initialBooks,
      recommendations_has_more: false,
    })})`);

    await waitForCondition(
      `document.body.innerText.includes("Co-Authored Novel") && document.body.innerText.includes("Primary Author Solo") && document.body.innerText.includes("Guest Editor Solo")`,
      "Co-authored and solo books rendered",
    );

    // First verify failure rolls back non-destructively.
    failNextMute = true;
    await clickMuteAuthorOnCard("Co-Authored Novel");

    await waitForCondition(
      `document.body.innerText.includes("Temporary mute failure") && document.body.innerText.includes("Co-Authored Novel") && document.body.innerText.includes("Primary Author Solo")`,
      "Failed mute rolled back without losing cards",
    );

    // Now succeed: both Co-Authored Novel and Primary Author Solo disappear, while Guest Editor Solo stays visible.
    await clickMuteAuthorOnCard("Co-Authored Novel");

    await waitForCondition(
      `!document.body.innerText.includes("Co-Authored Novel") && !document.body.innerText.includes("Primary Author Solo") && document.body.innerText.includes("Guest Editor Solo") && document.body.innerText.includes("Muted Tamsyn Muir")`,
      "Co-authored mute hid primary contributor books and kept unrelated co-author solo book",
    );
  });

  it("invalidates cached Discover when following a muted author from another view and re-hydrates on return", async () => {
    scenario = "follow-unmute-discover";
    recommendationsRequests.length = 0;
    overviewRequests.length = 0;
    muteRequests.length = 0;
    followRequests.length = 0;
    mutedAuthorsState = [];
    followedAuthorsState = [];
    historyState = [makeHistoryItem(511, "Gideon the Ninth", "Tamsyn Muir")];

    const initialBooks = [
      makeBook(501, "Unmuted Author Return", "Tamsyn Muir"),
      makeBook(502, "Still Visible Book", "Becky Chambers"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: initialBooks,
      history: historyState,
      readCount: 1,
      recommendations_has_more: false,
    })})`);

    await waitForCondition(
      `document.body.innerText.includes("Unmuted Author Return") && document.body.innerText.includes("Still Visible Book")`,
      "Initial Discover books rendered",
    );

    // Mute Tamsyn Muir on Discover so her book is pruned from cached Discover.
    await clickMuteAuthorOnCard("Unmuted Author Return");

    await waitForCondition(
      `!document.body.innerText.includes("Unmuted Author Return") && document.body.innerText.includes("Still Visible Book")`,
      "Muted author pruned from Discover",
    );

    // Navigate to Reading History while Discover stays cached/hydrated.
    await session.evaluate(`window.__navigateTo("/?view=decisions&filter=read")`);
    await waitForCondition(
      `Boolean(document.querySelector('button[data-taste-follow-author="tamsyn muir"]'))`,
      "Reading History Top Authors rendered with muted author",
    );

    overviewRequests.length = 0;
    recommendationsRequests.length = 0;

    // Follow Tamsyn Muir from Reading History Top Authors -> backend auto-unmutes her.
    await clickFollowAuthorInHistory("tamsyn muir");

    await waitForCondition(
      `document.body.innerText.includes("Following Tamsyn Muir")`,
      "Follow toast shown after following muted author",
    );

    // While still on Reading History, Discover should NOT fetch eagerly.
    expect(overviewRequests).toEqual([]);
    expect(recommendationsRequests).toEqual([]);

    // Switch back to Discover -> invalidated Discover slice re-hydrates and shows Tamsyn Muir's book again.
    await session.evaluate(`window.__navigateTo("/?view=discover")`);

    await waitForCondition(
      `document.body.innerText.includes("Unmuted Author Return") && document.body.innerText.includes("Still Visible Book")`,
      "Discover re-hydrated and restored unmuted author's book",
    );

    expect(overviewRequests).toEqual(["/api/overview?view=discover"]);
  });

  it("keeps cached Discover without extra fetches when following a non-muted author from another view", async () => {
    scenario = "follow-non-muted";
    recommendationsRequests.length = 0;
    overviewRequests.length = 0;
    muteRequests.length = 0;
    followRequests.length = 0;
    mutedAuthorsState = [];
    followedAuthorsState = [];
    historyState = [makeHistoryItem(611, "Kindred", "Octavia Butler")];

    const initialBooks = [
      makeBook(601, "Cached Discover Book", "Becky Chambers"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: initialBooks,
      history: historyState,
      readCount: 1,
      recommendations_has_more: false,
    })})`);

    await waitForCondition(
      `document.body.innerText.includes("Cached Discover Book")`,
      "Initial Discover book rendered",
    );

    await session.evaluate(`window.__navigateTo("/?view=decisions&filter=read")`);
    await waitForCondition(
      `Boolean(document.querySelector('button[data-taste-follow-author="octavia butler"]'))`,
      "Reading History Top Authors rendered with non-muted author",
    );

    overviewRequests.length = 0;
    recommendationsRequests.length = 0;

    await clickFollowAuthorInHistory("octavia butler");

    await waitForCondition(
      `document.body.innerText.includes("Following Octavia Butler")`,
      "Follow toast shown for non-muted author",
    );

    await session.evaluate(`window.__navigateTo("/?view=discover")`);
    await waitForCondition(
      `document.body.innerText.includes("Cached Discover Book")`,
      "Returned to cached Discover book",
    );

    // Give effects a tick to ensure no background overview or recommendations fetch fires.
    await session.evaluate(
      `new Promise((resolve) => setTimeout(resolve, 100))`,
    );

    expect(overviewRequests).toEqual([]);
    expect(recommendationsRequests).toEqual([]);
  });

  it("invalidates filtered Discover when following a muted author from another view and reloads the active filter on return", async () => {
    scenario = "follow-unmute-filtered";
    recommendationsRequests.length = 0;
    overviewRequests.length = 0;
    muteRequests.length = 0;
    followRequests.length = 0;
    mutedAuthorsState = [{ key: "tamsyn muir", name: "Tamsyn Muir" }];
    followedAuthorsState = [];
    historyState = [makeHistoryItem(711, "Harrow the Ninth", "Tamsyn Muir")];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [
        makeBook(700, "Fantasy Unfiltered", "Ursula K. Le Guin", {
          genres: ["Fantasy"],
        }),
      ],
      history: historyState,
      readCount: 1,
      recommendations_has_more: false,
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
        muted_authors: [{ key: "tamsyn muir", name: "Tamsyn Muir" }],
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
    })})`);

    // Select Science Fiction genre filter while Tamsyn Muir is muted.
    const selectedGenre = await session.evaluate<boolean>(`(() => {
      const selects = Array.from(document.querySelectorAll('select'));
      const genreSelect = selects.find((el) =>
        Array.from(el.options).some((opt) => opt.value === 'Science Fiction'),
      );
      if (!genreSelect) return false;
      genreSelect.value = 'Science Fiction';
      genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    })()`);
    expect(selectedGenre).toBe(true);

    await waitForCondition(
      `document.body.innerText.includes("Other SciFi Book") && !document.body.innerText.includes("Restored SciFi Book")`,
      "Filtered Science Fiction view loaded without muted author's book",
    );

    // Navigate to Reading History and follow Tamsyn Muir.
    await session.evaluate(`window.__navigateTo("/?view=decisions&filter=read")`);
    await waitForCondition(
      `Boolean(document.querySelector('button[data-taste-follow-author="tamsyn muir"]'))`,
      "Reading History Top Authors rendered with muted author",
    );

    overviewRequests.length = 0;
    recommendationsRequests.length = 0;

    await clickFollowAuthorInHistory("tamsyn muir");
    await waitForCondition(
      `document.body.innerText.includes("Following Tamsyn Muir")`,
      "Follow toast shown after auto-unmute",
    );

    expect(overviewRequests).toEqual([]);
    expect(recommendationsRequests).toEqual([]);

    // Return to filtered Discover -> re-hydrates Discover and reloads Science Fiction filter.
    await session.evaluate(
      `window.__navigateTo("/?view=discover&genre=Science+Fiction")`,
    );

    await waitForCondition(
      `document.body.innerText.includes("Restored SciFi Book") && document.body.innerText.includes("Other SciFi Book")`,
      "Filtered Discover reloaded and restored unmuted author's Science Fiction book",
    );

    expect(overviewRequests).toEqual(["/api/overview?view=discover"]);
    expect(recommendationsRequests.length).toBeGreaterThanOrEqual(1);
    const filteredUrl = new URL(
      recommendationsRequests[recommendationsRequests.length - 1],
      "http://bookward.test",
    );
    expect(filteredUrl.searchParams.get("genre")).toBe("Science Fiction");
  });
});
