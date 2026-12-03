import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("+page.svelte lazy slice hydration, cancellation, badge deltas, and scoped reloads in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_lazy_hydration_entry.svelte.ts",
      files: {
        "src/routes/__virtual_lazy_hydration_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          window.history.replaceState({}, "", "http://bookward.test/?view=sources");
          page.url = new URL("http://bookward.test/?view=sources");
          page.shallow = null;

          const makeBook = (id: number, title: string, status: string, score = 90, sourceId = 1) => ({
            id,
            title,
            author: "Author " + id,
            synopsis: "Synopsis for " + title,
            cover_url: "",
            source_url: "https://books.example/" + id,
            source_id: sourceId,
            source_name: "Curated",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-01-15",
            published_kind: "published",
            genres: ["Science Fiction"],
            series_label: null,
            score,
            metadata_confidence: 0.92,
            explanation: ["Matched reader taste"],
            reason: "Matched reader taste",
            status,
            recommendation_run_id: status === "recommended" ? "run-disc-1001" : "",
          });

          const serverState = {
            profileId: "profile-alpha",
            discoverBooks: [
              makeBook(101, "Discover Orbit", "recommended", 96),
              makeBook(102, "Discover Deep", "recommended", 91),
            ],
            shortlistBooks: [
              makeBook(201, "Saved Starlight", "saved", 93),
              makeBook(202, "Imported Nebula", "imported", 89),
            ],
            decisionBooks: [
              makeBook(301, "Passed Comet", "rejected", 78, 1),
              makeBook(302, "Deferred Horizon", "maybe_later", 83, 1),
            ],
            historyRows: [
              { id: 401, title: "Read Dune", author: "Frank Herbert", rating: 5, read_at: "2026-02-01" },
            ],
          };

          const buildScopedData = (view: string, profileId = serverState.profileId) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: profileId,
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: view === "discover" ? "run-disc-1001" : "",
            books:
              view === "discover"
                ? serverState.discoverBooks.map((b) => ({ ...b }))
                : view === "saved"
                  ? serverState.shortlistBooks.map((b) => ({ ...b }))
                  : [],
            recommendations_has_more: false,
            recommendation_genres: view === "discover" ? ["Science Fiction"] : [],
            decisions: view === "decisions" ? serverState.decisionBooks.map((b) => ({ ...b })) : [],
            decisions_has_more: false,
            decision_genres: view === "decisions" ? ["Science Fiction"] : [],
            history: view === "settings" ? serverState.historyRows.map((h) => ({ ...h })) : [],
            readCount: serverState.historyRows.length,
            shortlistCount: serverState.shortlistBooks.length,
            candidateCount: 6,
            acceptedCandidateCount: 6,
            priorDecisionCount: serverState.shortlistBooks.length + serverState.decisionBooks.length,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: view === "discover",
              saved: view === "saved",
              decisions: view === "decisions",
              history: view === "settings",
            },
            backupStatus:
              view === "settings"
                ? {
                    enabled: false,
                    interval_hours: 24,
                    retention_count: 10,
                    last_success_at: null,
                    last_error: null,
                    next_backup_at: null,
                    backups: [{ id: "snap-1", created_at: "2026-11-01T00:00:00Z", size_bytes: 4096 }],
                  }
                : null,
            catalogQuality:
              view === "settings"
                ? {
                    statuses: [{ quality_status: "accepted", count: 6 }],
                    identifiers: { total: 6, with_isbn13: 6, with_catalog_match: 6 },
                    flags: {},
                    version: "v1",
                    audit: {
                      status: "idle",
                      active: false,
                      mode: "incremental",
                      last_mode: null,
                      batch_size: 50,
                      subbatch_size: 10,
                      remaining: 0,
                      progress: 0,
                      started_at: null,
                      completed_at: null,
                      job_id: null,
                      last_error: null,
                      can_retry: true,
                    },
                  }
                : null,
            digestReview: { requested: false, ids: [], books: [] },
            sources: [
              {
                id: 2,
                name: "Sci-Fi Feed",
                label: "Sci-Fi Feed",
                url: "https://feeds.example/scifi.xml",
                kind: "web",
                enabled: 1,
                is_default: 0,
                is_custom: true,
                lifecycle: "permanent",
                filters: {
                  include_genres: [],
                  exclude_genres: [],
                  min_publication_year: null,
                  max_publication_year: null,
                },
                last_scanned_at: "2026-11-01T00:00:00Z",
                last_status: "ok:8",
                last_attempted_at: "2026-11-01T00:00:00Z",
              },
            ],
            profile: {
              goodreads_url: "https://www.goodreads.com/review/list_rss/123",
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
                smtp_security: "starttls",
                smtp_username_set: false,
                smtp_password_set: false,
                last_period: "",
                last_delivery: null,
              },
              llm_rerank: {
                enabled: false,
                provider: "",
                api_url: "",
                model: "",
                api_key_set: false,
              },
              api_tokens: [],
            },
            initialSourcesView: null,
            initialSettingsView: null,
          });

          const props = $state({
            data: buildScopedData("sources"),
            form: null as Record<string, unknown> | null,
          });

          const fetchLog: Array<{ url: string; profileHeader: string; aborted: boolean }> = [];
          const gotoLog: Array<{ url: string; opts: Record<string, unknown> }> = [];
          let refreshAllCount = 0;
          const deferredHydrations = new Map<string, () => void>();

          window.__mockGoto = async (url: string | URL, opts: Record<string, unknown> = {}) => {
            const parsed = new URL(String(url), "http://bookward.test");
            gotoLog.push({ url: parsed.pathname + parsed.search, opts });
            if (opts.shallow) {
              page.shallow = { url: parsed };
            } else {
              page.url = parsed;
              page.shallow = null;
              if (opts.refreshAll) {
                const nextView = parsed.searchParams.get("view") ?? "discover";
                props.data = buildScopedData(nextView);
              }
            }
          };

          window.__mockRefreshAll = async () => {
            refreshAllCount += 1;
            const activeUrl = page.shallow?.url ?? page.url;
            const nextView = activeUrl.searchParams.get("view") ?? "discover";
            props.data = buildScopedData(nextView);
          };

          let holdOverviewViews = new Set<string>();
          let fastPollMs = 0;
          let jobPollBehavior: Array<
            | { type: "network" }
            | { type: "status"; status: number; body: Record<string, unknown> }
          > = [];
          let refreshSourceSubmissions = 0;
          let nextRefreshJobId = "job-src-2";

          const nativeSetInterval = window.setInterval.bind(window);
          window.setInterval = ((handler: TimerHandler, timeout?: number, ...args: unknown[]) => {
            const effectiveMs =
              fastPollMs > 0 && (timeout === 2500 || timeout === 4000)
                ? fastPollMs
                : timeout;
            return nativeSetInterval(handler, effectiveMs, ...args);
          }) as typeof window.setInterval;

          window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
            const rawUrl = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, "http://bookward.test");
            const headers = new Headers(init?.headers);
            const entry = {
              url: parsed.pathname + parsed.search,
              profileHeader: headers.get("x-bookward-profile") ?? "",
              aborted: Boolean(init?.signal?.aborted),
            };
            fetchLog.push(entry);
            init?.signal?.addEventListener("abort", () => {
              entry.aborted = true;
            });

            if (parsed.pathname === "/api/overview") {
              const view = parsed.searchParams.get("view") ?? "discover";
              const makeResponse = () => {
                const scoped = buildScopedData(view);
                return new Response(
                  JSON.stringify({
                    recommendation_run_id: scoped.recommendation_run_id,
                    books: scoped.books,
                    recommendations_has_more: scoped.recommendations_has_more,
                    recommendation_genres: scoped.recommendation_genres,
                    decisions: scoped.decisions,
                    decisions_has_more: scoped.decisions_has_more,
                    decision_genres: scoped.decision_genres,
                    history: scoped.history,
                    readCount: scoped.readCount,
                    shortlistCount: scoped.shortlistCount,
                    candidateCount: scoped.candidateCount,
                    acceptedCandidateCount: scoped.acceptedCandidateCount,
                    priorDecisionCount: scoped.priorDecisionCount,
                    preparation: scoped.preparation,
                    hydrated: scoped.hydrated,
                  }),
                  {
                    status: 200,
                    headers: {
                      "content-type": "application/json",
                      "cache-control": "private, no-store",
                    },
                  },
                );
              };
              if (holdOverviewViews.has(view)) {
                return new Promise<Response>((resolve, reject) => {
                  init?.signal?.addEventListener("abort", () => {
                    reject(new DOMException("Aborted", "AbortError"));
                  });
                  deferredHydrations.set(view, () => resolve(makeResponse()));
                });
              }
              return Promise.resolve(makeResponse());
            }

            if (parsed.pathname === "/api/backups") {
              return Promise.resolve(
                new Response(
                  JSON.stringify({
                    enabled: false,
                    interval_hours: 24,
                    retention_count: 10,
                    last_success_at: null,
                    last_error: null,
                    next_backup_at: null,
                    backups: [],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                ),
              );
            }
            if (parsed.pathname === "/api/candidates/quality") {
              return Promise.resolve(
                new Response(
                  JSON.stringify(buildScopedData("settings").catalogQuality),
                  { status: 200, headers: { "content-type": "application/json" } },
                ),
              );
            }
            if (parsed.pathname.startsWith("/api/jobs/")) {
              const jobId = decodeURIComponent(parsed.pathname.slice("/api/jobs/".length));
              const next = jobPollBehavior.length > 0 ? jobPollBehavior.shift()! : null;
              if (next?.type === "network") {
                return Promise.reject(new TypeError("Failed to fetch"));
              }
              if (next?.type === "status") {
                return Promise.resolve(
                  new Response(JSON.stringify(next.body), {
                    status: next.status,
                    headers: {
                      "content-type": "application/json",
                      "cache-control": "private, no-store",
                    },
                  }),
                );
              }
              return Promise.resolve(
                new Response(
                  JSON.stringify({ id: jobId, kind: "source:2", status: "complete", result: { collected: 4, scored: 4 } }),
                  {
                    status: 200,
                    headers: {
                      "content-type": "application/json",
                      "cache-control": "private, no-store",
                    },
                  },
                ),
              );
            }
            if (parsed.pathname === "/api/reading-history" && (init?.method ?? "GET").toUpperCase() === "GET") {
              return Promise.resolve(
                new Response(
                  JSON.stringify({
                    items: serverState.historyRows.map((row) => ({
                      source: "manual",
                      created_at: "2026-02-01T00:00:00Z",
                      rank_score: null,
                      algorithm_score: 90,
                      algorithm_explanation: ["Matched reader taste"],
                      metadata_confidence: 0.9,
                      ...row,
                    })),
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                ),
              );
            }
            const deletePrefix = "/api/reading-history/";
            if (
              parsed.pathname.startsWith(deletePrefix) &&
              (init?.method ?? "GET").toUpperCase() === "DELETE"
            ) {
              const deletedId = Number(parsed.pathname.slice(deletePrefix.length));
              const body = init?.body ? JSON.parse(String(init.body)) : {};
              const removedRow = serverState.historyRows.find((r) => r.id === deletedId);
              serverState.historyRows = serverState.historyRows.filter((r) => r.id !== deletedId);
              const targetStatus = body.target_status === "shortlist" ? "saved" : "recommended";
              const restoredId = 400 + deletedId;
              const restoredBook = makeBook(
                restoredId,
                removedRow?.title ?? "Restored Read",
                targetStatus,
                94,
              );
              if (targetStatus === "saved") {
                serverState.shortlistBooks = [restoredBook, ...serverState.shortlistBooks];
              } else {
                serverState.discoverBooks = [restoredBook, ...serverState.discoverBooks];
              }
              return Promise.resolve(
                new Response(
                  JSON.stringify({
                    deleted_id: deletedId,
                    id: deletedId,
                    target_status: body.target_status ?? "discover",
                    updated_candidate_ids: [restoredId],
                    restored_candidates: [{ id: restoredId, status: targetStatus }],
                    still_suppressed_by_other_read: false,
                    job_id: "job-del-1",
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                ),
              );
            }
            return Promise.resolve(
              new Response(JSON.stringify({ ok: true }), {
                status: 200,
                headers: { "content-type": "application/json" },
              }),
            );
          };

          const previousStatuses = new Map<number, string>();

          window.__mockFormAction = async ({ action, formData }: { action: URL; formData: FormData }) => {
            const actionName = action.search.replace(/^\\?\\//, "");
            if (actionName === "decide") {
              const id = Number(formData.get("id"));
              const nextStatus = String(formData.get("status") || "maybe_later");
              const allKnown = [
                ...serverState.discoverBooks,
                ...serverState.shortlistBooks,
                ...serverState.decisionBooks,
              ];
              const target = allKnown.find((b) => b.id === id);
              if (target) {
                previousStatuses.set(id, target.status);
                serverState.discoverBooks = serverState.discoverBooks.filter((b) => b.id !== id);
                serverState.shortlistBooks = serverState.shortlistBooks.filter((b) => b.id !== id);
                serverState.decisionBooks = serverState.decisionBooks.filter((b) => b.id !== id);
                const updated = { ...target, status: nextStatus };
                if (nextStatus === "saved") serverState.shortlistBooks.unshift(updated);
                else if (nextStatus === "recommended") serverState.discoverBooks.unshift(updated);
                else serverState.decisionBooks.unshift(updated);
              }
              const decisionId = 900 + id;
              return {
                result: {
                  type: "success",
                  status: 200,
                  data: {
                    message: "Decision recorded.",
                    id,
                    undo_id: decisionId,
                    undo_decisions: [{ id, decision_id: decisionId }],
                    undo_label: nextStatus,
                    delta: { books: [{ id, status: nextStatus }] },
                  },
                },
                apply: async () => {
                  props.form = {
                    message: "Decision recorded.",
                    id,
                    undo_id: decisionId,
                    undo_decisions: [{ id, decision_id: decisionId }],
                    undo_label: nextStatus,
                  };
                },
              };
            }
            if (actionName === "undoDecision") {
              const id = Number(formData.get("id"));
              const priorStatus = previousStatuses.get(id) ?? "rejected";
              const target = [
                ...serverState.shortlistBooks,
                ...serverState.discoverBooks,
                ...serverState.decisionBooks,
              ].find((b) => b.id === id);
              if (target) {
                serverState.shortlistBooks = serverState.shortlistBooks.filter((b) => b.id !== id);
                serverState.discoverBooks = serverState.discoverBooks.filter((b) => b.id !== id);
                serverState.decisionBooks = serverState.decisionBooks.filter((b) => b.id !== id);
                const restored = { ...target, status: priorStatus };
                if (priorStatus === "saved" || priorStatus === "imported") {
                  serverState.shortlistBooks.unshift(restored);
                } else if (priorStatus === "recommended") {
                  serverState.discoverBooks.unshift(restored);
                } else {
                  serverState.decisionBooks.unshift(restored);
                }
              }
              return {
                result: {
                  type: "success",
                  status: 200,
                  data: {
                    message: "Undone.",
                    delta: { books: [{ id, status: priorStatus }] },
                  },
                },
              };
            }
            if (actionName === "markRead") {
              const id = Number(formData.get("id"));
              serverState.shortlistBooks = serverState.shortlistBooks.filter((b) => b.id !== id);
              return {
                result: {
                  type: "success",
                  status: 200,
                  data: {
                    message: "Marked as read.",
                    delta: {
                      books: [{ id, status: "read" }],
                      read: { id: 999, candidate_id: id, title: "Saved Starlight", author: "Author 201", rating: 5, read_at: "2026-11-02" },
                    },
                  },
                },
              };
            }
            if (actionName === "toggleDefault") {
              const enabled = Number(formData.get("enabled") ?? 0);
              return {
                result: {
                  type: "success",
                  status: 200,
                  data: {
                    message: "Updated default source.",
                    reloadWorkspace: false,
                    delta: {
                      profile: { default_source_enabled: enabled },
                      sourceToggle: { id: 1, enabled: Boolean(enabled), isDefault: true },
                    },
                  },
                },
              };
            }
            if (actionName === "refreshSource") {
              refreshSourceSubmissions += 1;
              const id = Number(formData.get("id"));
              return {
                result: {
                  type: "success",
                  status: 200,
                  data: {
                    message: "Source refresh queued.",
                    job_id: nextRefreshJobId,
                    delta: { sourcePatch: { id } },
                  },
                },
                apply: async () => {
                  props.form = { message: "Source refresh queued." };
                },
              };
            }
            // Workspace reload actions (runSync, importOpml, importCsv, restoreBackup, connectGoodreads, rebuildEmbeddings, auditCatalog, retryCatalogAudit)
            return {
              result: {
                type: "success",
                status: 200,
                data: {
                  message: actionName + " completed.",
                  reloadWorkspace: true,
                },
              },
              apply: async () => {
                props.form = { message: actionName + " completed." };
              },
            };
          };

          mount(ReaderPage, {
            target: document.getElementById("app")!,
            props,
          });

          (window as unknown as Record<string, unknown>).__harness = {
            flush: flushSync,
            fetchLog,
            gotoLog,
            getRefreshAllCount: () => refreshAllCount,
            holdOverview: (views: string[]) => {
              holdOverviewViews = new Set(views);
            },
            releaseOverview: (view: string) => {
              const fn = deferredHydrations.get(view);
              deferredHydrations.delete(view);
              fn?.();
            },
            switchProfile: (nextProfileId: string) => {
              serverState.profileId = nextProfileId;
              const activeUrl = page.shallow?.url ?? page.url;
              const view = activeUrl.searchParams.get("view") ?? "discover";
              props.data = buildScopedData(view, nextProfileId);
              flushSync();
            },
            prepareRemoveReadLazyScenario: () => {
              fastPollMs = 0;
              serverState.profileId = "profile-remove-lazy";
              serverState.shortlistBooks = [
                makeBook(201, "Saved Starlight", "saved", 93),
                makeBook(202, "Imported Nebula", "imported", 89),
              ];
              serverState.historyRows = [
                { id: 401, title: "Read Dune", author: "Frank Herbert", rating: 5, read_at: "2026-02-01" },
                { id: 402, title: "Read Hyperion", author: "Dan Simmons", rating: 4, read_at: "2026-01-20" },
              ];
              window.history.replaceState({}, "", "http://bookward.test/?view=saved");
              page.url = new URL("http://bookward.test/?view=saved");
              page.shallow = null;
              props.data = buildScopedData("saved", "profile-remove-lazy");
              flushSync();
            },
            configureJobPollingTest: (opts: {
              fastMs: number;
              jobId?: string;
              initialActiveOverviewJob?: boolean;
              queue: Array<
                | { type: "network" }
                | { type: "status"; status: number; body: Record<string, unknown> }
              >;
            }) => {
              fastPollMs = opts.fastMs;
              jobPollBehavior = [...opts.queue];
              refreshSourceSubmissions = 0;
              if (opts.jobId) nextRefreshJobId = opts.jobId;
              window.history.replaceState({}, "", "http://bookward.test/?view=sources");
              page.url = new URL("http://bookward.test/?view=sources");
              page.shallow = null;
              const nextData = buildScopedData("sources") as Record<string, unknown>;
              if (opts.initialActiveOverviewJob) {
                nextData.overviewJobs = {
                  active: true,
                  source_ids: [2],
                  sync: false,
                  score: false,
                  job_ids: [nextRefreshJobId],
                };
              }
              props.data = nextData as ReturnType<typeof buildScopedData>;
              flushSync();
            },
            setJobQueue: (
              queue: Array<
                | { type: "network" }
                | { type: "status"; status: number; body: Record<string, unknown> }
              >,
              jobId?: string,
            ) => {
              jobPollBehavior = [...queue];
              if (jobId) nextRefreshJobId = jobId;
            },
            resetJobPollingTest: () => {
              fastPollMs = 0;
              jobPollBehavior = [];
            },
            getRefreshSourceSubmissions: () => refreshSourceSubmissions,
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

  it("lazily hydrates unvisited views with accessible loading states, cancels stale requests, keeps shortlist badges and restorability exact, and scopes workspace reloads without Discover runs", async () => {
    // 1. Initial load on /?view=sources makes zero /api/overview calls and shows server shortlist badge (2)
    const initialCheck = await session.evaluate<{
      overviewFetches: string[];
      shortlistNavText: string;
    }>(`
      (() => {
        const h = window.__harness;
        const navBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Shortlist")
        );
        return {
          overviewFetches: h.fetchLog.map((f) => f.url),
          shortlistNavText: navBtn?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
        };
      })()
    `);
    expect(initialCheck.overviewFetches).toEqual([]);
    expect(initialCheck.shortlistNavText).toContain("2");

    // 2. Hold History hydration, click History -> renders accessible loading state, sends x-bookward-profile, no false empty state
    const historyLoadingState = await session.evaluate<{
      mainText: string;
      hasBusySection: boolean;
      lastFetch: { url: string; profileHeader: string; aborted: boolean };
    }>(`
      (() => {
        const h = window.__harness;
        h.holdOverview(["decisions"]);
        const historyBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("History")
        );
        historyBtn.click();
        h.flush();
        return {
          mainText: document.querySelector("main")?.textContent ?? "",
          hasBusySection: Boolean(document.querySelector('main [aria-busy="true"]')),
          lastFetch: h.fetchLog.at(-1),
        };
      })()
    `);
    expect(historyLoadingState.mainText).toContain("Loading past decisions…");
    expect(historyLoadingState.mainText).not.toContain("No past decisions");
    expect(historyLoadingState.hasBusySection).toBe(true);
    expect(historyLoadingState.lastFetch).toEqual({
      url: "/api/overview?view=decisions&filter=all",
      profileHeader: "profile-alpha",
      aborted: false,
    });

    // Release History hydration -> cards render, and Save / Undo before Shortlist hydration keep badge exact (2 -> 3 -> 2 -> 3)
    const triageBeforeShortlistHydration = await session.evaluate<{
      titles: string[];
      hasReturnToDiscoverBeforeDisable: boolean;
      hasReturnToDiscoverAfterDisable: boolean;
      badgeAfterSave: string;
      badgeAfterUndo: string;
      badgeAfterResave: string;
    }>(`
      (async () => {
        const h = window.__harness;
        h.holdOverview([]);
        h.releaseOverview("decisions");
        await new Promise((r) => setTimeout(r, 40));
        h.flush();

        const getBadge = () => {
          const navBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
            b.textContent?.includes("Shortlist")
          );
          return navBtn?.textContent?.replace(/\\s+/g, " ").trim() ?? "";
        };

        const titles = Array.from(document.querySelectorAll("article h2")).map((el) => el.textContent?.trim() ?? "");
        const hasReturnToDiscoverBeforeDisable = Array.from(
          document.querySelectorAll('article button[data-card-action="restore"]')
        ).some((b) => !b.disabled);

        // Save Deferred Horizon (id 302) from History while Shortlist is still unhydrated
        const saveBtn = document.querySelector('article button[data-card-action="save"]');
        saveBtn.closest("form").requestSubmit(saveBtn);
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const badgeAfterSave = getBadge();

        // Undo returns badge to 2
        const undoBtn = document.querySelector("[data-undo-button]");
        undoBtn.closest("form").requestSubmit(undoBtn);
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const badgeAfterUndo = getBadge();

        // Re-save Deferred Horizon -> badge is 3
        const resaveBtn = document.querySelector('article button[data-card-action="save"]');
        resaveBtn.closest("form").requestSubmit(resaveBtn);
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const badgeAfterResave = getBadge();

        // Navigate to Sources, disable built-in default source, return to History -> Return to Discover disables immediately via default_source_id
        const sourcesBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Sources")
        );
        sourcesBtn.click();
        h.flush();
        for (let i = 0; i < 30 && !document.querySelector('form[action*="?/toggleDefault"]'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const defaultToggleForm = document.querySelector('form[action*="?/toggleDefault"]');
        defaultToggleForm.requestSubmit();
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const historyBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("History")
        );
        historyBtn.click();
        h.flush();
        const hasReturnToDiscoverAfterDisable = Array.from(
          document.querySelectorAll('article button[data-card-action="restore"]')
        ).some((b) => !b.disabled);

        return {
          titles,
          hasReturnToDiscoverBeforeDisable,
          hasReturnToDiscoverAfterDisable,
          badgeAfterSave,
          badgeAfterUndo,
          badgeAfterResave,
        };
      })()
    `);
    expect(triageBeforeShortlistHydration.titles).toEqual([
      "Passed Comet",
      "Deferred Horizon",
    ]);
    expect(triageBeforeShortlistHydration.hasReturnToDiscoverBeforeDisable).toBe(true);
    expect(triageBeforeShortlistHydration.hasReturnToDiscoverAfterDisable).toBe(false);
    expect(triageBeforeShortlistHydration.badgeAfterSave).toContain("3");
    expect(triageBeforeShortlistHydration.badgeAfterUndo).toContain("2");
    expect(triageBeforeShortlistHydration.badgeAfterResave).toContain("3");

    // 3. Click Shortlist -> hydrates saved slice once, shows all 3 shortlisted items, Remove updates badge to 2, Mark Read updates badge to 1
    const shortlistHydrated = await session.evaluate<{
      loadingText: string;
      hydratedTitles: string[];
      badgeAfterHydration: string;
      badgeAfterRemove: string;
      badgeAfterMarkRead: string;
    }>(`
      (async () => {
        const h = window.__harness;
        h.holdOverview(["saved"]);
        const shortlistBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Shortlist")
        );
        shortlistBtn.click();
        h.flush();
        const loadingText = document.querySelector("main")?.textContent ?? "";

        h.holdOverview([]);
        h.releaseOverview("saved");
        await new Promise((r) => setTimeout(r, 40));
        h.flush();

        const getBadge = () =>
          Array.from(document.querySelectorAll("header nav button"))
            .find((b) => b.textContent?.includes("Shortlist"))
            ?.textContent?.replace(/\\s+/g, " ")
            .trim() ?? "";

        const hydratedTitles = Array.from(document.querySelectorAll("article h2")).map(
          (el) => el.textContent?.trim() ?? ""
        );
        const badgeAfterHydration = getBadge();

        const removeBtn = document.querySelector('article button[data-card-action="restore"]');
        removeBtn.closest("form").requestSubmit(removeBtn);
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const badgeAfterRemove = getBadge();

        const markReadTrigger = document.querySelector('article button[data-card-action="mark-read"]');
        markReadTrigger.click();
        h.flush();
        for (let i = 0; i < 30 && !document.querySelector('dialog form[action*="?/markRead"]'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const markReadForm = document.querySelector('dialog form[action*="?/markRead"]');
        markReadForm.requestSubmit();
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const badgeAfterMarkRead = getBadge();

        return {
          loadingText,
          hydratedTitles,
          badgeAfterHydration,
          badgeAfterRemove,
          badgeAfterMarkRead,
        };
      })()
    `);
    expect(shortlistHydrated.loadingText).toContain("Loading your shortlist…");
    expect(shortlistHydrated.loadingText).not.toContain("Your shortlist is empty");
    expect(shortlistHydrated.hydratedTitles).toHaveLength(3);
    expect(shortlistHydrated.badgeAfterHydration).toContain("3");
    expect(shortlistHydrated.badgeAfterRemove).toContain("2");
    expect(shortlistHydrated.badgeAfterMarkRead).toContain("1");

    // 4. Cancel stale Discover request on view switch & profile switch, then hydrate Discover and verify Back/Forward popstate
    const discoverAndHistoryNav = await session.evaluate<{
      abortedOnViewExit: boolean;
      abortedOnProfileSwitch: boolean;
      discoverTitles: string[];
      badgeAfterPassAndLater: string;
      discoverOverviewCallsForBeta: number;
      viewAfterBack: string;
      viewAfterForward: string;
    }>(`
      (async () => {
        const h = window.__harness;
        h.holdOverview(["discover"]);
        const discoverBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Discover")
        );
        discoverBtn.click();
        h.flush();
        const firstDiscoverFetch = h.fetchLog.at(-1);

        // Switch away to Sources before Discover resolves -> aborts in-flight fetch!
        const sourcesBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Sources")
        );
        sourcesBtn.click();
        h.flush();
        const abortedOnViewExit = firstDiscoverFetch.aborted;

        // Re-enter Discover, then switch profile mid-flight -> aborts alpha profile fetch and starts beta profile fetch!
        discoverBtn.click();
        h.flush();
        const alphaDiscoverFetch = h.fetchLog.at(-1);
        h.switchProfile("profile-beta");
        await new Promise((r) => setTimeout(r, 20));
        h.flush();
        const abortedOnProfileSwitch = alphaDiscoverFetch.aborted;

        // Release Discover for profile-beta
        h.holdOverview([]);
        h.releaseOverview("discover");
        await new Promise((r) => setTimeout(r, 40));
        h.flush();
        const discoverTitles = Array.from(document.querySelectorAll("article h2")).map(
          (el) => el.textContent?.trim() ?? ""
        );

        // Exercise Pass (reject) and Maybe later (maybe_later) on Discover -> Shortlist badge stays 1
        const passDiscoverBtn = document.querySelector('article button[data-card-action="pass"]');
        passDiscoverBtn.closest("form").requestSubmit(passDiscoverBtn);
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const laterDiscoverBtn = document.querySelector('article button[data-card-action="later"]');
        laterDiscoverBtn.closest("form").requestSubmit(laterDiscoverBtn);
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const badgeAfterPassAndLater =
          Array.from(document.querySelectorAll("header nav button"))
            .find((b) => b.textContent?.includes("Shortlist"))
            ?.textContent?.replace(/\\s+/g, " ")
            .trim() ?? "";

        // Navigate to Sources and back via popstate -> no duplicate Discover hydration
        sourcesBtn.click();
        h.flush();
        window.history.back();
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const viewAfterBack = window.location.search || "/";
        window.history.forward();
        await new Promise((r) => setTimeout(r, 30));
        h.flush();
        const viewAfterForward = window.location.search;

        const discoverOverviewCallsForBeta = h.fetchLog.filter(
          (f) => f.url === "/api/overview?view=discover" && f.profileHeader === "profile-beta"
        ).length;

        return {
          abortedOnViewExit,
          abortedOnProfileSwitch,
          discoverTitles,
          badgeAfterPassAndLater,
          discoverOverviewCallsForBeta,
          viewAfterBack,
          viewAfterForward,
        };
      })()
    `);
    expect(discoverAndHistoryNav.abortedOnViewExit).toBe(true);
    expect(discoverAndHistoryNav.abortedOnProfileSwitch).toBe(true);
    expect(discoverAndHistoryNav.discoverTitles).toEqual([
      "Saved Starlight",
      "Discover Orbit",
      "Discover Deep",
    ]);
    expect(discoverAndHistoryNav.badgeAfterPassAndLater).toContain("1");
    expect(discoverAndHistoryNav.discoverOverviewCallsForBeta).toBe(1);
    expect(discoverAndHistoryNav.viewAfterBack).toBe("/");
    expect(discoverAndHistoryNav.viewAfterForward).toBe("?view=sources");

    // 5. Workspace reload actions on Sources and Settings reload ONLY the active view (zero Discover runs) and clear stale cached slices
    const reloadResults = await session.evaluate<{
      reloadGotos: Array<{ url: string; opts: Record<string, unknown> }>;
      refreshAllCount: number;
      discoverFetchesDuringReloads: number;
      rehydratedDiscoverAfterReload: number;
      settingsHistoryLoadingText: string;
      settingsHydratedReadTitle: string;
    }>(`
      (async () => {
        const h = window.__harness;
        h.gotoLog.length = 0;
        const fetchCountBefore = h.fetchLog.length;

        for (let i = 0; i < 30 && !document.querySelector('form[action*="?/runSync"]'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }

        // On Sources (?view=sources after shallow nav): trigger runSync and importOpml
        for (const selector of [
          'form[action*="?/runSync"]',
          'form[action*="?/importOpml"]',
        ]) {
          const form = document.querySelector(selector);
          form.dispatchEvent(new SubmitEvent("submit", { bubbles: true, cancelable: true }));
          await new Promise((r) => setTimeout(r, 30));
          h.flush();
        }

        // Shallow-switch to Settings (?view=settings): verify lazy history loading state inside SettingsView, then release and trigger reload actions
        h.holdOverview(["settings"]);
        const settingsBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Settings")
        );
        settingsBtn.click();
        h.flush();
        for (let i = 0; i < 30 && !document.getElementById("csv-import-settings"); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const settingsHistoryLoadingText = document.querySelector("main")?.textContent ?? "";
        h.holdOverview([]);
        h.releaseOverview("settings");
        await new Promise((r) => setTimeout(r, 40));
        h.flush();
        const settingsHydratedReadTitle = document.querySelector("main")?.textContent ?? "";

        for (const selector of [
          'form[action*="?/importCsv"]',
          'form[action*="?/connectGoodreads"]',
          'form[action*="?/rebuildEmbeddings"]',
          'form[action*="?/auditCatalog"]',
          'form[action*="?/retryCatalogAudit"]',
          'form[action*="?/restoreBackup"]',
        ]) {
          const form = document.querySelector(selector);
          if (form) {
            form.dispatchEvent(new SubmitEvent("submit", { bubbles: true, cancelable: true }));
            await new Promise((r) => setTimeout(r, 30));
            h.flush();
          }
        }

        const fetchesDuringReloads = h.fetchLog.slice(fetchCountBefore);
        const discoverFetchesDuringReloads = fetchesDuringReloads.filter((f) =>
          f.url.startsWith("/api/overview?view=discover")
        ).length;

        const reloadGotos = h.gotoLog.filter((g) => Boolean(g.opts?.refreshAll));
        const refreshAllCount = h.getRefreshAllCount();

        // Now click Discover -> because cached Discover slice was marked stale on reload, it re-hydrates fresh!
        const beforeDiscoverClick = h.fetchLog.length;
        const discoverBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Discover")
        );
        discoverBtn.click();
        await new Promise((r) => setTimeout(r, 40));
        h.flush();
        const rehydratedDiscoverAfterReload = h.fetchLog
          .slice(beforeDiscoverClick)
          .filter((f) => f.url === "/api/overview?view=discover").length;

        return {
          reloadGotos,
          refreshAllCount,
          discoverFetchesDuringReloads,
          rehydratedDiscoverAfterReload,
          settingsHistoryLoadingText,
          settingsHydratedReadTitle,
        };
      })()
    `);
    expect(reloadResults.settingsHistoryLoadingText).toContain("Loading recent reads…");
    expect(reloadResults.settingsHydratedReadTitle).toContain("Read Dune");
    expect(reloadResults.discoverFetchesDuringReloads).toBe(0);
    expect(
      reloadResults.reloadGotos.every(
        (g) => g.url === "/?view=sources" || g.url === "/?view=settings",
      ),
    ).toBe(true);
    expect(reloadResults.reloadGotos.length + reloadResults.refreshAllCount).toBeGreaterThanOrEqual(6);
    expect(reloadResults.rehydratedDiscoverAfterReload).toBe(1);
  });

  it("scopes workspace reloads, preserves ReadingHistoryPanel cache and focus, and re-hydrates Shortlist when removing an unhydrated read candidate", async () => {
    const outcome = await session.evaluate<{
      reloadGotos: Array<{ url: string; opts: Record<string, unknown> }>;
      discoverFetchesDuringDelete: number;
      historyListRefetchesDuringDelete: number;
      focusedTriggerAfterDelete: string | null;
      shortlistBadgeAfterDelete: string;
      shortlistRehydratedFetches: number;
      shortlistTitlesAfterNav: string[];
    }>(`
      (async () => {
        const h = window.__harness;
        h.prepareRemoveReadLazyScenario();
        h.gotoLog.length = 0;

        // Shallow-navigate from Shortlist (?view=saved) to History -> Read (?view=decisions&filter=read)
        const historyBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("History")
        );
        historyBtn.click();
        h.flush();
        const readChip = Array.from(document.querySelectorAll('section[aria-label="History filters"] button')).find(
          (b) => b.textContent?.includes("Read")
        );
        readChip.click();
        h.flush();

        for (let i = 0; i < 30 && !document.querySelector('[data-remove-read-trigger="history-401"]'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }

        const fetchIndexBeforeDelete = h.fetchLog.length;
        h.gotoLog.length = 0;

        const trigger401 = document.querySelector('[data-remove-read-trigger="history-401"]');
        trigger401.focus();
        trigger401.click();
        h.flush();

        for (let i = 0; i < 30 && !document.querySelector("dialog#remove-read-dialog[open]"); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }

        const dialog = document.querySelector("dialog#remove-read-dialog[open]");
        dialog.querySelector('[data-remove-read-option="shortlist"]').click();
        h.flush();
        dialog.querySelector("[data-remove-read-submit]").click();

        for (let i = 0; i < 30 && document.querySelector("dialog#remove-read-dialog[open]"); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        await new Promise((r) => setTimeout(r, 30));
        h.flush();

        const fetchesDuringDelete = h.fetchLog.slice(fetchIndexBeforeDelete);
        const discoverFetchesDuringDelete = fetchesDuringDelete.filter((f) =>
          f.url.startsWith("/api/overview?view=discover")
        ).length;
        const historyListRefetchesDuringDelete = fetchesDuringDelete.filter(
          (f) => f.url === "/api/reading-history"
        ).length;
        const reloadGotos = h.gotoLog.filter((g) => Boolean(g.opts?.refreshAll));
        const focusedTriggerAfterDelete =
          document.activeElement?.getAttribute("data-remove-read-trigger") ?? null;

        const shortlistBtn = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          b.textContent?.includes("Shortlist")
        );
        const shortlistBadgeAfterDelete =
          shortlistBtn?.querySelector(".badge")?.textContent?.trim() ?? "";

        const fetchIndexBeforeShortlistNav = h.fetchLog.length;
        shortlistBtn.click();
        await new Promise((r) => setTimeout(r, 40));
        h.flush();

        const shortlistRehydratedFetches = h.fetchLog
          .slice(fetchIndexBeforeShortlistNav)
          .filter((f) => f.url === "/api/overview?view=saved").length;
        const shortlistTitlesAfterNav = Array.from(
          document.querySelectorAll("main article[data-book-card] h2")
        ).map((el) => el.textContent?.trim() ?? "");

        return {
          reloadGotos,
          discoverFetchesDuringDelete,
          historyListRefetchesDuringDelete,
          focusedTriggerAfterDelete,
          shortlistBadgeAfterDelete,
          shortlistRehydratedFetches,
          shortlistTitlesAfterNav,
        };
      })()
    `);

    expect(outcome.discoverFetchesDuringDelete).toBe(0);
    expect(outcome.historyListRefetchesDuringDelete).toBe(0);
    expect(outcome.reloadGotos.map((g) => g.url)).toEqual([
      "/?view=decisions&filter=read",
    ]);
    expect(outcome.focusedTriggerAfterDelete).toBe("history-402");
    expect(outcome.shortlistBadgeAfterDelete).toBe("3");
    expect(outcome.shortlistRehydratedFetches).toBe(1);
    expect(outcome.shortlistTitlesAfterNav).toContain("Read Dune");
  });

  it("stops polling after prolonged 5xx/network failures, clears pending indicators, and permits manual retry without poll storms", async () => {
    const outcome = await session.evaluate<{
      initialScanningRendered: boolean;
      initialRefreshBusy: boolean;
      blockedDuplicateSubmitWhileScanning: number;
      jobPollsAfter5Failures: number;
      overviewPollsDuringFailure: number;
      scanningClearedAfterProlongedFailure: boolean;
      refreshUnlockedAfterProlongedFailure: boolean;
      alertMessageAfter5xx: string;
      extraJobPollsWhileIdle: number;
      jobPollsAfterNetworkExhaustion: number;
      alertMessageAfterNetwork: string;
      extraJobPollsWhileIdle2: number;
      retryJobPollsOnRecovery: number;
      settledCleanlyAfterRetry: boolean;
      extraJobPollsAfterCompletion: number;
    }>(`
      (async () => {
        const h = window.__harness;
        h.fetchLog.length = 0;

        // Start on ?view=sources with an active overviewJob ("job-src-2") whose polls fail 5 times with 503
        h.configureJobPollingTest({
          fastMs: 20,
          jobId: "job-src-2",
          initialActiveOverviewJob: true,
          queue: Array.from({ length: 8 }, () => ({
            type: "status",
            status: 503,
            body: { message: "Service temporarily unavailable." },
          })),
        });

        for (let i = 0; i < 40 && !document.querySelector('button[aria-label="Refresh Sci-Fi Feed"]'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const refreshBtn = () =>
          document.querySelector('button[aria-label="Refresh Sci-Fi Feed"]');
        const refreshForm = () =>
          document.querySelector('form[action*="?/refreshSource"]');

        const initialScanningRendered = Boolean(
          document.querySelector('[data-view="sources"]')?.textContent?.includes("Scanning…"),
        );
        const initialRefreshBusy =
          refreshBtn()?.getAttribute("aria-disabled") === "true" &&
          refreshBtn()?.getAttribute("aria-busy") === "true";

        // Submitting refresh while scanning is active must be blocked by pending-action guard
        refreshForm()?.dispatchEvent(new SubmitEvent("submit", { bubbles: true, cancelable: true }));
        const blockedDuplicateSubmitWhileScanning = h.getRefreshSourceSubmissions();

        // Wait for the 5 consecutive 503 poll attempts to exhaust
        for (
          let i = 0;
          i < 50 &&
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length < 5;
          i++
        ) {
          await new Promise((r) => setTimeout(r, 15));
        }
        await new Promise((r) => setTimeout(r, 30));
        h.flush();

        const jobPollsAfter5Failures = h.fetchLog.filter(
          (f) => f.url === "/api/jobs/job-src-2",
        ).length;
        const overviewPollsDuringFailure = h.fetchLog.filter((f) =>
          f.url.startsWith("/api/overview"),
        ).length;
        const sourcesTextAfterFailure =
          document.querySelector('[data-view="sources"]')?.textContent ?? "";
        const scanningClearedAfterProlongedFailure =
          !sourcesTextAfterFailure.includes("Scanning…") &&
          sourcesTextAfterFailure.includes("Scanned Nov 1");
        const refreshUnlockedAfterProlongedFailure =
          refreshBtn()?.getAttribute("aria-disabled") === "false" &&
          refreshBtn()?.getAttribute("aria-busy") === "false";
        const alertMessageAfter5xx =
          document.body.textContent?.includes("Service temporarily unavailable.")
            ? "Service temporarily unavailable."
            : "";

        // Wait 120ms (~6 fast poll intervals) to verify ZERO further poll requests fire
        await new Promise((r) => setTimeout(r, 120));
        const extraJobPollsWhileIdle =
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length -
          jobPollsAfter5Failures;

        // Manual retry #1 (coalesced to same job ID "job-src-2") encountering 5 consecutive network errors
        h.setJobQueue(
          Array.from({ length: 8 }, () => ({ type: "network" })),
          "job-src-2",
        );
        const countBeforeNetworkRetry = h.fetchLog.filter(
          (f) => f.url === "/api/jobs/job-src-2",
        ).length;
        refreshForm()?.dispatchEvent(
          new SubmitEvent("submit", { bubbles: true, cancelable: true }),
        );

        for (
          let i = 0;
          i < 50 &&
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length -
            countBeforeNetworkRetry <
            5;
          i++
        ) {
          await new Promise((r) => setTimeout(r, 15));
        }
        await new Promise((r) => setTimeout(r, 30));
        h.flush();

        const jobPollsAfterNetworkExhaustion =
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length -
          countBeforeNetworkRetry;
        const alertMessageAfterNetwork = document.body.textContent?.includes(
          "Bookward's recommendation engine is unavailable.",
        )
          ? "Bookward's recommendation engine is unavailable."
          : "";

        await new Promise((r) => setTimeout(r, 120));
        const extraJobPollsWhileIdle2 =
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length -
          (countBeforeNetworkRetry + jobPollsAfterNetworkExhaustion);

        // Manual retry #2 once engine recovers: 1 running response + 1 complete response, zero poll storms
        h.setJobQueue(
          [
            {
              type: "status",
              status: 200,
              body: { id: "job-src-2", kind: "source:2", status: "running" },
            },
            {
              type: "status",
              status: 200,
              body: {
                id: "job-src-2",
                kind: "source:2",
                status: "complete",
                result: { collected: 6, scored: 6 },
              },
            },
          ],
          "job-src-2",
        );
        const countBeforeRecoveryRetry = h.fetchLog.filter(
          (f) => f.url === "/api/jobs/job-src-2",
        ).length;
        const refreshAllBeforeRecovery = h.getRefreshAllCount();
        refreshForm()?.dispatchEvent(
          new SubmitEvent("submit", { bubbles: true, cancelable: true }),
        );

        for (
          let i = 0;
          i < 50 &&
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length -
            countBeforeRecoveryRetry <
            2;
          i++
        ) {
          await new Promise((r) => setTimeout(r, 15));
        }
        await new Promise((r) => setTimeout(r, 40));
        h.flush();

        const retryJobPollsOnRecovery =
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length -
          countBeforeRecoveryRetry;
        const settledCleanlyAfterRetry =
          !document
            .querySelector('[data-view="sources"]')
            ?.textContent?.includes("Scanning…") &&
          refreshBtn()?.getAttribute("aria-disabled") === "false" &&
          h.getRefreshAllCount() === refreshAllBeforeRecovery + 1;

        await new Promise((r) => setTimeout(r, 120));
        const extraJobPollsAfterCompletion =
          h.fetchLog.filter((f) => f.url === "/api/jobs/job-src-2").length -
          (countBeforeRecoveryRetry + retryJobPollsOnRecovery);
        h.resetJobPollingTest();

        return {
          initialScanningRendered,
          initialRefreshBusy,
          blockedDuplicateSubmitWhileScanning,
          jobPollsAfter5Failures,
          overviewPollsDuringFailure,
          scanningClearedAfterProlongedFailure,
          refreshUnlockedAfterProlongedFailure,
          alertMessageAfter5xx,
          extraJobPollsWhileIdle,
          jobPollsAfterNetworkExhaustion,
          alertMessageAfterNetwork,
          extraJobPollsWhileIdle2,
          retryJobPollsOnRecovery,
          settledCleanlyAfterRetry,
          extraJobPollsAfterCompletion,
        };
      })()
    `);

    expect(outcome).toEqual({
      initialScanningRendered: true,
      initialRefreshBusy: true,
      blockedDuplicateSubmitWhileScanning: 0,
      jobPollsAfter5Failures: 5,
      overviewPollsDuringFailure: 0,
      scanningClearedAfterProlongedFailure: true,
      refreshUnlockedAfterProlongedFailure: true,
      alertMessageAfter5xx: "Service temporarily unavailable.",
      extraJobPollsWhileIdle: 0,
      jobPollsAfterNetworkExhaustion: 5,
      alertMessageAfterNetwork:
        "Bookward's recommendation engine is unavailable.",
      extraJobPollsWhileIdle2: 0,
      retryJobPollsOnRecovery: 2,
      settledCleanlyAfterRetry: true,
      extraJobPollsAfterCompletion: 0,
    });
  });
});

describe("+page.svelte drained-slice refills, page-size clamping, single retry alerts, and focus handoff in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_drained_refill_entry.svelte.ts",
      files: {
        "src/routes/__virtual_drained_refill_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          window.history.replaceState({}, "", "http://bookward.test/");
          page.url = new URL("http://bookward.test/");
          page.shallow = null;

          const makeBook = (id: number, title: string, status: string, score = 95 - id * 0.1, genres = ["Science Fiction"]) => ({
            id,
            title,
            author: "Author " + id,
            synopsis: "Synopsis for " + title,
            cover_url: "",
            source_url: "https://books.example/" + id,
            source_id: 1,
            source_name: "Curated",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-01-15",
            published_kind: "published",
            genres,
            series_label: null,
            score,
            metadata_confidence: 0.92,
            explanation: ["Matched reader taste"],
            reason: "Matched reader taste",
            status,
            recommendation_run_id: status === "recommended" ? "run-refill-1001" : "",
          });

          const serverPool = {
            recommended: Array.from({ length: 19 }, (_, idx) =>
              makeBook(
                101 + idx,
                (idx >= 9 && idx <= 11 ? "Solarpunk " : "Discover ") + (101 + idx),
                "recommended",
                96 - idx * 0.5,
                idx >= 9 && idx <= 11 ? ["Science Fiction", "Climate"] : ["Science Fiction"],
              ),
            ),
            decisions: [
              makeBook(301, "Decision One", "maybe_later", 80),
              makeBook(302, "Decision Two", "rejected", 79),
            ],
            shortlist: [] as ReturnType<typeof makeBook>[],
          };

          const initialDiscoverSlice = serverPool.recommended.slice(0, 9).map((b) => ({ ...b }));
          const initialDecisionSlice = serverPool.decisions.slice(0, 1).map((b) => ({ ...b }));

          const props = $state({
            data: {
              user: {
                id: 1,
                username: "reader",
                display_name: "Reader",
                role: "admin",
                profile_id: "profile-refill",
                must_change_password: false,
                auth_methods: ["password"],
              },
              restoreFenced: false,
              restoreFenceDetail: "",
              recommendation_run_id: "run-refill-1001",
              books: initialDiscoverSlice,
              recommendations_has_more: true,
              recommendation_genres: ["Science Fiction", "Climate"],
              decisions: initialDecisionSlice,
              decisions_has_more: true,
              decision_genres: ["Science Fiction"],
              history: [],
              readCount: 5,
              shortlistCount: 0,
              candidateCount: 25,
              acceptedCandidateCount: 25,
              priorDecisionCount: 2,
              preparation: { active: false, scanning: false, scoring: false },
              hydrated: {
                discover: true,
                saved: true,
                decisions: true,
                history: true,
              },
              backupStatus: null,
              catalogQuality: null,
              digestReview: { requested: false, ids: [], books: [] },
              sources: [],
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
                  smtp_security: "starttls",
                  smtp_username_set: false,
                  smtp_password_set: false,
                  last_period: "",
                  last_delivery: null,
                },
                llm_rerank: {
                  enabled: false,
                  provider: "",
                  api_url: "",
                  model: "",
                  api_key_set: false,
                },
                api_tokens: [],
              },
              initialSourcesView: null,
              initialSettingsView: null,
            },
            form: null as Record<string, unknown> | null,
          });

          const pagedFetchLog: string[] = [];
          let holdNextRecommendations = false;
          let releaseRecommendations: (() => void) | null = null;
          let failNextRecommendationsError = "";
          let holdNextDecide = false;
          let releaseDecide: (() => void) | null = null;
          let allowSentinelIntersect = false;
          const NativeIntersectionObserver = window.IntersectionObserver;
          window.IntersectionObserver = class extends NativeIntersectionObserver {
            constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
              super((entries, observer) => {
                if (!allowSentinelIntersect) return;
                callback(entries, observer);
              }, options);
            }
          };

          window.__mockGoto = async (url: string | URL, opts: Record<string, unknown> = {}) => {
            const parsed = new URL(String(url), "http://bookward.test");
            if (opts.shallow) {
              page.shallow = { url: parsed };
            } else {
              page.url = parsed;
              page.shallow = null;
            }
          };

          window.fetch = (input: RequestInfo | URL) => {
            const rawUrl = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, "http://bookward.test");
            if (parsed.pathname === "/api/recommendations") {
              pagedFetchLog.push(parsed.pathname + parsed.search);
              const status = parsed.searchParams.get("status") ?? "recommended";
              const limit = Number(parsed.searchParams.get("limit") ?? 8);
              const offset = Number(parsed.searchParams.get("offset") ?? 0);
              const search = (parsed.searchParams.get("search") ?? "").trim().toLowerCase();
              const genre = (parsed.searchParams.get("genre") ?? "").trim().toLowerCase();

              const respond = () => {
                if (failNextRecommendationsError) {
                  const msg = failNextRecommendationsError;
                  failNextRecommendationsError = "";
                  return new Response(JSON.stringify({ message: msg }), {
                    status: 503,
                    headers: { "content-type": "application/json" },
                  });
                }
                const source =
                  status === "recommended"
                    ? serverPool.recommended.filter((b) => b.status === "recommended")
                    : serverPool.decisions.filter((b) =>
                        status === "decisions"
                          ? b.status === "rejected" || b.status === "maybe_later"
                          : b.status === status,
                      );
                const matched = source.filter(
                  (b) =>
                    (!search || b.title.toLowerCase().includes(search)) &&
                    (!genre || b.genres.some((g) => g.toLowerCase() === genre)),
                );
                const slice = matched.slice(offset, offset + limit).map((b) => ({ ...b }));
                const hasMore = offset + limit < matched.length;
                return new Response(JSON.stringify({ items: slice, has_more: hasMore }), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              };

              if (holdNextRecommendations) {
                holdNextRecommendations = false;
                return new Promise<Response>((resolve) => {
                  releaseRecommendations = () => resolve(respond());
                });
              }
              return Promise.resolve(respond());
            }
            return Promise.resolve(
              new Response(JSON.stringify({ ok: true }), {
                status: 200,
                headers: { "content-type": "application/json" },
              }),
            );
          };

          window.__mockFormAction = async ({ action, formData }: { action: URL; formData: FormData }) => {
            const actionName = action.search.replace(/^\\?\\//, "");
            if (actionName === "decide") {
              if (holdNextDecide) {
                holdNextDecide = false;
                await new Promise<void>((resolve) => {
                  releaseDecide = resolve;
                });
              }
              const id = Number(formData.get("id"));
              const nextStatus = String(formData.get("status") || "rejected");
              const all = [...serverPool.recommended, ...serverPool.decisions, ...serverPool.shortlist];
              const target = all.find((b) => b.id === id);
              if (target) {
                serverPool.recommended = serverPool.recommended.filter((b) => b.id !== id);
                serverPool.decisions = serverPool.decisions.filter((b) => b.id !== id);
                serverPool.shortlist = serverPool.shortlist.filter((b) => b.id !== id);
                const updated = { ...target, status: nextStatus };
                if (nextStatus === "recommended") serverPool.recommended.unshift(updated);
                else if (nextStatus === "saved") serverPool.shortlist.unshift(updated);
                else serverPool.decisions.unshift(updated);
              }
              const decisionId = 7000 + id;
              return {
                result: {
                  type: "success",
                  status: 200,
                  data: {
                    message: "Decision recorded.",
                    id,
                    undo_id: decisionId,
                    undo_decisions: [{ id, decision_id: decisionId }],
                    undo_label: nextStatus,
                    delta: { books: [{ id, status: nextStatus }] },
                  },
                },
                apply: async () => {
                  props.form = {
                    message: "Decision recorded.",
                    id,
                    undo_id: decisionId,
                    undo_decisions: [{ id, decision_id: decisionId }],
                    undo_label: nextStatus,
                  };
                },
              };
            }
            return { result: { type: "success", status: 200, data: {} } };
          };

          mount(ReaderPage, {
            target: document.getElementById("app")!,
            props,
          });

          (window as unknown as Record<string, unknown>).__refillHarness = {
            flush: flushSync,
            pagedFetchLog,
            setHoldDecide: (hold: boolean) => {
              holdNextDecide = hold;
            },
            releaseDecide: () => {
              const fn = releaseDecide;
              releaseDecide = null;
              fn?.();
            },
            setHoldRecommendations: (hold: boolean) => {
              holdNextRecommendations = hold;
            },
            releaseRecommendations: () => {
              const fn = releaseRecommendations;
              releaseRecommendations = null;
              fn?.();
            },
            setFailNextRecommendations: (msg: string) => {
              failNextRecommendationsError = msg;
            },
            setAllowSentinelIntersect: (allow: boolean) => {
              allowSentinelIntersect = allow;
            },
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

  it("refills drained Discover and History slices only after actions commit, clamps discoverVisibleCount, renders a single retry alert on failure, and restores focus", async () => {
    const result = await session.evaluate<{
      visibleAfterLocalReveal: number;
      fetchesWhileLastDiscoverOptimistic: number;
      emptyDuringOptimisticHasCaughtUp: boolean;
      loadingDuringRefillText: string;
      refillFetchUrl: string;
      visibleAfterDrainedRefill: number;
      focusAfterDiscoverRefill: string;
      filteredErrorAlertCount: number;
      filteredErrorTryAgainCount: number;
      filteredErrorHasNoBooksMatch: boolean;
      filteredFocusOnFailure: string;
      filteredFetchedCountAfterFailure: number;
      filteredCardsAfterRetry: number;
      historyRefillLoadingText: string;
      historyRefillFetchUrl: string;
      historyFocusAfterRefill: string;
      historyFinalEmptyText: string;
    }>(`
      (async () => {
        const h = window.__refillHarness;
        const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
        const waitFor = async (pred, label) => {
          const deadline = Date.now() + 2000;
          while (Date.now() < deadline) {
            if (pred()) return;
            await wait(10);
          }
          throw new Error("Timed out waiting for " + label);
        };
        const describeFocus = () => {
          const el = document.activeElement;
          if (!el || el === document.body) return "BODY";
          if (el.hasAttribute("data-view-heading")) return "heading:" + (el.textContent ?? "").trim();
          const card = el.closest("[data-book-card]");
          if (card && el.hasAttribute("data-card-action")) {
            return "card:" + card.getAttribute("data-book-card") + ":" + el.getAttribute("data-card-action");
          }
          return el.tagName + ":" + (el.textContent ?? "").trim();
        };

        await wait(25);
        // Initial slice had 9 books; visibleCount starts at 8. Click Load more once to reveal all 9 locally (visibleCount -> 9).
        const loadMoreBtn = Array.from(document.querySelectorAll("main button")).find(
          (b) => (b.textContent ?? "").trim() === "Load more",
        );
        if (loadMoreBtn && document.querySelectorAll("[data-book-card]").length === 8) {
          loadMoreBtn.click();
          h.flush();
        }
        const visibleAfterLocalReveal = document.querySelectorAll("[data-book-card]").length;
        h.pagedFetchLog.length = 0;

        // Pass the first 8 visible cards sequentially so 1 card (109) remains with discoverVisibleCount still > 8.
        for (const id of [101, 102, 103, 104, 105, 106, 107, 108]) {
          const btn = document.querySelector('[data-book-card="' + id + '"] [data-card-action="pass"]');
          if (btn) {
            btn.click();
            await waitFor(() => !document.querySelector('[data-book-card="' + id + '"]'), "card " + id + " removed");
          }
        }
        await wait(25);
        h.pagedFetchLog.length = 0;

        // Enable real IntersectionObserver before draining the 9th card (109), and hold both decide + recommendations.
        h.setAllowSentinelIntersect(true);
        h.setHoldDecide(true);
        h.setHoldRecommendations(true);
        const pass109 = document.querySelector('[data-book-card="109"] [data-card-action="pass"]');
        pass109.focus();
        pass109.click();
        await wait(30);
        h.flush();

        // While ?/decide is still uncommitted: zero /api/recommendations calls, and no false "You are all caught up" heading!
        const fetchesWhileLastDiscoverOptimistic = h.pagedFetchLog.length;
        const mainDuringOptimistic = document.querySelector("main")?.textContent ?? "";
        const emptyDuringOptimisticHasCaughtUp = mainDuringOptimistic.includes("You are all caught up");

        // Commit ?/decide -> triggers automatic refill at offset=0 and displays loading card
        h.setAllowSentinelIntersect(false);
        h.releaseDecide();
        await waitFor(() => h.pagedFetchLog.length === 1, "automatic Discover refill request");
        h.flush();
        const refillFetchUrl = h.pagedFetchLog[0] ?? "";
        const loadingDuringRefillText = document.querySelector("main")?.textContent ?? "";

        // Release /api/recommendations (10 remaining books exist on server, limit=8 -> 8 returned, clamped to DISCOVER_PAGE_SIZE=8!)
        h.releaseRecommendations();
        await waitFor(() => document.querySelectorAll("[data-book-card]").length === 8, "Discover refilled 8 cards");
        await wait(25);
        const visibleAfterDrainedRefill = document.querySelectorAll("[data-book-card]").length;
        const focusAfterDiscoverRefill = describeFocus();

        // Test filtered Discover pagination error: search "1" where >8 match (110..119 = 10 books -> page 1 has 8, has_more=true)
        const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
        searchInput.value = "1";
        searchInput.dispatchEvent(new Event("input", { bubbles: true }));
        await waitFor(
          () => h.pagedFetchLog.some((u) => u.includes("search=1&") || u.endsWith("search=1")),
          "initial filtered search=1",
        );
        await waitFor(() => document.querySelectorAll("[data-book-card]").length === 8, "filtered 8 cards");

        // Drain all 8 filtered cards while arming a pagination failure on the automatic refill!
        const filteredIds = Array.from(document.querySelectorAll("[data-book-card]")).map((el) =>
          Number(el.getAttribute("data-book-card")),
        );
        h.pagedFetchLog.length = 0;
        for (let i = 0; i < filteredIds.length; i++) {
          const id = filteredIds[i];
          if (i === filteredIds.length - 1) {
            h.setAllowSentinelIntersect(true);
            h.setFailNextRecommendations("Engine temporarily unavailable.");
          }
          const btn = document.querySelector('[data-book-card="' + id + '"] [data-card-action="pass"]');
          btn.focus();
          btn.click();
          await waitFor(() => !document.querySelector('[data-book-card="' + id + '"]'), "filtered card " + id + " removed");
        }
        await waitFor(
          () => document.querySelectorAll('main [role="alert"]').length > 0,
          "filtered refill error alert",
        );
        await wait(40);
        h.flush();

        // Exactly ONE alert, ONE Try again button, NO false "No books match these filters", automatic refills stopped (exactly 1 fetch), and focus is not BODY!
        const filteredErrorAlertCount = document.querySelectorAll('main [role="alert"]').length;
        const filteredErrorTryAgainCount = Array.from(document.querySelectorAll("main button")).filter(
          (b) => (b.textContent ?? "").trim() === "Try again",
        ).length;
        const filteredErrorHasNoBooksMatch = (document.querySelector("main")?.textContent ?? "").includes(
          "No books match these filters",
        );
        const filteredFocusOnFailure = describeFocus();
        const filteredFetchedCountAfterFailure = h.pagedFetchLog.length;

        // Click Try again in the footer -> recovers and loads the remaining 2 matching books!
        const tryAgainBtn = Array.from(document.querySelectorAll("main button")).find(
          (b) => (b.textContent ?? "").trim() === "Try again",
        );
        tryAgainBtn.focus();
        tryAgainBtn.click();
        await waitFor(() => document.querySelectorAll("[data-book-card]").length === 2, "filtered retry recovered 2 cards");
        const filteredCardsAfterRetry = document.querySelectorAll("[data-book-card]").length;

        // Navigate to History (?view=decisions) and restore all visible History cards while holding /api/recommendations!
        const historyNav = Array.from(document.querySelectorAll("header nav button")).find((b) =>
          (b.textContent ?? "").includes("History"),
        );
        historyNav.click();
        await wait(25);
        h.flush();

        const historyIds = Array.from(document.querySelectorAll("[data-book-card]")).map((el) =>
          Number(el.getAttribute("data-book-card")),
        );
        h.pagedFetchLog.length = 0;
        for (let i = 0; i < historyIds.length; i++) {
          const id = historyIds[i];
          if (i === historyIds.length - 1) {
            h.setHoldRecommendations(true);
          }
          const restoreBtn = document.querySelector(
            '[data-book-card="' + id + '"] [data-card-action="restore"]',
          );
          restoreBtn.focus();
          restoreBtn.click();
          await waitFor(() => !document.querySelector('[data-book-card="' + id + '"]'), "history card " + id + " removed");
        }
        await waitFor(() => h.pagedFetchLog.length === 1, "automatic History refill request");
        h.flush();
        const historyRefillFetchUrl = h.pagedFetchLog[0] ?? "";
        const historyRefillLoadingText = document.querySelector("main")?.textContent ?? "";

        // Release History refill -> returns remaining server decision (302) with has_more=false and hands focus to card 302!
        h.releaseRecommendations();
        await waitFor(() => Boolean(document.querySelector('[data-book-card="302"]')), "History refilled card 302");
        await wait(25);
        const historyFocusAfterRefill = describeFocus();

        // Drain final History card (302) when has_more is now false -> shows true empty state "No past decisions"
        const restore302 = document.querySelector('[data-book-card="302"] [data-card-action="restore"]');
        restore302.click();
        await waitFor(
          () => (document.querySelector("main")?.textContent ?? "").includes("No past decisions"),
          "final History empty state",
        );
        const historyFinalEmptyText = document.querySelector("main")?.textContent ?? "";

        return {
          visibleAfterLocalReveal,
          fetchesWhileLastDiscoverOptimistic,
          emptyDuringOptimisticHasCaughtUp,
          loadingDuringRefillText,
          refillFetchUrl,
          visibleAfterDrainedRefill,
          focusAfterDiscoverRefill,
          filteredErrorAlertCount,
          filteredErrorTryAgainCount,
          filteredErrorHasNoBooksMatch,
          filteredFocusOnFailure,
          filteredFetchedCountAfterFailure,
          filteredCardsAfterRetry,
          historyRefillLoadingText,
          historyRefillFetchUrl,
          historyFocusAfterRefill,
          historyFinalEmptyText,
        };
      })()
    `);

    expect(result.visibleAfterLocalReveal).toBe(9);
    expect(result.fetchesWhileLastDiscoverOptimistic).toBe(0);
    expect(result.emptyDuringOptimisticHasCaughtUp).toBe(false);
    expect(result.loadingDuringRefillText).toContain("Loading recommendations…");
    expect(result.loadingDuringRefillText).not.toContain("You are all caught up");
    expect(result.refillFetchUrl).toBe("/api/recommendations?status=recommended&limit=8&offset=0");
    expect(result.visibleAfterDrainedRefill).toBe(8);
    expect(result.focusAfterDiscoverRefill).toBe("card:110:pass");
    expect(result.filteredErrorAlertCount).toBe(1);
    expect(result.filteredErrorTryAgainCount).toBe(1);
    expect(result.filteredErrorHasNoBooksMatch).toBe(false);
    expect(result.filteredFocusOnFailure).toBe("heading:Find your next favorite.");
    expect(result.filteredFetchedCountAfterFailure).toBe(1);
    expect(result.filteredCardsAfterRetry).toBe(2);
    expect(result.historyRefillLoadingText).toContain("Loading past decisions…");
    expect(result.historyRefillLoadingText).not.toContain("No past decisions");
    expect(result.historyRefillFetchUrl).toBe("/api/recommendations?status=decisions&limit=24&offset=0");
    expect(result.historyFocusAfterRefill).toBe("card:302:restore");
    expect(result.historyFinalEmptyText).toContain("No past decisions");
  });
});
