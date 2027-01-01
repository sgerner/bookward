import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Saved Discover views reconcile load errors, source fallbacks, and similarity guards", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];
  const savePresetRequests: string[] = [];
  const savePresetBodies: string[] = [];
  let scenario:
    | "filtered-retry"
    | "initial-error"
    | "refresh-error"
    | "source-fallback"
    | "similarity-empty"
    | "similarity-guard" = "filtered-retry";
  let filteredAttempt = 0;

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
      sourceId?: number;
      sourceName?: string;
      runId?: string;
    } = {},
  ) => ({
    id,
    title,
    author: `Author ${id}`,
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: opts.sourceId ?? 7,
    source_name: opts.sourceName ?? "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    genres: opts.genres ?? ["Science Fiction"],
    series_label: null,
    score: 94,
    metadata_confidence: 0.95,
    explanation: ["High reader affinity"],
    reason: "High reader affinity",
    status: "recommended",
    recommendation_run_id: opts.runId ?? "run-ssr-1",
  });

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_discover_saved_views_entry.svelte.ts",
      files: {
        "src/routes/__virtual_discover_saved_views_entry.svelte.ts": `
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

          const buildReaderData = (overrides: Record<string, unknown> = {}) => {
            const profileOverrides =
              (overrides.profile as Record<string, unknown> | undefined) ?? {};
            const restOverrides = { ...overrides };
            delete restOverrides.profile;
            return {
              user: {
                id: 1,
                username: "reader",
                display_name: "Reader",
                role: "admin",
                profile_id: "profile-saved-views-1",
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
                {
                  id: 11,
                  title: "Dune",
                  author: "Frank Herbert",
                  rating: 5,
                  read_at: "2026-01-15",
                },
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
                  url: "https://example.org/speculative.xml",
                  kind: "web",
                  lifecycle: "permanent",
                  enabled: 1,
                  is_default: 0,
                  is_custom: 1,
                  last_scanned_at: "2026-06-01T10:00:00Z",
                  last_status: "ok",
                  filters: { include_genres: [], exclude_genres: [] },
                },
                {
                  id: 8,
                  name: "Paused Gazette",
                  label: "Paused Gazette",
                  url: "https://example.org/paused.xml",
                  kind: "web",
                  lifecycle: "permanent",
                  enabled: 0,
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
                saved_filter_presets: [],
                ...profileOverrides,
              },
              initialSourcesView: null,
              initialSettingsView: null,
              ...restOverrides,
            };
          };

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
          if (req.method === "POST" && req.url.search.includes("/saveFilterPreset")) {
            savePresetRequests.push(req.url.pathname + req.url.search);
            savePresetBodies.push(req.postData ?? "");
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: { message: "Saved view." },
              }),
            };
          }

          if (req.url.pathname === "/api/custom-fields") {
            return {
              status: 200,
              body: JSON.stringify({
                definitions: [
                  {
                    id: 1,
                    slug: "signed_copy",
                    label: "Signed copy",
                    field_type: "boolean",
                    options: [],
                    sort_order: 0,
                    created_at: "2026-01-01T00:00:00Z",
                    updated_at: "2026-01-01T00:00:00Z",
                  },
                  {
                    id: 2,
                    slug: "gift_giver",
                    label: "Gift giver",
                    field_type: "text",
                    options: [],
                    sort_order: 1,
                    created_at: "2026-01-01T00:00:00Z",
                    updated_at: "2026-01-01T00:00:00Z",
                  },
                ],
                values: {
                  candidates: {
                    "201": { signed_copy: true, gift_giver: "Alice Smith" },
                    "202": { signed_copy: false },
                  },
                  reads: {},
                },
              }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/decide")) {
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: "Saved.",
                  job_id: "11111111-1111-4111-8111-111111111111",
                  delta: { books: [{ id: 101, status: "saved" }] },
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
            const genre = req.url.searchParams.get("genre") ?? "";
            const similarToRead = req.url.searchParams.get("similar_to_read");
            const similarToCandidate = req.url.searchParams.get(
              "similar_to_candidate",
            );

            if (scenario === "filtered-retry") {
              if (genre.toLowerCase() === "science fiction") {
                filteredAttempt += 1;
                if (filteredAttempt === 1) {
                  return {
                    status: 503,
                    body: JSON.stringify({
                      detail: "Filtered Discover temporarily unavailable",
                    }),
                  };
                }
                return {
                  status: 200,
                  headers: {
                    "x-bookward-has-more": "false",
                    "x-bookward-recommendation-run": "run-filtered-recovered",
                  },
                  body: JSON.stringify({
                    items: [
                      makeBook(301, "Recovered Sci-Fi Pick", {
                        genres: ["Science Fiction"],
                        runId: "run-filtered-recovered",
                      }),
                    ],
                    has_more: false,
                    recommendation_run_id: "run-filtered-recovered",
                  }),
                };
              }
            }

            if (scenario === "initial-error") {
              return {
                status: 503,
                body: JSON.stringify({
                  detail: "Initial Discover session unavailable",
                }),
              };
            }

            if (scenario === "refresh-error") {
              return {
                status: 503,
                body: JSON.stringify({
                  detail: "Refresh Discover session unavailable",
                }),
              };
            }

            if (scenario === "similarity-guard" || scenario === "similarity-empty") {
              const noMatches = scenario === "similarity-empty" && (similarToRead || similarToCandidate);
              return {
                status: 200,
                headers: {
                  "x-bookward-has-more": "false",
                  "x-bookward-recommendation-run": "run-similar-1",
                },
                body: JSON.stringify({
                  items: noMatches ? [] : [
                    makeBook(401, "Similar Nebula", {
                      genres: ["Science Fiction"],
                      runId: "run-similar-1",
                    }),
                  ],
                  has_more: false,
                  recommendation_run_id: "run-similar-1",
                  similar_anchor: similarToRead
                    ? {
                        entity_type: "read",
                        entity_id: Number(similarToRead),
                        title: "Dune",
                        author: "Frank Herbert",
                        cache_status: "cached",
                      }
                    : similarToCandidate
                      ? {
                          entity_type: "candidate",
                          entity_id: Number(similarToCandidate),
                          title: "Starter SciFi",
                          author: "Author 102",
                          cache_status: "cached",
                        }
                      : null,
                }),
              };
            }

            return {
              status: 200,
              headers: {
                "x-bookward-has-more": "false",
                "x-bookward-recommendation-run": "run-fallback-1",
              },
              body: JSON.stringify({
                items: [
                  makeBook(501, "Broadened Sci-Fi Book", {
                    genres: ["Science Fiction"],
                    runId: "run-fallback-1",
                  }),
                ],
                has_more: false,
                recommendation_run_id: "run-fallback-1",
              }),
            };
          }

          return { status: 404, body: JSON.stringify({ detail: "Not found" }) };
        },
      },
    );

    await session.loadBundle(bundle);
  });

  afterAll(async () => {
    await session?.close();
  });

  it("re-applying a Discover preset after a failed filtered fetch triggers a fresh fetch instead of showing a false empty state", async () => {
    scenario = "filtered-retry";
    filteredAttempt = 0;
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader({
        profile: {
          saved_filter_presets: [
            {
              id: "scifi-view",
              name: "Sci-Fi picks",
              view: "discover",
              filters: { genre: "Science Fiction" },
            },
          ],
        },
      });
    })()`);

    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="scifi-view"]')?.click();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-empty-view-retry="discover"]') !== null && document.body.textContent.includes("Filtered Discover temporarily unavailable")`,
      "filtered preset fetch error alert and retry button",
    );
    expect(filteredAttempt).toBe(1);

    // Re-apply the exact same preset chip: should reset failed filter key and refetch.
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="scifi-view"]')?.click();
    })()`);

    await waitForCondition(
      `document.body.textContent.includes("Recovered Sci-Fi Pick")`,
      "recovered book rendered after re-applying preset",
    );
    expect(filteredAttempt).toBe(2);
    const bodyText = await session.evaluate<string>(`document.body.textContent ?? ""`);
    expect(bodyText).not.toContain("No books match these filters");
  });

  it("preserves discoverLoadError and Try again when applying a preset during initial or refresh retry mode", async () => {
    // 1. Initial load failure mode (recommendation_run_id: "", books: [])
    scenario = "initial-error";
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader({
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: true,
        profile: {
          saved_filter_presets: [
            {
              id: "scifi-view",
              name: "Sci-Fi picks",
              view: "discover",
              filters: { genre: "Science Fiction" },
            },
          ],
        },
      });
    })()`);

    await waitForCondition(
      `document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button') !== null && document.body.textContent.includes("Initial Discover session unavailable")`,
      "initial Discover load error alert and Try again button",
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="scifi-view"]')?.click();
      window.__flush();
    })()`);

    const initialState = await session.evaluate<{
      hasRetry: boolean;
      hasError: boolean;
      hasFalseEmpty: boolean;
    }>(`(() => ({
      hasRetry: document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button') !== null,
      hasError: (document.body.textContent ?? "").includes("Initial Discover session unavailable"),
      hasFalseEmpty: (document.body.textContent ?? "").includes("No books match these filters"),
    }))()`);
    expect(initialState).toEqual({
      hasRetry: true,
      hasError: true,
      hasFalseEmpty: false,
    });

    // 2. Refresh failure mode: trigger a decision + job completion that fails refresh.
    scenario = "refresh-error";
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader({
        books: [
          {
            id: 101,
            title: "Only Starter Book",
            author: "Author 101",
            synopsis: "Synopsis",
            cover_url: "",
            source_url: "https://books.example/101",
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-04-01",
            published_kind: "published",
            genres: ["Romance"],
            series_label: null,
            score: 94,
            metadata_confidence: 0.95,
            explanation: ["High reader affinity"],
            reason: "High reader affinity",
            status: "recommended",
            recommendation_run_id: "run-ssr-1",
          },
        ],
        profile: {
          saved_filter_presets: [
            {
              id: "scifi-view",
              name: "Sci-Fi picks",
              view: "discover",
              filters: { genre: "Science Fiction" },
            },
          ],
        },
      });
    })()`);

    // Click Shortlist on the only book so the background score job triggers a refresh that fails.
    await session.evaluate(`(() => {
      const form = document.querySelector('form[action="?/decide"]');
      const btn = form?.querySelector('button[type="submit"]');
      btn?.click();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button') !== null && document.body.textContent.includes("Refresh Discover session unavailable")`,
      "refresh Discover load error alert and Try again button",
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="scifi-view"]')?.click();
      window.__flush();
    })()`);

    const refreshState = await session.evaluate<{
      hasRetry: boolean;
      hasError: boolean;
      hasFalseEmpty: boolean;
    }>(`(() => ({
      hasRetry: document.querySelector('[data-empty-view-retry="discover"], [data-discover-footer-retry], [data-pagination-footer] button') !== null,
      hasError: (document.body.textContent ?? "").includes("Refresh Discover session unavailable"),
      hasFalseEmpty: (document.body.textContent ?? "").includes("No books match these filters"),
    }))()`);
    expect(refreshState).toEqual({
      hasRetry: true,
      hasError: true,
      hasFalseEmpty: false,
    });
  });

  it("shows paused and deleted source warning banners and highlights the applied fallback preset chip without matching all-sources presets", async () => {
    scenario = "source-fallback";
    recommendationsRequests.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader({
        profile: {
          saved_filter_presets: [
            {
              id: "paused-preset",
              name: "Paused Gazette Sci-Fi",
              view: "discover",
              filters: { genre: "Science Fiction", source_id: 8 },
            },
            {
              id: "deleted-preset",
              name: "Deleted Feed Sci-Fi",
              view: "discover",
              filters: { genre: "Science Fiction", source_id: 999 },
            },
            {
              id: "all-sources-preset",
              name: "All Sources Sci-Fi",
              view: "discover",
              filters: { genre: "Science Fiction", source_id: null },
            },
          ],
        },
      });
    })()`);

    // Apply paused-source preset (source_id: 8).
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="paused-preset"]')?.click();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-source-notice-manage]') !== null && document.body.textContent.includes("Paused Gazette")`,
      "paused source warning banner with Manage sources button",
    );

    const pausedCheck = await session.evaluate<{
      pausedPressed: string | null;
      deletedPressed: string | null;
      allSourcesPressed: string | null;
      hasManageBtn: boolean;
      urlHasSource: boolean;
      noticeText: string;
    }>(`(() => ({
      pausedPressed: document.querySelector('[data-saved-view-chip="paused-preset"]')?.getAttribute('aria-pressed') ?? null,
      deletedPressed: document.querySelector('[data-saved-view-chip="deleted-preset"]')?.getAttribute('aria-pressed') ?? null,
      allSourcesPressed: document.querySelector('[data-saved-view-chip="all-sources-preset"]')?.getAttribute('aria-pressed') ?? null,
      hasManageBtn: document.querySelector('[data-source-notice-manage]') !== null,
      urlHasSource: new URL(window.location.href).searchParams.has('source'),
      noticeText: document.querySelector('[data-source-notice-dismiss]')?.closest('[role="alert"], .alert, div')?.parentElement?.textContent ?? document.body.textContent ?? "",
    }))()`);

    expect(pausedCheck.pausedPressed).toBe("true");
    expect(pausedCheck.deletedPressed).toBe("false");
    expect(pausedCheck.allSourcesPressed).toBe("false");
    expect(pausedCheck.hasManageBtn).toBe(true);
    expect(pausedCheck.urlHasSource).toBe(false);
    expect(pausedCheck.noticeText).toContain("Paused Gazette");

    // Apply deleted-source preset (source_id: 999).
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="deleted-preset"]')?.click();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-source-notice-manage]') === null && document.body.textContent.includes("That source is no longer available")`,
      "deleted source warning banner without Manage sources button",
    );

    const deletedCheck = await session.evaluate<{
      pausedPressed: string | null;
      deletedPressed: string | null;
      allSourcesPressed: string | null;
      hasManageBtn: boolean;
      urlHasSource: boolean;
    }>(`(() => ({
      pausedPressed: document.querySelector('[data-saved-view-chip="paused-preset"]')?.getAttribute('aria-pressed') ?? null,
      deletedPressed: document.querySelector('[data-saved-view-chip="deleted-preset"]')?.getAttribute('aria-pressed') ?? null,
      allSourcesPressed: document.querySelector('[data-saved-view-chip="all-sources-preset"]')?.getAttribute('aria-pressed') ?? null,
      hasManageBtn: document.querySelector('[data-source-notice-manage]') !== null,
      urlHasSource: new URL(window.location.href).searchParams.has('source'),
    }))()`);

    expect(deletedCheck.pausedPressed).toBe("false");
    expect(deletedCheck.deletedPressed).toBe("true");
    expect(deletedCheck.allSourcesPressed).toBe("false");
    expect(deletedCheck.hasManageBtn).toBe(false);
    expect(deletedCheck.urlHasSource).toBe(false);

    // Applying the all-sources preset clears the source notice and highlights only itself.
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="all-sources-preset"]')?.click();
      window.__flush();
    })()`);

    const allSourcesCheck = await session.evaluate<{
      hasDismissBtn: boolean;
      allSourcesPressed: string | null;
      deletedPressed: string | null;
    }>(`(() => ({
      hasDismissBtn: document.querySelector('[data-source-notice-dismiss]') !== null,
      allSourcesPressed: document.querySelector('[data-saved-view-chip="all-sources-preset"]')?.getAttribute('aria-pressed') ?? null,
      deletedPressed: document.querySelector('[data-saved-view-chip="deleted-preset"]')?.getAttribute('aria-pressed') ?? null,
    }))()`);

    expect(allSourcesCheck.hasDismissBtn).toBe(false);
    expect(allSourcesCheck.allSourcesPressed).toBe("true");
    expect(allSourcesCheck.deletedPressed).toBe("false");
  });

  it("distinguishes a cached empty search from a missing index and lets the reader clear it", async () => {
    scenario = "similarity-empty";
    recommendationsRequests.length = 0;
    for (const [query, title] of [
      ["similar_to_read=11", "Dune"],
      ["similar_to_candidate=102", "Starter SciFi"],
      ["similar_to_read=11&not_similar_to_candidate=102", "Dune"],
    ]) {
      await session.evaluate(`window.__mountReader({}, "http://bookward.test/?view=discover&${query}")`);
      await waitForCondition(
        `document.body.innerText.includes("No similar books found") &&
          document.querySelector("[data-active-similar-strip]")?.textContent.includes("${title}")`,
        "saved anchor with no matching books",
      );
      const empty = await session.evaluate<{ text: string; more: boolean }>(`({
        text: document.body.innerText,
        more: Boolean(document.querySelector("[data-pagination-footer]")),
      })`);
      expect(empty.more).toBe(false);
      expect(empty.text).not.toContain("Run scoring");
      expect(empty.text).not.toContain("Similar Nebula");
      expect(empty.text.includes("Try removing a book")).toBe(query.includes("not_similar_to_"));
      await session.evaluate(`document.querySelector("[data-clear-similar-filter]").click()`);
      await waitForCondition(
        `!document.querySelector("[data-active-similar-strip]") &&
          !document.body.innerText.includes("No similar books found") &&
          !window.location.search.includes("similar_to_") &&
          Boolean(document.querySelector('article[data-book-card]'))`,
        "Discover cards return after clearing the similar filter",
      );
    }
  });

  it("blocks saving a Discover view while similar_to_read or similar_to_candidate is active while keeping preset chips clickable", async () => {
    scenario = "similarity-guard";
    savePresetRequests.length = 0;

    // 1. Mount with similar_to_read=11 active
    await session.evaluate(`(() => {
      window.__mountReader(
        {
          profile: {
            saved_filter_presets: [
              {
                id: "scifi-view",
                name: "Sci-Fi picks",
                view: "discover",
                filters: { genre: "Science Fiction" },
              },
            ],
          },
        },
        "http://bookward.test/?view=discover&similar_to_read=11",
      );
    })()`);

    await waitForCondition(
      `document.querySelector('[data-open-save-view-btn]') !== null`,
      "Save view button rendered with similar_to_read active",
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-open-save-view-btn]')?.click();
      window.__flush();
    })()`);

    const readSimCheck = await session.evaluate<{
      errorText: string;
      hasNameInput: boolean;
    }>(`(() => ({
      errorText: document.querySelector('[data-saved-view-error]')?.textContent?.trim() ?? "",
      hasNameInput: document.querySelector('[data-save-view-name-input]') !== null,
    }))()`);

    expect(readSimCheck.errorText.toLowerCase()).toContain("similarity");
    expect(readSimCheck.hasNameInput).toBe(false);
    expect(savePresetRequests).toHaveLength(0);

    // Existing preset chip remains clickable and clears the similarity filter + error.
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="scifi-view"]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-error]') === null && document.querySelector('[data-saved-view-chip="scifi-view"]')?.getAttribute('aria-pressed') === 'true'`,
      "preset chip applies and clears similarity save error",
    );

    // 2. Mount with similar_to_candidate=102 active
    await session.evaluate(`(() => {
      window.__mountReader(
        {
          profile: {
            saved_filter_presets: [
              {
                id: "scifi-view",
                name: "Sci-Fi picks",
                view: "discover",
                filters: { genre: "Science Fiction" },
              },
            ],
          },
        },
        "http://bookward.test/?view=discover&similar_to_candidate=102",
      );
    })()`);

    await waitForCondition(
      `document.querySelector('[data-open-save-view-btn]') !== null`,
      "Save view button rendered with similar_to_candidate active",
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-open-save-view-btn]')?.click();
      window.__flush();
    })()`);

    const candSimCheck = await session.evaluate<{
      errorText: string;
      hasNameInput: boolean;
    }>(`(() => ({
      errorText: document.querySelector('[data-saved-view-error]')?.textContent?.trim() ?? "",
      hasNameInput: document.querySelector('[data-save-view-name-input]') !== null,
    }))()`);

    expect(candSimCheck.errorText.toLowerCase()).toContain("similarity");
    expect(candSimCheck.hasNameInput).toBe(false);
    expect(savePresetRequests).toHaveLength(0);
  });

  it("restores and resets owned_only, book_format, and search_mode when applying saved views without leaking URL params", async () => {
    scenario = "similarity-guard";

    // 1. Mount Shortlist with owned_only, book_format, and search_mode=semantic active
    await session.evaluate(`(() => {
      window.__mountReader(
        {
          profile: {
            saved_filter_presets: [
              {
                id: "legacy-shortlist",
                name: "Legacy short reads",
                view: "saved",
                filters: {
                  q: "",
                  genre: "",
                  exclude_genres: [],
                  published_after: null,
                  published_before: null,
                  length: "short",
                  series_mode: "all",
                  author_familiarity: "all",
                  release_status: "all",
                  source_id: null,
                  sort: "score",
                  tag: "",
                },
              },
              {
                id: "owned-ebooks-semantic",
                name: "Owned ebooks",
                view: "saved",
                filters: {
                  q: "cozy space",
                  genre: "",
                  exclude_genres: [],
                  published_after: null,
                  published_before: null,
                  length: "",
                  series_mode: "all",
                  author_familiarity: "all",
                  release_status: "all",
                  source_id: null,
                  sort: "score",
                  tag: "",
                  owned_only: true,
                  book_format: "ebook",
                  search_mode: "semantic",
                },
              },
            ],
          },
        },
        "http://bookward.test/?view=saved&q=cozy+space&owned_only=1&book_format=ebook&search_mode=semantic",
      );
      document.querySelector('[data-shortlist-panel-toggle="views"]').click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="owned-ebooks-semantic"]')?.getAttribute('aria-pressed') === 'true'`,
      "Owned ebooks preset chip initially active",
    );

    // Toggling Owned only off immediately deactivates the active preset chip
    await session.evaluate(`(() => {
      document.querySelector('[data-shortlist-owned-only]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="owned-ebooks-semantic"]')?.getAttribute('aria-pressed') === 'false'`,
      "Owned ebooks preset chip deactivated after toggling Owned only",
    );

    // Re-apply Owned ebooks preset -> restores owned_only, book_format, search_mode, and URL params
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="owned-ebooks-semantic"]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="owned-ebooks-semantic"]')?.getAttribute('aria-pressed') === 'true'`,
      "Owned ebooks preset re-applied",
    );

    const afterOwnedApply = await session.evaluate<{
      ownedPressed: string | null;
      urlSearch: string;
    }>(`(() => ({
      ownedPressed: document.querySelector('[data-shortlist-owned-only]')?.getAttribute('aria-pressed') ?? null,
      urlSearch: window.location.search,
    }))()`);
    expect(afterOwnedApply.ownedPressed).toBe("true");
    expect(afterOwnedApply.urlSearch).toContain("owned_only=1");
    expect(afterOwnedApply.urlSearch).toContain("book_format=ebook");
    expect(afterOwnedApply.urlSearch).toContain("search_mode=semantic");

    // Apply legacy 12-field preset -> resets owned_only, book_format, search_mode and strips stale URL params
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="legacy-shortlist"]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="legacy-shortlist"]')?.getAttribute('aria-pressed') === 'true'`,
      "Legacy shortlist preset applied and active",
    );

    const afterLegacyApply = await session.evaluate<{
      ownedPressed: string | null;
      urlSearch: string;
    }>(`(() => ({
      ownedPressed: document.querySelector('[data-shortlist-owned-only]')?.getAttribute('aria-pressed') ?? null,
      urlSearch: window.location.search,
    }))()`);
    expect(afterLegacyApply.ownedPressed).toBe("false");
    expect(afterLegacyApply.urlSearch).not.toContain("owned_only");
    expect(afterLegacyApply.urlSearch).not.toContain("book_format");
    expect(afterLegacyApply.urlSearch).not.toContain("search_mode");

    // 2. Discover: applying a legacy preset resets search_mode=semantic to literal and clears URL param
    await session.evaluate(`(() => {
      window.__mountReader(
        {
          profile: {
            saved_filter_presets: [
              {
                id: "legacy-discover",
                name: "Legacy discover",
                view: "discover",
                filters: { genre: "Science Fiction" },
              },
            ],
          },
        },
        "http://bookward.test/?view=discover&q=found+family&search_mode=semantic",
      );
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="legacy-discover"]') !== null`,
      "Legacy discover preset chip rendered",
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="legacy-discover"]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="legacy-discover"]')?.getAttribute('aria-pressed') === 'true'`,
      "Legacy discover preset active after apply",
    );

    const discoverUrlSearch = await session.evaluate<string>(
      `window.location.search`,
    );
    expect(discoverUrlSearch).not.toContain("search_mode");
  });

  it("excludes nonempty semantic Discover presets from the Settings digest picker, warns when a previously selected preset becomes semantic, and keeps literal presets working", async () => {
    await session.evaluate(`(() => {
      window.__mountReader(
        {
          profile: {
            digest: {
              enabled: false,
              channels: [],
              day: 1,
              time: "09:00",
              timezone: "UTC",
              minimum_score: 80,
              maximum_books: 5,
              only_new: true,
              filter_preset_id: "semantic-space",
              filter_preset_name: null,
              filter_preset_missing: true,
              app_url: "http://bookward.test",
              discord_webhook_set: false,
              email_to: "",
              email_from: "",
              smtp_host: "",
              smtp_port: 587,
              smtp_security: "starttls",
              smtp_username_set: false,
              smtp_password_set: false,
              last_delivery: null,
            },
            saved_filter_presets: [
              {
                id: "literal-captivity",
                name: "Literal captivity",
                view: "discover",
                filters: {
                  q: "captivity",
                  genre: "Science Fiction",
                  search_mode: "literal",
                },
              },
              {
                id: "semantic-empty",
                name: "Semantic empty",
                view: "discover",
                filters: {
                  q: "",
                  genre: "Mystery",
                  search_mode: "semantic",
                },
              },
              {
                id: "semantic-space",
                name: "Semantic space",
                view: "discover",
                filters: {
                  q: "found family on a spaceship",
                  genre: "Science Fiction",
                  search_mode: "semantic",
                },
              },
            ],
          },
        },
        "http://bookward.test/?view=settings",
      );
    })()`);

    await waitForCondition(
      `document.querySelector('select[name="filterPresetId"]') !== null`,
      "Settings digest saved view picker rendered",
    );

    const pickerState = await session.evaluate<{
      optionValues: string[];
      selectedValue: string;
      sectionText: string;
    }>(`(() => {
      const select = document.querySelector('select[name="filterPresetId"]');
      const section = select?.closest("div");
      return {
        optionValues: Array.from(select?.options ?? []).map((opt) => opt.value),
        selectedValue: select?.value ?? "",
        sectionText: section?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
      };
    })()`);

    expect(pickerState.optionValues).toEqual([
      "",
      "literal-captivity",
      "semantic-empty",
    ]);
    expect(pickerState.selectedValue).toBe("");
    expect(pickerState.sectionText).toContain("now uses semantic search");

    // Selecting the literal preset still works and shows the Discover summary.
    const literalSummary = await session.evaluate<string>(`(() => {
      const select = document.querySelector('select[name="filterPresetId"]');
      select.value = "literal-captivity";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();
      return select.closest("div")?.textContent?.replace(/\\s+/g, " ").trim() ?? "";
    })()`);

    expect(literalSummary).toContain(
      "Science Fiction · Search “captivity” · Matches your Discover saved view",
    );
  });

  it("saves, applies, and clears custom-field filters on Shortlist saved views", async () => {
    savePresetBodies.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader(
        {
          books: [
            {
              id: 201,
              title: "Signed Shortlist Book",
              author: "Author One",
              synopsis: "Signed edition on shortlist",
              cover_url: "",
              source_url: "https://books.example/201",
              source_id: 7,
              source_name: "Speculative Review",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-04-01",
              published_kind: "published",
              genres: ["Science Fiction"],
              series_label: null,
              score: 95,
              metadata_confidence: 0.95,
              explanation: ["High reader affinity"],
              reason: "High reader affinity",
              status: "saved",
              recommendation_run_id: "run-ssr-1",
            },
            {
              id: 202,
              title: "Unsigned Shortlist Book",
              author: "Author Two",
              synopsis: "Regular edition on shortlist",
              cover_url: "",
              source_url: "https://books.example/202",
              source_id: 7,
              source_name: "Speculative Review",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-04-02",
              published_kind: "published",
              genres: ["Science Fiction"],
              series_label: null,
              score: 92,
              metadata_confidence: 0.95,
              explanation: ["High reader affinity"],
              reason: "High reader affinity",
              status: "saved",
              recommendation_run_id: "run-ssr-1",
            },
          ],
          profile: {
            saved_filter_presets: [
              {
                id: "signed-shortlist",
                name: "Signed shortlist",
                view: "saved",
                filters: {
                  custom_field: {
                    field: "signed_copy",
                    operator: "eq",
                    value: "true",
                  },
                },
              },
              {
                id: "all-shortlist",
                name: "All shortlist",
                view: "saved",
                filters: {
                  q: "",
                },
              },
            ],
          },
        },
        "http://bookward.test/?view=saved",
      );
      document.querySelector('[data-shortlist-panel-toggle="views"]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-custom-field-filter-select="shortlist"]') !== null`,
      "Shortlist custom field filter loaded",
    );

    // Apply preset WITH custom_field -> narrows shortlist to Signed Shortlist Book
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="signed-shortlist"]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="signed-shortlist"]')?.getAttribute('aria-pressed') === 'true'`,
      "Signed shortlist preset active",
    );

    const afterSignedPreset = await session.evaluate<{
      hasSigned: boolean;
      hasUnsigned: boolean;
      fieldSlug: string;
      fieldValue: string;
    }>(`(() => {
      const text = document.body.textContent || "";
      return {
        hasSigned: text.includes("Signed Shortlist Book"),
        hasUnsigned: text.includes("Unsigned Shortlist Book"),
        fieldSlug: document.querySelector('[data-custom-field-filter-select="shortlist"]')?.value ?? "",
        fieldValue: document.querySelector('[data-custom-field-filter-value="shortlist"]')?.value ?? "",
      };
    })()`);
    expect(afterSignedPreset).toEqual({
      hasSigned: true,
      hasUnsigned: false,
      fieldSlug: "signed_copy",
      fieldValue: "true",
    });

    // Switch to text custom field, enter a value, and save a new shortlist preset
    await session.evaluate(`(() => {
      const select = document.querySelector('[data-custom-field-filter-select="shortlist"]');
      select.value = "gift_giver";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();
    })()`);
    await waitForCondition(
      `document.querySelector('[data-custom-field-filter-value="shortlist"]')?.tagName === 'INPUT'`,
      "Shortlist text custom field input rendered",
    );
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-custom-field-filter-value="shortlist"]');
      input.value = "alice";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-open-save-view-btn]')?.click();
      window.__flush();
    })()`);
    await waitForCondition(
      `document.querySelector('[data-save-view-name-input]') !== null`,
      "Shortlist save view form opened",
    );
    await session.evaluate(`(() => {
      const nameInput = document.querySelector('[data-save-view-name-input]');
      nameInput.value = "Alice shortlist";
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-save-view-submit]')?.click();
      window.__flush();
    })()`);

    await waitForCondition(
      `document.querySelector('[data-save-view-name-input]') === null`,
      "Shortlist save view form submitted",
    );
    expect(savePresetBodies.length).toBeGreaterThan(0);
    const submittedFiltersJson = savePresetBodies[savePresetBodies.length - 1] ?? "";
    expect(submittedFiltersJson).toContain('"custom_field"');
    expect(submittedFiltersJson).toContain('"field":"gift_giver"');
    expect(submittedFiltersJson).toContain('"operator":"contains"');
    expect(submittedFiltersJson).toContain('"value":"alice"');

    // Apply preset WITHOUT custom_field -> clears custom-field filter and shows both books again
    await session.evaluate(`(() => {
      document.querySelector('[data-saved-view-chip="all-shortlist"]')?.click();
      window.__flush();
    })()`);
    await waitForCondition(
      `document.querySelector('[data-saved-view-chip="all-shortlist"]')?.getAttribute('aria-pressed') === 'true'`,
      "All shortlist preset active",
    );

    const afterClearPreset = await session.evaluate<{
      hasSigned: boolean;
      hasUnsigned: boolean;
      fieldSlug: string;
    }>(`(() => {
      const text = document.body.textContent || "";
      return {
        hasSigned: text.includes("Signed Shortlist Book"),
        hasUnsigned: text.includes("Unsigned Shortlist Book"),
        fieldSlug: document.querySelector('[data-custom-field-filter-select="shortlist"]')?.value ?? "",
      };
    })()`);
    expect(afterClearPreset).toEqual({
      hasSigned: true,
      hasUnsigned: true,
      fieldSlug: "",
    });
  });
});
