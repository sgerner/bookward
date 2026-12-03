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
            if (parsed.pathname === "/api/reading-history") {
              return Promise.resolve(
                new Response(
                  JSON.stringify({ items: serverState.historyRows }),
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
