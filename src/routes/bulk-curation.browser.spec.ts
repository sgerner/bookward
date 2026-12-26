import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  OPEN_BOOK_DETAILS,
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("bulk curation multi-select in Shortlist and Reading History (Chromium)", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_bulk_curation_entry.svelte.ts",
      files: {
        "src/routes/__virtual_ReadingHistoryBulkHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "../lib/components/reader/ReadingHistoryPanel.svelte";
            import {
              getSharedRatingSession,
              removeCachedReadingHistoryItem,
              subscribeCachedReadingHistoryItems,
            } from "../lib/components/reader/shared-rating-session.js";

            const cacheKey = {};
            const sessionKey = {};
            let cacheNotifyCount = 0;
            subscribeCachedReadingHistoryItems(cacheKey, () => {
              cacheNotifyCount += 1;
            });
            (window as unknown as Record<string, unknown>).__getHistoryCacheNotifyCount = () => cacheNotifyCount;
            (window as unknown as Record<string, unknown>).__resetHistoryCacheNotifyCount = () => {
              cacheNotifyCount = 0;
            };
            function handleRequestRemoveRead(request: { item: { id: number } }) {
              const id = request.item.id;
              removeCachedReadingHistoryItem(cacheKey, id);
              getSharedRatingSession(sessionKey).notifyItemRemoved(id);
            }
          </script>

          <main>
            <h1 data-view-heading tabindex="-1">Reading History</h1>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              decisionsSearch=""
              browserTimeZone="UTC"
              profileHeaders={{}}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
              onRequestRemoveRead={handleRequestRemoveRead}
            />
          </main>
        `,
        "src/routes/__virtual_ShortlistHost.svelte": `
          <script lang="ts">
            import ReaderPage from "./+page.svelte";

            let {
              initialData,
            }: {
              initialData: Record<string, unknown>;
            } = $props();

            let pageData = $state<Record<string, unknown>>(initialData);

            export function simulateUnloadedChallengesRefresh() {
              pageData = {
                ...pageData,
                readingChallenges: [],
                challengeShortlistBooks: [],
                readingChallengesLoaded: false,
              };
            }
          </script>

          <ReaderPage data={pageData as never} form={null} />
        `,
        "src/routes/__virtual_bulk_curation_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import ShortlistHost from "./__virtual_ShortlistHost.svelte";
          import ReadingHistoryBulkHost from "./__virtual_ReadingHistoryBulkHost.svelte";
          import SettingsView from "../lib/components/reader/SettingsView.svelte";

          const makeBook = (
            id: number,
            title: string,
            author: string,
            status: string,
            score: number,
            tags: string[] = [],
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
            note: "",
            tags,
            recommendation_run_id: status === "recommended" ? "run-bulk-1001" : "",
          });

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-bulk-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-bulk-1001",
            books: [
              makeBook(301, "Piranesi", "Susanna Clarke", "saved", 95, ["owned"]),
              makeBook(302, "Solaris", "Stanislaw Lem", "saved", 91, ["sci-fi"]),
              makeBook(303, "Left Hand of Darkness", "Ursula K. Le Guin", "saved", 89, []),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 2,
            shortlistCount: 3,
            candidateCount: 3,
            acceptedCandidateCount: 3,
            priorDecisionCount: 0,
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
              backups: [],
            },
            digestReview: { requested: false, ids: [], books: [] },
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
              total: 3,
              accepted: 3,
              pending: 0,
              rejected: 0,
              high_confidence: 3,
              low_confidence: 0,
            },
            muted_authors: [],
            api_tokens: [],
            initialView: "saved",
            activeView: "saved",
            initialSettingsView: SettingsView,
          };

          const createInitialShortlistState = () =>
            new Map<number, { tags: string[]; status: string }>([
              [301, { tags: ["owned"], status: "saved" }],
              [302, { tags: ["sci-fi"], status: "saved" }],
              [303, { tags: [], status: "saved" }],
            ]);

          let shortlistState = createInitialShortlistState();

          const createInitialChallengesState = () => [
            {
              id: 71,
              title: "2026 Reading Bingo",
              year: "2026",
              description: "Prompt list",
              archived: false,
              total_prompts: 2,
              completed_prompts: 0,
              planned_prompts: 2,
              prompts: [
                {
                  id: 701,
                  challenge_id: 71,
                  title: "Labyrinthine fantasy",
                  position: 0,
                  candidate_id: 301,
                  read_id: null,
                  status: "planned",
                  completed: false,
                  planned_book: { id: 301, title: "Piranesi", author: "Susanna Clarke", status: "saved" },
                  completed_book: null,
                },
                {
                  id: 702,
                  challenge_id: 71,
                  title: "Classic philosophical sci-fi",
                  position: 1,
                  candidate_id: 302,
                  read_id: null,
                  status: "planned",
                  completed: false,
                  planned_book: { id: 302, title: "Solaris", author: "Stanislaw Lem", status: "saved" },
                  completed_book: null,
                },
              ],
            },
          ];

          let challengesState = createInitialChallengesState();
          let challengeFetchCount = 0;

          const createInitialHistoryState = () => [
            {
              id: 501,
              title: "Designing Data-Intensive Applications",
              author: "Martin Kleppmann",
              additional_authors: "",
              rating: 5,
              read_at: "2026-01-15",
              source: "manual",
              created_at: "2026-01-15T12:00:00Z",
              review: "",
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 88.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
              tags: ["systems"],
            },
            {
              id: 502,
              title: "Operating Systems",
              author: "Remzi Arpaci-Dusseau",
              additional_authors: "",
              rating: 4,
              read_at: "2026-01-10",
              source: "manual",
              created_at: "2026-01-10T12:00:00Z",
              review: "",
              exclude_from_recommendations: false,
              rank_score: null,
              algorithm_score: 80.0,
              algorithm_explanation: [],
              metadata_confidence: 1,
              tags: ["systems", "os"],
            },
          ];

          let historyState = createInitialHistoryState();

          const requests: Array<{ url: string; body: unknown }> = [];

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/recommendations/bulk-edit")) {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as {
                ids?: number[];
                add_tags?: string[];
                remove_tags?: string[];
                remove_from_shortlist?: boolean;
                restore_items?: Array<{ id: number; tags: string[] }>;
              };
              requests.push({ url, body: parsed });
              if (parsed.restore_items) {
                const items = parsed.restore_items.map((entry) => {
                  const current = shortlistState.get(entry.id) ?? { tags: [], status: "saved" };
                  const previous_tags = [...current.tags];
                  current.tags = [...entry.tags];
                  shortlistState.set(entry.id, current);
                  return {
                    id: entry.id,
                    tags: [...current.tags],
                    previous_tags,
                    status: current.status,
                    previous_status: current.status,
                    decision_id: null,
                    changed: true,
                    capped_tags: [],
                  };
                });
                return new Response(
                  JSON.stringify({
                    updated: items.length,
                    skipped: 0,
                    capped_count: 0,
                    items,
                    decisions: [],
                    positions: [],
                    job_id: null,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              const items = (parsed.ids ?? []).map((id) => {
                const current = shortlistState.get(id) ?? { tags: [], status: "saved" };
                const previous_tags = [...current.tags];
                const previous_status = current.status;
                let nextTags = current.tags.filter(
                  (t) => !(parsed.remove_tags ?? []).some((r) => r.toLowerCase() === t.toLowerCase()),
                );
                for (const add of parsed.add_tags ?? []) {
                  if (!nextTags.some((t) => t.toLowerCase() === add.toLowerCase())) {
                    nextTags = [...nextTags, add];
                  }
                }
                current.tags = nextTags;
                let decision_id: number | null = null;
                if (parsed.remove_from_shortlist) {
                  current.status = "recommended";
                  decision_id = 9000 + id;
                  challengesState = challengesState.map((challenge) => {
                    const prompts = challenge.prompts.map((prompt) =>
                      prompt.candidate_id === id
                        ? {
                            ...prompt,
                            candidate_id: null,
                            status: "open",
                            planned_book: null,
                          }
                        : prompt,
                    );
                    return {
                      ...challenge,
                      planned_prompts: prompts.filter((p) => p.status === "planned").length,
                      prompts,
                    };
                  });
                }
                shortlistState.set(id, current);
                return {
                  id,
                  tags: [...current.tags],
                  previous_tags,
                  status: current.status,
                  previous_status,
                  decision_id,
                  changed: true,
                  capped_tags: [],
                };
              });
              const decisions = items
                .filter((item) => item.decision_id !== null)
                .map((item) => ({ id: item.id, decision_id: item.decision_id }));
              return new Response(
                JSON.stringify({
                  updated: items.length,
                  skipped: 0,
                  capped_count: 0,
                  items,
                  decisions,
                  positions: [],
                  job_id: null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.includes("/api/reading-history/bulk-edit")) {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as {
                ids?: number[];
                add_tags?: string[];
                remove_tags?: string[];
                exclude_from_recommendations?: boolean;
                restore_items?: Array<{ id: number; tags?: string[]; exclude_from_recommendations?: boolean }>;
              };
              requests.push({ url, body: parsed });
              if (parsed.restore_items) {
                let exclChanged = 0;
                const items = parsed.restore_items.map((entry) => {
                  const row = historyState.find((h) => h.id === entry.id)!;
                  const previous_tags = [...row.tags];
                  const previous_excluded = row.exclude_from_recommendations;
                  if (entry.tags !== undefined) row.tags = [...entry.tags];
                  if (entry.exclude_from_recommendations !== undefined) {
                    if (row.exclude_from_recommendations !== entry.exclude_from_recommendations) {
                      exclChanged += 1;
                    }
                    row.exclude_from_recommendations = entry.exclude_from_recommendations;
                  }
                  return {
                    id: row.id,
                    tags: [...row.tags],
                    previous_tags,
                    exclude_from_recommendations: row.exclude_from_recommendations,
                    previous_excluded,
                    source: row.source,
                    changed: true,
                    capped_tags: [],
                  };
                });
                return new Response(
                  JSON.stringify({
                    updated: items.length,
                    skipped: 0,
                    capped_count: 0,
                    exclusion_changed_count: exclChanged,
                    items,
                    job_id: exclChanged > 0 ? "score-undo-1" : null,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              let exclChanged = 0;
              const items = (parsed.ids ?? []).map((id) => {
                const row = historyState.find((h) => h.id === id)!;
                const previous_tags = [...row.tags];
                const previous_excluded = row.exclude_from_recommendations;
                let nextTags = row.tags.filter(
                  (t) => !(parsed.remove_tags ?? []).some((r) => r.toLowerCase() === t.toLowerCase()),
                );
                for (const add of parsed.add_tags ?? []) {
                  if (!nextTags.some((t) => t.toLowerCase() === add.toLowerCase())) {
                    nextTags = [...nextTags, add];
                  }
                }
                row.tags = nextTags;
                if (parsed.exclude_from_recommendations !== undefined) {
                  if (row.exclude_from_recommendations !== parsed.exclude_from_recommendations) {
                    exclChanged += 1;
                  }
                  row.exclude_from_recommendations = parsed.exclude_from_recommendations;
                }
                return {
                  id: row.id,
                  tags: [...row.tags],
                  previous_tags,
                  exclude_from_recommendations: row.exclude_from_recommendations,
                  previous_excluded,
                  source: row.source,
                  changed: true,
                  capped_tags: [],
                };
              });
              return new Response(
                JSON.stringify({
                  updated: items.length,
                  skipped: 0,
                  capped_count: 0,
                  exclusion_changed_count: exclChanged,
                  items,
                  job_id: exclChanged > 0 ? "score-bulk-1" : null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url.includes("?/decide")) {
              return new Response(
                JSON.stringify({ type: "success", status: 200 }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }
            if (url.includes("/api/challenges")) {
              challengeFetchCount += 1;
              const shortlist_books = Array.from(shortlistState.entries())
                .filter(([, entry]) => entry.status === "saved" || entry.status === "imported")
                .map(([id, entry]) => {
                  const book = initialData.books.find((b) => b.id === id);
                  return {
                    id,
                    title: book?.title ?? "",
                    author: book?.author ?? "",
                    status: entry.status,
                  };
                });
              return new Response(
                JSON.stringify({
                  challenges: challengesState,
                  shortlist_books,
                }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }
            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history")) {
              return new Response(JSON.stringify({ items: historyState }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            return new Response(JSON.stringify([]), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          const root = document.getElementById("app") ?? document.body;
          let activeApp: Record<string, unknown> | null = null;

          const mountShortlist = async () => {
            shortlistState = createInitialShortlistState();
            challengesState = createInitialChallengesState();
            challengeFetchCount = 0;
            if (activeApp) {
              unmount(activeApp);
              activeApp = null;
            }
            root.innerHTML = "";
            await goto("/?view=saved", { replaceState: true, shallow: true });
            activeApp = mount(ShortlistHost, {
              target: root,
              props: {
                initialData: {
                  ...initialData,
                  books: initialData.books.map((b) => ({ ...b, tags: [...b.tags] })),
                },
              },
            }) as Record<string, unknown>;
            flushSync();
          };

          const simulateUnloadedChallengesRefresh = () => {
            if (activeApp && typeof activeApp.simulateUnloadedChallengesRefresh === "function") {
              (activeApp.simulateUnloadedChallengesRefresh as () => void)();
              flushSync();
            }
          };

          const mountReadingHistory = () => {
            historyState = createInitialHistoryState();
            if (activeApp) {
              unmount(activeApp);
              activeApp = null;
            }
            root.innerHTML = "";
            activeApp = mount(ReadingHistoryBulkHost, {
              target: root,
            }) as Record<string, unknown>;
            flushSync();
          };

          (window as unknown as Record<string, unknown>).__bulkCurationHarness = {
            mountShortlist,
            mountReadingHistory,
            simulateUnloadedChallengesRefresh,
            getChallengeFetchCount: () => challengeFetchCount,
            getRequests: () => requests,
            clearRequests: () => {
              requests.length = 0;
            },
          };
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1024, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("toggles Shortlist Select mode, adds tags in one request, restores via Undo, and exits cleanly", async () => {
    const result = await session.evaluate<{
      checkboxesBefore: number;
      checkboxesAfterToggle: number;
      selectedCountText: string;
      requestCountAfterAdd: number;
      tagsAfterAdd: string[];
      undoBannerVisible: boolean;
      tagsAfterUndo: string[];
      checkboxesAfterDone: number;
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      await h.mountShortlist();
      await new Promise((r) => setTimeout(r, 40));

      const checkboxesBefore = document.querySelectorAll('[data-shortlist-select-checkbox]').length;
      document.querySelector('[data-shortlist-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));

      const checkboxesAfterToggle = document.querySelectorAll('[data-shortlist-select-checkbox]').length;
      document.querySelector('[data-shortlist-select-all]').click();
      await new Promise((r) => setTimeout(r, 40));
      const selectedCountText = document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() ?? '';

      const input = document.querySelector('[data-shortlist-bulk-add-input]');
      input.value = 'summer';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-shortlist-bulk-add-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const requestCountAfterAdd = h.getRequests().length;
      const tagsAfterAdd = Array.from(document.querySelectorAll('[data-book-card-tags] li')).map((el) => el.textContent?.trim() ?? '').filter((tag) => tag === 'summer');
      const undoBtn = document.querySelector('[data-shortlist-bulk-undo-btn]');
      const undoBannerVisible = Boolean(undoBtn);
      undoBtn?.click();
      await new Promise((r) => setTimeout(r, 80));

      const tagsAfterUndo = Array.from(document.querySelectorAll('[data-book-card-tags] li')).map((el) => el.textContent?.trim() ?? '').filter((tag) => tag === 'summer');

      document.querySelector('[data-shortlist-select-done]').click();
      await new Promise((r) => setTimeout(r, 40));
      const checkboxesAfterDone = document.querySelectorAll('[data-shortlist-select-checkbox]').length;

      return {
        checkboxesBefore,
        checkboxesAfterToggle,
        selectedCountText,
        requestCountAfterAdd,
        tagsAfterAdd,
        undoBannerVisible,
        tagsAfterUndo,
        checkboxesAfterDone,
      };
    })()`);

    expect(result.checkboxesBefore).toBe(0);
    expect(result.checkboxesAfterToggle).toBe(3);
    expect(result.selectedCountText).toBe("3 selected");
    expect(result.requestCountAfterAdd).toBe(1);
    expect(result.tagsAfterAdd).toHaveLength(3);
    expect(result.undoBannerVisible).toBe(true);
    expect(result.tagsAfterUndo).toHaveLength(0);
    expect(result.checkboxesAfterDone).toBe(0);
  });

  it("toggles Reading History Select mode, bulk-tags and excludes with single-pass cache notify, and restores via Undo", async () => {
    const result = await session.evaluate<{
      checkboxesBefore: number;
      checkboxesAfterToggle: number;
      notifyCountAfterBulkExclude: number;
      excludedBadgesAfterBulk: number;
      undoBannerVisible: boolean;
      excludedBadgesAfterUndo: number;
      notifyCountAfterUndo: number;
      checkboxesAfterDone: number;
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      const checkboxesBefore = document.querySelectorAll('[data-history-select-checkbox]').length;
      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));

      const checkboxesAfterToggle = document.querySelectorAll('[data-history-select-checkbox]').length;
      document.querySelector('[data-history-select-all]').click();
      await new Promise((r) => setTimeout(r, 40));

      window.__resetHistoryCacheNotifyCount();
      document.querySelector('[data-history-bulk-exclude-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const notifyCountAfterBulkExclude = window.__getHistoryCacheNotifyCount();
      const excludedBadgesAfterBulk = document.querySelectorAll('[data-excluded-recs-badge]').length;
      const undoBtn = document.querySelector('[data-history-bulk-undo-btn]');
      const undoBannerVisible = Boolean(undoBtn);

      window.__resetHistoryCacheNotifyCount();
      undoBtn?.click();
      await new Promise((r) => setTimeout(r, 80));

      const notifyCountAfterUndo = window.__getHistoryCacheNotifyCount();
      const excludedBadgesAfterUndo = document.querySelectorAll('[data-excluded-recs-badge]').length;

      document.querySelector('[data-history-select-done]').click();
      await new Promise((r) => setTimeout(r, 40));
      const checkboxesAfterDone = document.querySelectorAll('[data-history-select-checkbox]').length;

      return {
        checkboxesBefore,
        checkboxesAfterToggle,
        notifyCountAfterBulkExclude,
        excludedBadgesAfterBulk,
        undoBannerVisible,
        excludedBadgesAfterUndo,
        notifyCountAfterUndo,
        checkboxesAfterDone,
      };
    })()`);

    expect(result.checkboxesBefore).toBe(0);
    expect(result.checkboxesAfterToggle).toBe(2);
    expect(result.notifyCountAfterBulkExclude).toBe(1);
    expect(result.excludedBadgesAfterBulk).toBe(2);
    expect(result.undoBannerVisible).toBe(true);
    expect(result.excludedBadgesAfterUndo).toBe(0);
    expect(result.notifyCountAfterUndo).toBe(1);
    expect(result.checkboxesAfterDone).toBe(0);
  });

  it("prunes Shortlist selection when search filters hide selected books and aligns badge, tag menu, and payload", async () => {
    const result = await session.evaluate<{
      countBeforeFilter: string;
      tagsBeforeFilter: string[];
      countAfterFilter: string;
      tagsAfterFilter: string[];
      submittedIds: number[];
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      await h.mountShortlist();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-shortlist-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-shortlist-select-checkbox="301"]').click();
      document.querySelector('[data-shortlist-select-checkbox="302"]').click();
      await new Promise((r) => setTimeout(r, 40));

      const readRemoveTagOptions = () =>
        Array.from(
          document.querySelectorAll('[data-shortlist-bulk-remove-select] option'),
        )
          .map((opt) => opt.value)
          .filter(Boolean);

      const countBeforeFilter =
        document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() ?? '';
      const tagsBeforeFilter = readRemoveTagOptions();

      const searchInput = document.querySelector('input[aria-label="Search shortlist"]');
      searchInput.value = 'Piranesi';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));

      const countAfterFilter =
        document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() ?? '';
      const tagsAfterFilter = readRemoveTagOptions();

      document.querySelector('[data-shortlist-bulk-remove-books-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const bulkReq = h.getRequests().find((r) => r.url.includes('/api/recommendations/bulk-edit'));
      const submittedIds = bulkReq?.body?.ids ?? [];

      return {
        countBeforeFilter,
        tagsBeforeFilter,
        countAfterFilter,
        tagsAfterFilter,
        submittedIds,
      };
    })()`);

    expect(result.countBeforeFilter).toBe("2 selected");
    expect(result.tagsBeforeFilter).toEqual(["owned", "sci-fi"]);
    expect(result.countAfterFilter).toBe("1 selected");
    expect(result.tagsAfterFilter).toEqual(["owned"]);
    expect(result.submittedIds).toEqual([301]);
  });

  it("prunes Reading History selection when Rating filter hides selected reads and submits only visible IDs", async () => {
    const result = await session.evaluate<{
      countBeforeFilter: string;
      tagsBeforeFilter: string[];
      countAfterFilter: string;
      tagsAfterFilter: string[];
      submittedIds: number[];
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-history-select-checkbox="501"]').click();
      document.querySelector('[data-history-select-checkbox="502"]').click();
      await new Promise((r) => setTimeout(r, 40));

      const readRemoveTagOptions = () =>
        Array.from(
          document.querySelectorAll('[data-history-bulk-remove-select] option'),
        )
          .map((opt) => opt.value)
          .filter(Boolean);

      const countBeforeFilter =
        document.querySelector('[data-history-selected-count]')?.textContent?.trim() ?? '';
      const tagsBeforeFilter = readRemoveTagOptions();

      const ratingSelect = document.querySelector('#reading-history-rating-filter');
      ratingSelect.value = '5';
      ratingSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));

      const countAfterFilter =
        document.querySelector('[data-history-selected-count]')?.textContent?.trim() ?? '';
      const tagsAfterFilter = readRemoveTagOptions();

      document.querySelector('[data-history-bulk-exclude-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const bulkReq = h.getRequests().find((r) => r.url.includes('/api/reading-history/bulk-edit'));
      const submittedIds = bulkReq?.body?.ids ?? [];

      return {
        countBeforeFilter,
        tagsBeforeFilter,
        countAfterFilter,
        tagsAfterFilter,
        submittedIds,
      };
    })()`);

    expect(result.countBeforeFilter).toBe("2 selected");
    expect(result.tagsBeforeFilter).toEqual(["os", "systems"]);
    expect(result.countAfterFilter).toBe("1 selected");
    expect(result.tagsAfterFilter).toEqual(["systems"]);
    expect(result.submittedIds).toEqual([501]);
  });

  it("prunes Shortlist and Reading History selections when an individual card is removed during select mode", async () => {
    const result = await session.evaluate<{
      shortlistCountAfterRemove: string;
      shortlistSubmittedIds: number[];
      historyCountAfterDelete: string;
      historySubmittedIds: number[];
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      await h.mountShortlist();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-shortlist-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-shortlist-select-checkbox="301"]').click();
      document.querySelector('[data-shortlist-select-checkbox="302"]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('button[aria-label="Remove Solaris from your shortlist"]').click();
      await new Promise((r) => setTimeout(r, 80));

      const shortlistCountAfterRemove =
        document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() ?? '';
      const tagInput = document.querySelector('[data-shortlist-bulk-add-input]');
      tagInput.value = 'priority';
      tagInput.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-shortlist-bulk-add-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const shortlistBulkReq = h.getRequests().find((r) => r.url.includes('/api/recommendations/bulk-edit'));
      const shortlistSubmittedIds = shortlistBulkReq?.body?.ids ?? [];

      h.clearRequests();
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-history-select-checkbox="501"]').click();
      document.querySelector('[data-history-select-checkbox="502"]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-remove-read-trigger="history-502"]').click();
      await new Promise((r) => setTimeout(r, 60));

      const historyCountAfterDelete =
        document.querySelector('[data-history-selected-count]')?.textContent?.trim() ?? '';
      document.querySelector('[data-history-bulk-exclude-btn]').click();
      await new Promise((r) => setTimeout(r, 80));

      const historyBulkReq = h.getRequests().find((r) => r.url.includes('/api/reading-history/bulk-edit'));
      const historySubmittedIds = historyBulkReq?.body?.ids ?? [];

      return {
        shortlistCountAfterRemove,
        shortlistSubmittedIds,
        historyCountAfterDelete,
        historySubmittedIds,
      };
    })()`);

    expect(result.shortlistCountAfterRemove).toBe("1 selected");
    expect(result.shortlistSubmittedIds).toEqual([301]);
    expect(result.historyCountAfterDelete).toBe("1 selected");
    expect(result.historySubmittedIds).toEqual([501]);
  });

  it("moves focus to a visible toolbar control instead of document.body when pruning clears the last selected book while Clear selection is focused", async () => {
    const result = await session.evaluate<{
      shortlistFocusWithRemainingVisible: string | null;
      shortlistFocusWhenAllHidden: string | null;
      historyFocusWithRemainingVisible: string | null;
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      await h.mountShortlist();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-shortlist-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-shortlist-select-checkbox="302"]').click();
      await new Promise((r) => setTimeout(r, 40));

      const shortlistClear = document.querySelector('[data-shortlist-clear-selection]');
      shortlistClear.focus();
      const searchInput = document.querySelector('input[aria-label="Search shortlist"]');
      searchInput.value = 'Piranesi';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));

      const shortlistFocusWithRemainingVisible =
        document.activeElement?.hasAttribute('data-shortlist-select-all')
          ? 'select-all'
          : document.activeElement?.hasAttribute('data-shortlist-select-done')
            ? 'done'
            : document.activeElement?.tagName ?? null;

      // Also verify when filtering hides ALL visible books (so Select all visible is disabled)
      document.querySelector('[data-shortlist-select-checkbox="301"]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-shortlist-clear-selection]').focus();
      searchInput.value = 'NoBookMatchesThisQuery';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));

      const shortlistFocusWhenAllHidden =
        document.activeElement?.hasAttribute('data-shortlist-select-done')
          ? 'done'
          : document.activeElement?.tagName ?? null;

      // Reading History focus preservation when pruning clears selection
      h.mountReadingHistory();
      await new Promise((r) => setTimeout(r, 80));

      document.querySelector('[data-history-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-history-select-checkbox="502"]').click();
      await new Promise((r) => setTimeout(r, 40));

      document.querySelector('[data-history-clear-selection]').focus();
      const ratingSelect = document.querySelector('#reading-history-rating-filter');
      ratingSelect.value = '5';
      ratingSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));

      const historyFocusWithRemainingVisible =
        document.activeElement?.hasAttribute('data-history-select-all')
          ? 'select-all'
          : document.activeElement?.hasAttribute('data-history-select-done')
            ? 'done'
            : document.activeElement?.tagName ?? null;

      return {
        shortlistFocusWithRemainingVisible,
        shortlistFocusWhenAllHidden,
        historyFocusWithRemainingVisible,
      };
    })()`);

    expect(result.shortlistFocusWithRemainingVisible).toBe("select-all");
    expect(result.shortlistFocusWhenAllHidden).toBe("done");
    expect(result.historyFocusWithRemainingVisible).toBe("select-all");
  });

  it("refetches /api/challenges after bulk shortlist removal and preserves hydrated challenge state across unloaded refreshCurrentView data", async () => {
    const result = await session.evaluate<{
      fetchesBeforeRemove: number;
      assignButtonBeforeRemove: boolean;
      fetchesAfterRemove: number;
      assignButtonAfterUnloadedRefresh: boolean;
      promptTextAfterRefresh: string;
    }>(`(async () => {
      const h = window.__bulkCurationHarness;
      h.clearRequests();
      await h.mountShortlist();
      await new Promise((r) => setTimeout(r, 80));

      const fetchesBeforeRemove = h.getChallengeFetchCount();
      ${OPEN_BOOK_DETAILS}
      await openDetails(302);
      const assignButtonBeforeRemove = Boolean(
        document.querySelector('button[aria-label="Assign Solaris to a challenge prompt"]'),
      );

      document.querySelector('[data-book-details-close]').click();
      document.querySelector('[data-shortlist-select-toggle]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-shortlist-select-checkbox="301"]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-shortlist-bulk-remove-books-btn]').click();
      await new Promise((r) => setTimeout(r, 100));

      const fetchesAfterRemove = h.getChallengeFetchCount();

      // Simulate SvelteKit refreshCurrentView() returning unloaded readingChallenges defaults.
      h.simulateUnloadedChallengesRefresh();
      await new Promise((r) => setTimeout(r, 60));

      await openDetails(302);
      const solarisAssignBtn = document.querySelector(
        'button[aria-label="Assign Solaris to a challenge prompt"]',
      );
      const assignButtonAfterUnloadedRefresh = Boolean(solarisAssignBtn);
      solarisAssignBtn?.click();
      await new Promise((r) => setTimeout(r, 60));

      const dialog = document.querySelector('[role="dialog"][aria-label="Assign Solaris to a challenge prompt"]');
      const promptTextAfterRefresh = dialog?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';

      return {
        fetchesBeforeRemove,
        assignButtonBeforeRemove,
        fetchesAfterRemove,
        assignButtonAfterUnloadedRefresh,
        promptTextAfterRefresh,
      };
    })()`);

    expect(result.fetchesBeforeRemove).toBe(1);
    expect(result.assignButtonBeforeRemove).toBe(true);
    expect(result.fetchesAfterRemove).toBe(2);
    expect(result.assignButtonAfterUnloadedRefresh).toBe(true);
    expect(result.promptTextAfterRefresh).toContain("Labyrinthine fantasy");
    expect(result.promptTextAfterRefresh).not.toContain("Piranesi");
    expect(result.promptTextAfterRefresh).toContain("Classic philosophical sci-fi");
  });
});
