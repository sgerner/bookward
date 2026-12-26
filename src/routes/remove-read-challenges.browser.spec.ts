import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Remove Read reloads reading challenges and preserves hydrated challenge state across workspace refresh", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_remove_read_challenges_entry.svelte.ts",
      files: {
        "src/routes/__virtual_remove_read_challenges_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { goto } from "$app/navigation";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          window.history.replaceState({}, "", "http://bookward.test/?view=decisions");
          page.url = new URL("http://bookward.test/?view=decisions");
          page.shallow = null;

          let readRemoved = false;
          let failNextDeleteWith409 = true;
          let challengesFetchCount = 0;

          const makeChallengesPayload = () =>
            readRemoved
              ? {
                  challenges: [
                    {
                      id: 10,
                      title: "2026 Classics",
                      year: "2026",
                      description: "",
                      archived: false,
                      total_prompts: 1,
                      completed_prompts: 0,
                      planned_prompts: 1,
                      prompts: [
                        {
                          id: 100,
                          challenge_id: 10,
                          title: "Utopian sci-fi",
                          position: 0,
                          candidate_id: 201,
                          read_id: null,
                          status: "planned",
                          completed: false,
                          planned_book: {
                            id: 201,
                            title: "The Dispossessed",
                            author: "Ursula K. Le Guin",
                            status: "saved",
                          },
                          completed_book: null,
                        },
                      ],
                    },
                  ],
                  shortlist_books: [
                    {
                      id: 201,
                      title: "The Dispossessed",
                      author: "Ursula K. Le Guin",
                      status: "saved",
                    },
                  ],
                }
              : {
                  challenges: [
                    {
                      id: 10,
                      title: "2026 Classics",
                      year: "2026",
                      description: "",
                      archived: false,
                      total_prompts: 1,
                      completed_prompts: 1,
                      planned_prompts: 0,
                      prompts: [
                        {
                          id: 100,
                          challenge_id: 10,
                          title: "Utopian sci-fi",
                          position: 0,
                          candidate_id: null,
                          read_id: 501,
                          status: "completed",
                          completed: true,
                          planned_book: null,
                          completed_book: {
                            id: 501,
                            title: "The Dispossessed",
                            author: "Ursula K. Le Guin",
                            rating: 5,
                            read_at: "2026-03-01",
                          },
                        },
                      ],
                    },
                  ],
                  shortlist_books: [],
                };

          const buildData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-ch-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: readRemoved
              ? [
                  {
                    id: 201,
                    title: "The Dispossessed",
                    author: "Ursula K. Le Guin",
                    synopsis: "Two twin worlds.",
                    cover_url: "",
                    source_url: "",
                    published_on: "1974-05-01",
                    published_kind: "published",
                    genres: ["Science Fiction"],
                    score: 94,
                    metadata_confidence: 0.95,
                    reason: "Matches speculative classics.",
                    status: "saved",
                    source: "Bookward Curated",
                    recommendation_run_id: "",
                  },
                ]
              : [],
            recommendations_has_more: false,
            recommendation_genres: ["Science Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: readRemoved
              ? [
                  {
                    id: 502,
                    title: "Exhalation",
                    author: "Ted Chiang",
                    rating: 5,
                    read_at: "2026-02-01",
                    source: "manual",
                  },
                ]
              : [
                  {
                    id: 501,
                    title: "The Dispossessed",
                    author: "Ursula K. Le Guin",
                    rating: 5,
                    read_at: "2026-03-01",
                    source: "manual",
                  },
                  {
                    id: 502,
                    title: "Exhalation",
                    author: "Ted Chiang",
                    rating: 5,
                    read_at: "2026-02-01",
                    source: "manual",
                  },
                ],
            readCount: readRemoved ? 1 : 2,
            shortlistCount: readRemoved ? 1 : 0,
            candidateCount: 1,
            acceptedCandidateCount: 1,
            priorDecisionCount: readRemoved ? 1 : 0,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: true,
              decisions: true,
              history: true,
              settings: true,
            },
            backupStatus: null,
            catalogQuality: null,
            digestDeliveries: [],
            digestReview: { requested: false, ids: [], books: [] },
            digestPreview: { requested: false, ids: [], books: [] },
            sources: [],
            readingChallenges: [],
            challengeShortlistBooks: [],
            readingChallengesLoaded: false,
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
          });

          const props = $state({
            data: buildData(),
            form: null as Record<string, unknown> | null,
          });

          window.__mockRefreshAll = async () => {
            // Simulate +page.server.ts returning readingChallengesLoaded: false with empty arrays
            props.data = buildData();
            flushSync();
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

          const fetchedUrls: string[] = [];
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const rawUrl = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, "http://bookward.test");
            const method = (init?.method ?? "GET").toUpperCase();
            fetchedUrls.push(method + " " + parsed.pathname);

            if (parsed.pathname === "/api/challenges" && method === "GET") {
              challengesFetchCount += 1;
              return new Response(JSON.stringify(makeChallengesPayload()), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (parsed.pathname === "/api/reading-history/scores" && method === "GET") {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (parsed.pathname === "/api/reading-history" && method === "GET") {
              const exhalation = {
                id: 502,
                title: "Exhalation",
                author: "Ted Chiang",
                rating: 5,
                read_at: "2026-02-01",
                source: "manual",
                created_at: "2026-02-01T00:00:00Z",
                rank_score: 92,
                algorithm_score: 92,
                algorithm_explanation: ["Short stories"],
                metadata_confidence: 0.95,
              };
              return new Response(
                JSON.stringify({
                  items: readRemoved
                    ? [exhalation]
                    : [
                        {
                          id: 501,
                          title: "The Dispossessed",
                          author: "Ursula K. Le Guin",
                          rating: 5,
                          read_at: "2026-03-01",
                          source: "manual",
                          created_at: "2026-03-01T00:00:00Z",
                          rank_score: 90,
                          algorithm_score: 90,
                          algorithm_explanation: ["Classic sci-fi"],
                          metadata_confidence: 0.95,
                        },
                        exhalation,
                      ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (parsed.pathname === "/api/reading-history/501" && method === "DELETE") {
              if (failNextDeleteWith409) {
                failNextDeleteWith409 = false;
                return new Response(
                  JSON.stringify({
                    detail:
                      "Cannot return to shortlist: both the reading history entry and the matching shortlisted book have different active loans or holds (Sam and City Library). Return the loan or cancel the hold on one of them and try again.",
                  }),
                  { status: 409, headers: { "content-type": "application/json" } },
                );
              }
              readRemoved = true;
              return new Response(
                JSON.stringify({
                  deleted_id: 501,
                  id: 501,
                  target_status: "shortlist",
                  updated_candidate_ids: [201],
                  restored_candidates: [{ id: 201, status: "saved" }],
                  still_suppressed_by_other_read: false,
                  job_id: null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (parsed.pathname === "/api/lists" && method === "GET") {
              return new Response(JSON.stringify({ lists: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            return new Response(JSON.stringify({}), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          window.__triggerServerRefresh = () => {
            props.data = buildData();
            flushSync();
          };
          window.__getChallengesFetchCount = () => challengesFetchCount;
          window.__getFetchedUrls = () => fetchedUrls;
          window.__flush = () => flushSync();

          const target = document.createElement("div");
          document.body.appendChild(target);
          mount(ReaderPage, { target, props });
          flushSync();
          void goto("/?view=decisions");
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

  it("preserves hydrated challenges on empty server refresh, shows 409 conflict banner, and force-reloads challenges after Remove Read", async () => {
    const result = await session.evaluate<{
      initialFetchCount: number;
      initialChallengeText: string;
      preservedChallengeTextAfterEmptyRefresh: string;
      conflictAlertText: string | null;
      dialogOpenOn409: boolean;
      fetchesAfterRemoveRead: number;
      dialogClosedAfterSuccess: boolean;
      updatedChallengeText: string;
    }>(`(async () => {
      // Wait for initial /api/challenges hydration and open History -> Read tab
      for (let i = 0; i < 40 && window.__getChallengesFetchCount() < 1; i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      for (let i = 0; i < 40 && !document.querySelector('[data-remove-read-trigger="history-501"]'); i++) {
        const readChip = Array.from(
          document.querySelectorAll('section[aria-label="History filters"] button'),
        ).find((b) => b.textContent?.includes("Read"));
        if (readChip && readChip.getAttribute("aria-pressed") !== "true") {
          readChip.click();
          window.__flush();
        }
        await new Promise((r) => setTimeout(r, 20));
      }
      await new Promise((r) => setTimeout(r, 30));

      const readChallengeText = () => {
        const section = Array.from(document.querySelectorAll("section")).find((s) =>
          s.textContent?.includes("2026 Classics"),
        );
        return (section?.textContent ?? "").replace(/\\s+/g, " ").trim();
      };

      const challengesToggle = document.querySelector("[data-reading-challenges-toggle]");
      if (challengesToggle?.getAttribute("aria-expanded") === "false") challengesToggle.click();
      window.__flush();

      const initialFetchCount = window.__getChallengesFetchCount();
      const initialChallengeText = readChallengeText();

      // Simulate server refresh returning readingChallengesLoaded: false with empty arrays
      window.__triggerServerRefresh();
      await new Promise((r) => setTimeout(r, 20));
      const preservedChallengeTextAfterEmptyRefresh = readChallengeText();

      // Open RemoveReadModal for read #501
      document.querySelector('[data-remove-read-trigger="history-501"]').click();
      window.__flush();
      for (let i = 0; i < 40 && !document.querySelector("dialog#remove-read-dialog[open]"); i++) {
        await new Promise((r) => setTimeout(r, 20));
      }

      const dialog = document.querySelector("dialog#remove-read-dialog[open]");
      dialog.querySelector('[data-remove-read-option="shortlist"]').click();
      window.__flush();
      dialog.querySelector("[data-remove-read-submit]").click();

      // First attempt returns HTTP 409 conflict
      for (let i = 0; i < 40 && !dialog.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      const conflictAlertText = dialog.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const dialogOpenOn409 = Boolean(document.querySelector("dialog#remove-read-dialog[open]"));

      // Second attempt succeeds -> triggers refreshAfterRemoveRead -> force-reloads /api/challenges
      const countBeforeSuccess = window.__getChallengesFetchCount();
      dialog.querySelector("[data-remove-read-submit]").click();
      for (
        let i = 0;
        i < 50 &&
        (document.querySelector("dialog#remove-read-dialog[open]") ||
          window.__getChallengesFetchCount() <= countBeforeSuccess);
        i++
      ) {
        await new Promise((r) => setTimeout(r, 20));
      }
      await new Promise((r) => setTimeout(r, 40));

      const fetchesAfterRemoveRead = window.__getChallengesFetchCount();
      const dialogClosedAfterSuccess = !document.querySelector("dialog#remove-read-dialog[open]");
      const updatedChallengeText = readChallengeText();

      return {
        initialFetchCount,
        initialChallengeText,
        preservedChallengeTextAfterEmptyRefresh,
        conflictAlertText,
        dialogOpenOn409,
        fetchesAfterRemoveRead,
        dialogClosedAfterSuccess,
        updatedChallengeText,
      };
    })()`);

    expect(result.initialFetchCount).toBe(1);
    expect(result.initialChallengeText).toContain("2026 Classics");
    expect(result.initialChallengeText).toContain("1 / 1");
    expect(result.preservedChallengeTextAfterEmptyRefresh).toContain("2026 Classics");
    expect(result.preservedChallengeTextAfterEmptyRefresh).toContain("1 / 1");
    expect(result.dialogOpenOn409).toBe(true);
    expect(result.conflictAlertText).toContain("different active loans");
    expect(result.conflictAlertText).toContain("Sam");
    expect(result.dialogClosedAfterSuccess).toBe(true);
    expect(result.fetchesAfterRemoveRead).toBe(2);
    expect(result.updatedChallengeText).toContain("2026 Classics");
    expect(result.updatedChallengeText).toContain("0 / 1");
  }, 30_000);
});
