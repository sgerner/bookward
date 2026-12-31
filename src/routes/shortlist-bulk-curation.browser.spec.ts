import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Shortlist multi-select bar with atomic bulk edits and undo (Chromium)", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_shortlist_bulk_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_shortlist_bulk_entry.svelte.ts": `
          import "./layout.css";
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import Page from "./+page.svelte";

          type MockBook = {
            id: number;
            title: string;
            author: string;
            genres: string;
            status: string;
            restore_status?: "recommended" | "new" | "checked";
            dnf_stopped_at?: string | null;
            tags: string[];
            owned: boolean;
            book_format: "print" | "ebook" | "audiobook" | null;
            shelf_location?: string | null;
            shortlist_position: number | null;
            defer_until?: string | null;
            defer_reason?: string | null;
            defer_return_status?: string | null;
            score: number;
            metadata_confidence: number;
            explanation: string[];
            reason: string;
            recommendation_run_id: string;
          };

          const makeInitialBooks = (): MockBook[] => [
            {
              id: 301,
              title: "Piranesi",
              author: "Susanna Clarke",
              genres: "Fantasy",
              status: "saved",
              tags: ["fantasy", "short"],
              owned: false,
              book_format: null,
              shelf_location: "Study > Wall Case > Shelf 2",
              shortlist_position: 1,
              score: 94,
              metadata_confidence: 0.95,
              explanation: ["Atmospheric mystery"],
              reason: "Atmospheric mystery",
              recommendation_run_id: "",
            },
            {
              id: 302,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              genres: "Sci-Fi",
              status: "saved",
              tags: ["sci-fi", "old"],
              owned: true,
              book_format: "print",
              shelf_location: "Living Room > Bookcase B > Shelf 1",
              shortlist_position: 2,
              score: 91,
              metadata_confidence: 0.95,
              explanation: ["Classic worldbuilding"],
              reason: "Classic worldbuilding",
              recommendation_run_id: "",
            },
            {
              id: 303,
              title: "A Wizard of Earthsea",
              author: "Ursula K. Le Guin",
              genres: "Fantasy",
              status: "saved",
              tags: ["fantasy"],
              owned: false,
              book_format: "ebook",
              shortlist_position: 3,
              score: 89,
              metadata_confidence: 0.95,
              explanation: ["Mythic fantasy"],
              reason: "Mythic fantasy",
              recommendation_run_id: "",
            },
          ];

          let serverBooks = makeInitialBooks();
          let listMembers: number[] = [302];
          let nextDecisionId = 500;
          const decisionHistory = new Map<
            number,
            {
              id: number;
              previous_status: string;
              previous_shortlist_position: number | null;
              previous_dnf_stopped_at: string | null;
              cleared_prompt_id: number | null;
            }
          >();
          const requests: Array<{ url: string; body: unknown }> = [];
          let refreshAllCount = 0;
          let challengesFetchCount = 0;
          let listsFetchCount = 0;
          let failNextBulkUndoDetail = "";
          let deferredRefreshResolve: (() => void) | null = null;
          let deferNextRefreshAll = false;
          let promptAssignedCandidateId: number | null = null;

          const buildChallenges = () => [
            {
              id: 11,
              name: "2026 Reading Challenge",
              description: "Prompt list",
              year: 2026,
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
              completed_count: 0,
              planned_count: promptAssignedCandidateId !== null ? 1 : 0,
              total_count: 1,
              prompts: [
                {
                  id: 101,
                  challenge_id: 11,
                  position: 1,
                  title: "A book with a labyrinth",
                  notes: "",
                  read_id: null,
                  candidate_id: promptAssignedCandidateId,
                  status: promptAssignedCandidateId !== null ? "planned" : "open",
                  book_title:
                    promptAssignedCandidateId !== null
                      ? (serverBooks.find((b) => b.id === promptAssignedCandidateId)?.title ?? "")
                      : "",
                  book_author:
                    promptAssignedCandidateId !== null
                      ? (serverBooks.find((b) => b.id === promptAssignedCandidateId)?.author ?? "")
                      : "",
                },
              ],
            },
          ];

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-shortlist-bulk-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: serverBooks
              .filter((book) => book.status === "recommended" || book.status === "saved" || book.status === "imported" || book.status === "maybe_later")
              .map((book) => ({ ...book, tags: [...book.tags] })),
            recommendations_has_more: false,
            recommendation_genres: ["Fantasy", "Sci-Fi"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 0,
            shortlistCount: serverBooks.filter((book) => book.status === "saved" || book.status === "imported").length,
            candidateCount: serverBooks.length,
            acceptedCandidateCount: serverBooks.length,
            priorDecisionCount: 0,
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
            readingChallenges: buildChallenges(),
            challengeShortlistBooks: serverBooks
              .filter((book) => book.status === "saved" || book.status === "imported")
              .map((book) => ({ id: book.id, title: book.title, author: book.author })),
            readingChallengesLoaded: true,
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
              snooze_months: 3,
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

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            const method = (init?.method ?? "GET").toUpperCase();
            if (url.includes("/api/challenges") && method === "GET") {
              challengesFetchCount += 1;
              return new Response(
                JSON.stringify({
                  challenges: buildChallenges(),
                  shortlist_books: serverBooks
                    .filter((book) => book.status === "saved" || book.status === "imported")
                    .map((book) => ({ id: book.id, title: book.title, author: book.author })),
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/lists") && method === "GET") {
              listsFetchCount += 1;
              return new Response(
                JSON.stringify({
                  lists: [
                    {
                      id: 7,
                      name: "Weekend Queue",
                      description: "Manual shortlist picks",
                      list_kind: "manual",
                      item_count: listMembers.length,
                      members: listMembers.map((cid, idx) => ({
                        id: 1000 + idx,
                        candidate_id: cid,
                        read_id: null,
                        position: idx + 1,
                        note: "",
                      })),
                      created_at: "2026-01-01T00:00:00Z",
                      updated_at: "2026-01-01T00:00:00Z",
                    },
                  ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/recommendations/bulk-edit") && method === "POST") {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as {
                ids?: number[];
                add_tags?: string[];
                remove_tags?: string[];
                owned?: boolean;
                book_format?: "print" | "ebook" | "audiobook" | null;
                add_to_list_id?: number;
                restore_items?: Array<{
                  id: number;
                  tags?: string[];
                  owned?: boolean;
                  book_format?: "print" | "ebook" | "audiobook" | null;
                  remove_from_list_id?: number | null;
                }>;
              };
              requests.push({ url, body: parsed });
              if (parsed.restore_items) {
                let listRemoved = 0;
                const items = parsed.restore_items.map((entry) => {
                  const row = serverBooks.find((b) => b.id === entry.id)!;
                  const previous_tags = [...row.tags];
                  const previous_owned = row.owned;
                  const previous_book_format = row.book_format;
                  if (entry.tags !== undefined) row.tags = [...entry.tags];
                  if (entry.owned !== undefined) row.owned = entry.owned;
                  if (Object.prototype.hasOwnProperty.call(entry, "book_format")) {
                    row.book_format = entry.book_format ?? null;
                  }
                  let removed_from_list_id: number | null = null;
                  if (entry.remove_from_list_id === 7 && listMembers.includes(row.id)) {
                    listMembers = listMembers.filter((id) => id !== row.id);
                    removed_from_list_id = 7;
                    listRemoved += 1;
                  }
                  return {
                    id: row.id,
                    status: row.status,
                    tags: [...row.tags],
                    previous_tags,
                    owned: row.owned,
                    previous_owned,
                    book_format: row.book_format,
                    previous_book_format,
                    added_to_list_id: null,
                    removed_from_list_id,
                    changed: true,
                    capped_tags: [],
                  };
                });
                return new Response(
                  JSON.stringify({
                    updated: items.length,
                    skipped: 0,
                    capped_count: 0,
                    list_added_count: 0,
                    list_skipped_existing_count: 0,
                    list_removed_count: listRemoved,
                    items,
                    job_id: null,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              let listAdded = 0;
              let listSkipped = 0;
              const hasFormat = Object.prototype.hasOwnProperty.call(parsed, "book_format");
              const items = (parsed.ids ?? []).map((id) => {
                const row = serverBooks.find((b) => b.id === id)!;
                const previous_tags = [...row.tags];
                const previous_owned = row.owned;
                const previous_book_format = row.book_format;
                let nextTags = row.tags.filter(
                  (t) => !(parsed.remove_tags ?? []).some((r) => r.toLowerCase() === t.toLowerCase()),
                );
                for (const add of parsed.add_tags ?? []) {
                  if (!nextTags.some((t) => t.toLowerCase() === add.toLowerCase())) {
                    nextTags = [...nextTags, add];
                  }
                }
                const nextOwned = parsed.owned !== undefined ? parsed.owned : row.owned;
                const nextFormat = hasFormat ? (parsed.book_format ?? null) : row.book_format;
                let added_to_list_id: number | null = null;
                if (parsed.add_to_list_id === 7) {
                  if (listMembers.includes(row.id)) {
                    listSkipped += 1;
                  } else {
                    listMembers = [...listMembers, row.id];
                    added_to_list_id = 7;
                    listAdded += 1;
                  }
                }
                const changed =
                  JSON.stringify(nextTags) !== JSON.stringify(previous_tags) ||
                  nextOwned !== previous_owned ||
                  nextFormat !== previous_book_format ||
                  added_to_list_id !== null;
                row.tags = nextTags;
                row.owned = nextOwned;
                row.book_format = nextFormat;
                return {
                  id: row.id,
                  status: row.status,
                  tags: [...row.tags],
                  previous_tags,
                  owned: row.owned,
                  previous_owned,
                  book_format: row.book_format,
                  previous_book_format,
                  added_to_list_id,
                  removed_from_list_id: null,
                  changed,
                  capped_tags: [],
                };
              });
              return new Response(
                JSON.stringify({
                  updated: items.filter((item) => item.changed).length,
                  skipped: 0,
                  capped_count: 0,
                  list_added_count: listAdded,
                  list_skipped_existing_count: listSkipped,
                  list_removed_count: 0,
                  items,
                  job_id: null,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/recommendations/bulk-feedback") && method === "POST") {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as {
                ids: number[];
                action: "maybe_later" | "restore";
                defer_until?: string;
                defer_reason?: string;
              };
              requests.push({ url, body: parsed });
              const decisions = parsed.ids.map((id) => {
                const row = serverBooks.find((b) => b.id === id)!;
                const decisionId = ++nextDecisionId;
                const clearedPromptId =
                  parsed.action === "restore" && promptAssignedCandidateId === id ? 101 : null;
                decisionHistory.set(decisionId, {
                  id,
                  previous_status: row.status,
                  previous_shortlist_position: row.shortlist_position,
                  previous_dnf_stopped_at: row.dnf_stopped_at ?? null,
                  cleared_prompt_id: clearedPromptId,
                });
                if (parsed.action === "maybe_later") {
                  row.status = "maybe_later";
                  row.defer_until = parsed.defer_until ?? "2027-03-01";
                  row.defer_reason = parsed.defer_reason ?? "date";
                  row.defer_return_status = "saved";
                } else {
                  row.status = row.restore_status ?? "recommended";
                  row.shortlist_position = null;
                  row.dnf_stopped_at = null;
                  if (clearedPromptId !== null) {
                    promptAssignedCandidateId = null;
                  }
                }
                return { id, decision_id: decisionId };
              });
              const positions =
                parsed.action === "restore"
                  ? serverBooks
                      .filter((b) => b.status === "saved")
                      .map((b, idx) => {
                        b.shortlist_position = idx + 1;
                        return { id: b.id, shortlist_position: idx + 1 };
                      })
                  : undefined;
              return new Response(
                JSON.stringify({
                  updated: parsed.ids.length,
                  skipped: 0,
                  status: parsed.action === "maybe_later" ? "maybe_later" : "recommended",
                  ids: parsed.ids,
                  decisions,
                  ...(parsed.action === "maybe_later"
                    ? {
                        defer_until: parsed.defer_until ?? "2027-03-01",
                        defer_reason: parsed.defer_reason ?? "date",
                      }
                    : {}),
                  ...(positions ? { positions } : {}),
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/recommendations/bulk-undo") && method === "POST") {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as {
                decisions: Array<{ id: number; decision_id: number }>;
              };
              requests.push({ url, body: parsed });
              if (failNextBulkUndoDetail) {
                const detail = failNextBulkUndoDetail;
                failNextBulkUndoDetail = "";
                return new Response(
                  JSON.stringify({ detail }),
                  { status: 409, headers: { "content-type": "application/json" } },
                );
              }
              const items = parsed.decisions.map(({ id, decision_id }) => {
                const row = serverBooks.find((b) => b.id === id)!;
                const saved = decisionHistory.get(decision_id)!;
                row.status = saved.previous_status;
                row.shortlist_position = saved.previous_shortlist_position;
                row.dnf_stopped_at = saved.previous_dnf_stopped_at;
                if (saved.cleared_prompt_id !== null) {
                  promptAssignedCandidateId = id;
                }
                row.defer_until = null;
                row.defer_reason = null;
                row.defer_return_status = null;
                return {
                  id,
                  status: row.status,
                  shortlist_position: row.shortlist_position,
                  dnf_stopped_at: row.dnf_stopped_at,
                  defer_until: null,
                  defer_reason: null,
                  defer_return_status: null,
                };
              });
              const positions = serverBooks
                .filter((b) => b.status === "saved" && b.shortlist_position !== null)
                .sort((a, b) => (a.shortlist_position ?? 99) - (b.shortlist_position ?? 99))
                .map((b) => ({ id: b.id, shortlist_position: b.shortlist_position }));
              return new Response(
                JSON.stringify({ undone: items.length, items, positions }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return new Response(JSON.stringify({}), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          (window as unknown as Record<string, unknown>).__mockRefreshAll = async () => {
            refreshAllCount += 1;
            if (deferNextRefreshAll) {
              deferNextRefreshAll = false;
              await new Promise<void>((resolve) => {
                deferredRefreshResolve = resolve;
              });
            }
            liveData.value = buildReaderData();
            flushSync();
          };

          function mountShortlist(
            extraBooks = 0,
            options: { mixedRestore?: boolean } = {},
          ) {
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            window.history.replaceState({}, "", "/?view=saved");
            setHarnessPage({
              url: new URL("/?view=saved", "http://bookward.test/"),
              status: 200,
              error: null,
              form: null,
            });
            const target = document.getElementById("app")!;
            target.innerHTML = "";
            serverBooks = makeInitialBooks();
            if (options.mixedRestore) {
              serverBooks[0].restore_status = "recommended";
              serverBooks[1].restore_status = "new";
              serverBooks[2].restore_status = "checked";
              serverBooks[2].dnf_stopped_at = "page 90";
              promptAssignedCandidateId = 303;
            } else {
              promptAssignedCandidateId = null;
            }
            const first = serverBooks[0];
            for (let index = 0; index < extraBooks; index += 1) {
              serverBooks.push({ ...first, id: 1000 + index, title: "Extra " + index, shortlist_position: 4 + index });
            }
            listMembers = [302];
            requests.length = 0;
            refreshAllCount = 0;
            challengesFetchCount = 0;
            listsFetchCount = 0;
            failNextBulkUndoDetail = "";
            deferNextRefreshAll = false;
            deferredRefreshResolve = null;
            liveData.value = buildReaderData();
            activeMount = mount(Page, {
              target,
              props: {
                get data() {
                  return liveData.value as unknown as Record<string, unknown>;
                },
                get form() {
                  return page.form;
                },
              },
            });
            flushSync();
          }

          (window as unknown as Record<string, unknown>).__shortlistBulkHarness = {
            mountShortlist,
            getRequests: () => requests,
            getListMembers: () => [...listMembers],
            getCounts: () => ({
              refreshAllCount,
              challengesFetchCount,
              listsFetchCount,
            }),
            getPromptAssignedCandidateId: () => promptAssignedCandidateId,
            setFailNextBulkUndo: (detail: string) => {
              failNextBulkUndoDetail = detail;
            },
            deferNextRefreshAll: () => {
              deferNextRefreshAll = true;
            },
            resolveDeferredRefresh: () => {
              const fn = deferredRefreshResolve;
              deferredRefreshResolve = null;
              fn?.();
            },
          };

          mountShortlist();
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForExpr(expr: string, timeoutMs = 6000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      if (await session.evaluate<boolean>(`Boolean(${expr})`)) return;
      await new Promise((resolve) => setTimeout(resolve, 40));
    }
    throw new Error(`Timed out waiting for: ${expr}`);
  }

  it("supports select mode, bulk tags/metadata/list, bulk snooze/remove, atomic undo, and focus restoration", async () => {
    await waitForExpr(`document.querySelector('[data-shortlist-select-toggle]')`);

    // 1. Toggle Select mode and select all visible (3 books)
    await session.evaluate(`
      document.querySelector('[data-shortlist-select-toggle]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-bar]')`);
    await waitForExpr(`document.querySelectorAll('[data-shortlist-select-checkbox]').length === 3`);

    await session.evaluate(`
      document.querySelector('[data-shortlist-select-all]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '3 selected'`);

    // 2. Bulk add tags and verify immediate card tag update + Undo
    await session.evaluate(`
      const input = document.querySelector('[data-shortlist-bulk-add-input]');
      input.value = 'priority';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-add-btn]')?.disabled`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-add-btn]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-undo-btn]')`);
    const tagsAfterAdd = await session.evaluate<string>(
      `document.querySelector('[data-book-card-tags="301"]')?.textContent ?? ''`,
    );
    expect(tagsAfterAdd).toContain("priority");

    // Undo restores prior tags
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-undo-btn]')?.click();
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-undo-banner]')`);
    const tagsAfterUndo = await session.evaluate<string>(
      `document.querySelector('[data-book-card-tags="301"]')?.textContent ?? ''`,
    );
    expect(tagsAfterUndo).not.toContain("priority");

    // 2b. Bulk remove tag ("fantasy") and Undo
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-remove-select]')`);
    await session.evaluate(`
      const remSel = document.querySelector('[data-shortlist-bulk-remove-select]');
      remSel.value = 'fantasy';
      remSel.dispatchEvent(new Event('change', { bubbles: true }));
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-remove-tag-btn]')?.disabled`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-remove-tag-btn]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-undo-btn]')`);
    const tagsAfterRemove = await session.evaluate<string>(
      `document.querySelector('[data-book-card-tags="301"]')?.textContent ?? ''`,
    );
    expect(tagsAfterRemove).not.toContain("fantasy");
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-undo-btn]')?.click();
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-undo-banner]')`);
    const tagsAfterRemoveUndo = await session.evaluate<string>(
      `document.querySelector('[data-book-card-tags="301"]')?.textContent ?? ''`,
    );
    expect(tagsAfterRemoveUndo).toContain("fantasy");

    // 3. Bulk mark owned + set format + add to personal list
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-owned-btn]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-undo-btn]')`);

    await session.evaluate(`
      const fmt = document.querySelector('[data-shortlist-bulk-format-select]');
      fmt.value = 'audiobook';
      fmt.dispatchEvent(new Event('change', { bubbles: true }));
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-format-btn]')?.disabled`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-format-btn]')?.click();
    `);
    await waitForExpr(`
      window.__shortlistBulkHarness.getRequests().some((r) =>
        r.url.includes('/api/recommendations/bulk-edit') && r.body.book_format === 'audiobook'
      )
    `);

    await waitForExpr(`document.querySelector('[data-shortlist-bulk-list-select]')`);
    await session.evaluate(`
      const listSel = document.querySelector('[data-shortlist-bulk-list-select]');
      listSel.value = '7';
      listSel.dispatchEvent(new Event('change', { bubbles: true }));
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-list-btn]')?.disabled`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-list-btn]')?.click();
    `);
    await waitForExpr(`window.__shortlistBulkHarness.getListMembers().length === 3`);
    // Undo removes only the 2 newly added books, keeping 302
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-undo-btn]')?.click();
    `);
    await waitForExpr(`window.__shortlistBulkHarness.getListMembers().length === 1`);
    expect(await session.evaluate<number[]>(`window.__shortlistBulkHarness.getListMembers()`)).toEqual([302]);

    // 4. Select 2 books and bulk snooze -> disappears from shortlist -> Undo restores
    await session.evaluate(`
      document.querySelector('[data-shortlist-clear-selection]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '0 selected'`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-select-checkbox="301"]')?.click();
      document.querySelector('[data-shortlist-select-checkbox="302"]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '2 selected'`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-snooze-btn]')?.click();
    `);
    await waitForExpr(`document.querySelectorAll('[data-shortlist-select-checkbox]').length === 1`);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-undo-btn]')`);

    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-undo-btn]')?.click();
    `);
    await waitForExpr(`document.querySelectorAll('[data-shortlist-select-checkbox]').length === 3`);

    // 5. Select 2 books and bulk remove -> compacts remaining -> Undo restores all 3
    await session.evaluate(`
      document.querySelector('[data-shortlist-select-checkbox="301"]')?.click();
      document.querySelector('[data-shortlist-select-checkbox="302"]')?.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '2 selected'`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-remove-btn]')?.click();
    `);
    await waitForExpr(`document.querySelectorAll('[data-shortlist-select-checkbox]').length === 1`);
    await session.evaluate(`
      document.querySelector('[data-shortlist-bulk-undo-btn]')?.click();
    `);
    await waitForExpr(`document.querySelectorAll('[data-shortlist-select-checkbox]').length === 3`);

    // 6. Done exits Select mode and restores focus to Select toggle button
    await session.evaluate(`
      const doneBtn = document.querySelector('[data-shortlist-select-done]');
      doneBtn.focus();
      doneBtn.click();
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-bar]')`);
    await waitForExpr(`document.activeElement === document.querySelector('[data-shortlist-select-toggle]')`);
  }, 60_000);

  it("keeps keyboard focus in the toolbar when an action disables its own button", async () => {
    await session.evaluate(`window.__shortlistBulkHarness.mountShortlist()`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-toggle]')`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-toggle]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-checkbox="301"]')`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-checkbox="301"]').click()`);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-snooze-btn]').disabled`);
    await session.evaluate(`
      const snooze = document.querySelector('[data-shortlist-bulk-snooze-btn]');
      snooze.focus();
      snooze.click();
    `);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-undo-btn]')`);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-bar]').contains(document.activeElement) && !document.activeElement.disabled`);
    await session.evaluate(`
      const undo = document.querySelector('[data-shortlist-bulk-undo-btn]');
      undo.focus();
      undo.click();
    `);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-undo-banner]')`);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-bar]').contains(document.activeElement) && !document.activeElement.disabled`);
    expect(
      await session.evaluate<boolean>(`document.activeElement !== document.body`),
    ).toBe(true);
  }, 30_000);

  it("leaves a checkbox unchecked when the 100-book cap rejects it", async () => {
    await session.evaluate(`window.__shortlistBulkHarness.mountShortlist(98)`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-toggle]')`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-toggle]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-all]')`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-all]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]').textContent.trim() === '100 selected'`);
    await session.evaluate(`[...document.querySelectorAll('[data-shortlist-select-checkbox]')].find((box) => !box.checked).click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-error]')`);
    expect(
      await session.evaluate<number>(`document.querySelectorAll('[data-shortlist-select-checkbox]:checked').length`),
    ).toBe(100);
  }, 30_000);

  it("re-hydrates workspace, challenges, and lists on mixed bulk remove and undo, preserving undo banner until complete", async () => {
    await session.evaluate(`window.__shortlistBulkHarness.mountShortlist(0, { mixedRestore: true })`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-toggle]')`);

    // Initial state shows stopping note on manual-check book 303
    expect(
      await session.evaluate<string>(`document.body.textContent ?? ''`),
    ).toContain("page 90");

    await session.evaluate(`document.querySelector('[data-shortlist-select-toggle]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-all]')`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-all]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '3 selected'`);

    const beforeRemove = await session.evaluate<{ refreshAllCount: number; challengesFetchCount: number; listsFetchCount: number }>(
      `window.__shortlistBulkHarness.getCounts()`,
    );
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-remove-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().refreshAllCount > ${beforeRemove.refreshAllCount}`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().challengesFetchCount > ${beforeRemove.challengesFetchCount}`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${beforeRemove.listsFetchCount}`);
    await waitForExpr(`document.querySelectorAll('[data-shortlist-select-checkbox]').length === 0`);
    // Undo banner is preserved across reloadActiveWorkspace
    expect(
      await session.evaluate<boolean>(`Boolean(document.querySelector('[data-shortlist-bulk-undo-banner]'))`),
    ).toBe(true);
    expect(
      await session.evaluate<number | null>(`window.__shortlistBulkHarness.getPromptAssignedCandidateId()`),
    ).toBeNull();
    expect(
      await session.evaluate<string>(`document.body.textContent ?? ''`),
    ).not.toContain("page 90");

    // Defer refresh during bulk undo to confirm undo banner stays visible until undo + refresh complete
    const beforeUndo = await session.evaluate<{ refreshAllCount: number; challengesFetchCount: number; listsFetchCount: number }>(
      `window.__shortlistBulkHarness.getCounts()`,
    );
    await session.evaluate(`window.__shortlistBulkHarness.deferNextRefreshAll()`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-undo-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().refreshAllCount > ${beforeUndo.refreshAllCount}`);
    expect(
      await session.evaluate<boolean>(`Boolean(document.querySelector('[data-shortlist-bulk-undo-banner]'))`),
    ).toBe(true);

    await session.evaluate(`window.__shortlistBulkHarness.resolveDeferredRefresh()`);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-undo-banner]')`);
    await waitForExpr(`document.querySelectorAll('[data-shortlist-select-checkbox]').length === 3`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().challengesFetchCount > ${beforeUndo.challengesFetchCount}`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${beforeUndo.listsFetchCount}`);
    expect(
      await session.evaluate<string>(`document.body.textContent ?? ''`),
    ).toContain("page 90");
    expect(
      await session.evaluate<number | null>(`window.__shortlistBulkHarness.getPromptAssignedCandidateId()`),
    ).toBe(303);

    // Bulk remove again and switch to Discover: only eligible book (Piranesi) appears, not disabled-source or manual-check
    await session.evaluate(`document.querySelector('[data-shortlist-select-all]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '3 selected'`);
    const beforeSecondRemove = await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().refreshAllCount`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-remove-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().refreshAllCount > ${beforeSecondRemove}`);
    await session.evaluate(`
      const discoverTab = [...document.querySelectorAll('a, button')].find((el) => el.textContent?.trim() === 'Discover');
      discoverTab?.click();
    `);
    await waitForExpr(`document.body.textContent.includes('Piranesi')`);
    const discoverText = await session.evaluate<string>(`document.body.textContent ?? ''`);
    expect(discoverText).toContain("Piranesi");
    expect(discoverText).not.toContain("The Left Hand of Darkness");
    expect(discoverText).not.toContain("A Wizard of Earthsea");
  }, 45_000);

  it("displays shortlistBulkError alert outside Select Mode when bulk undo fails after closing Select Mode", async () => {
    await session.evaluate(`window.__shortlistBulkHarness.mountShortlist(0, { mixedRestore: true })`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-toggle]')`);

    await session.evaluate(`document.querySelector('[data-shortlist-select-toggle]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-checkbox="301"]')`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-checkbox="301"]').click()`);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-remove-btn]').disabled`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-remove-btn]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-undo-btn]')`);

    // Close Select Mode with Done
    await session.evaluate(`document.querySelector('[data-shortlist-select-done]').click()`);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-bar]')`);
    expect(
      await session.evaluate<boolean>(`Boolean(document.querySelector('[data-shortlist-bulk-undo-banner]'))`),
    ).toBe(true);

    // Trigger bulk undo failure outside Select Mode
    await session.evaluate(`window.__shortlistBulkHarness.setFailNextBulkUndo('The recommendation changed after this decision')`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-undo-btn]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-bulk-error][role="alert"]')`);
    const alertText = await session.evaluate<string>(
      `document.querySelector('[data-shortlist-bulk-error][role="alert"]')?.textContent?.trim() ?? ''`,
    );
    expect(alertText).toContain("The recommendation changed after this decision");
    expect(
      await session.evaluate<number>(`document.querySelectorAll('[data-shortlist-bulk-error][role="alert"]').length`),
    ).toBe(1);
  }, 30_000);

  it("refreshes Smart Lists via /api/lists when bulk editing tags, ownership, or format and undoing", async () => {
    await session.evaluate(`window.__shortlistBulkHarness.mountShortlist()`);
    await waitForExpr(`document.querySelector('[data-shortlist-select-toggle]')`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-toggle]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount >= 1`);
    await session.evaluate(`document.querySelector('[data-shortlist-select-checkbox="301"]').click()`);
    await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '1 selected'`);

    // 1. Bulk add tag + undo
    let prevLists = await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`);
    await session.evaluate(`{
      const tagInput = document.querySelector('[data-shortlist-bulk-add-input]');
      tagInput.value = 'smart-tag';
      tagInput.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-shortlist-bulk-add-btn]').click();
    }`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${prevLists}`);
    expect(
      await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`),
    ).toBeGreaterThan(prevLists);
    prevLists = await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-undo-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${prevLists}`);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-undo-banner]')`);
    expect(
      await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`),
    ).toBeGreaterThan(prevLists);

    // 2. Bulk mark owned + undo
    prevLists = await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-owned-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${prevLists}`);
    expect(
      await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`),
    ).toBeGreaterThan(prevLists);
    prevLists = await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-undo-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${prevLists}`);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-undo-banner]')`);
    expect(
      await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`),
    ).toBeGreaterThan(prevLists);

    // 3. Bulk set format + undo
    prevLists = await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`);
    await session.evaluate(`{
      const formatSelect = document.querySelector('[data-shortlist-bulk-format-select]');
      formatSelect.value = 'audiobook';
      formatSelect.dispatchEvent(new Event('change', { bubbles: true }));
    }`);
    await waitForExpr(`!document.querySelector('[data-shortlist-bulk-format-btn]').disabled`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-format-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${prevLists}`);
    expect(
      await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`),
    ).toBeGreaterThan(prevLists);
    prevLists = await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`);
    await session.evaluate(`document.querySelector('[data-shortlist-bulk-undo-btn]').click()`);
    await waitForExpr(`window.__shortlistBulkHarness.getCounts().listsFetchCount > ${prevLists}`);
    expect(
      await session.evaluate<number>(`window.__shortlistBulkHarness.getCounts().listsFetchCount`),
    ).toBeGreaterThan(prevLists);
  }, 45_000);

  it("reflows Shortlist bulk actions and shelf rename without horizontal overflow or clipped buttons at 320px", async () => {
    await session.setViewport(320, 640);
    await session.evaluate(`(() => {
      if (!document.querySelector('meta[name="viewport"]')) {
        document.head.insertAdjacentHTML("beforeend", '<meta name="viewport" content="width=device-width, initial-scale=1">');
      }
    })()`);
    try {
      await waitForExpr(`window.innerWidth === 320`);
      await session.evaluate(`window.__shortlistBulkHarness.mountShortlist()`);
      await waitForExpr(`document.querySelector('[data-shortlist-select-toggle]')`);

      await session.evaluate(`document.querySelector('[data-shortlist-select-toggle]')?.click()`);
      await waitForExpr(`document.querySelector('[data-shortlist-bulk-bar]')`);
      await session.evaluate(`document.querySelector('[data-shortlist-select-all]')?.click()`);
      await waitForExpr(`document.querySelector('[data-shortlist-selected-count]')?.textContent?.trim() === '3 selected'`);

      const bulkMetrics = await session.evaluate<{
        docFits: boolean;
        bulkBarFits: boolean;
        clippedSelectors: string[];
      }>(`(() => {
        const bulkBar = document.querySelector('[data-shortlist-bulk-bar]');
        const box = bulkBar.getBoundingClientRect();
        const paddingLeft = parseFloat(getComputedStyle(bulkBar).paddingLeft);
        const clippedSelectors = [];
        for (const el of bulkBar.querySelectorAll('form, input, select, button')) {
          const rect = el.getBoundingClientRect();
          if (rect.width === 0 && rect.height === 0) continue;
          if (rect.left < box.left - 0.5 || rect.right > box.right + 0.5 || rect.right > 320.5) {
            const attr = Array.from(el.attributes).map((a) => a.name).find((n) => n.startsWith('data-')) ?? el.tagName.toLowerCase();
            clippedSelectors.push(attr + ':' + Math.round(rect.left) + '..' + Math.round(rect.right) + '/box:' + Math.round(box.left) + '..' + Math.round(box.right));
          }
        }
        return {
          docFits: document.documentElement.scrollWidth <= 320,
          bulkBarFits: paddingLeft >= 15 && box.left >= -0.5 && box.right <= 320.5 && bulkBar.scrollWidth <= bulkBar.clientWidth + 1,
          clippedSelectors,
        };
      })()`);

      expect(bulkMetrics.docFits).toBe(true);
      expect(bulkMetrics.bulkBarFits).toBe(true);
      expect(bulkMetrics.clippedSelectors).toEqual([]);

      await waitForExpr(`document.querySelector('[data-shortlist-filter-menu]')`);
      await session.evaluate(`document.querySelector('[data-shortlist-filter-menu]')?.click()`);
      await waitForExpr(`document.querySelector('[data-shortlist-filter-option="shelf"]')`);
      await session.evaluate(`document.querySelector('[data-shortlist-filter-option="shelf"]')?.click()`);
      await waitForExpr(`document.querySelector('[data-shortlist-shelf-browser-toggle]')`);
      await session.evaluate(`document.querySelector('[data-shortlist-shelf-browser-toggle]')?.click()`);
      await waitForExpr(`document.querySelector('[data-shelf-browser-room="Study"]')`);
      await session.evaluate(`document.querySelector('[data-shelf-browser-room="Study"]')?.click()`);
      await waitForExpr(`document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]')`);
      await session.evaluate(`document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]')?.click()`);
      await waitForExpr(`document.querySelector('[data-shelf-browser-rename-form="shortlist"]')`);

      const renameMetrics = await session.evaluate<{
        docFits: boolean;
        renameFormFits: boolean;
        clippedSelectors: string[];
        saveVisible: boolean;
        cancelVisible: boolean;
      }>(`(() => {
        const form = document.querySelector('[data-shelf-browser-rename-form="shortlist"]');
        const box = form.getBoundingClientRect();
        const clippedSelectors = [];
        for (const el of form.querySelectorAll('label, input, button')) {
          const rect = el.getBoundingClientRect();
          if (rect.width === 0 && rect.height === 0) continue;
          if (rect.left < box.left - 0.5 || rect.right > box.right + 0.5 || rect.right > 320.5) {
            const attr = Array.from(el.attributes).map((a) => a.name).find((n) => n.startsWith('data-')) ?? el.tagName.toLowerCase();
            clippedSelectors.push(attr + ':' + Math.round(rect.left) + '..' + Math.round(rect.right) + '/box:' + Math.round(box.left) + '..' + Math.round(box.right));
          }
        }
        const saveRect = document.querySelector('[data-shelf-browser-rename-save="shortlist"]').getBoundingClientRect();
        const cancelRect = document.querySelector('[data-shelf-browser-rename-cancel="shortlist"]').getBoundingClientRect();
        return {
          docFits: document.documentElement.scrollWidth <= 320,
          renameFormFits: box.left >= -0.5 && box.right <= 320.5 && form.scrollWidth <= form.clientWidth + 1,
          clippedSelectors,
          saveVisible: saveRect.width > 0 && saveRect.right <= 320.5,
          cancelVisible: cancelRect.width > 0 && cancelRect.right <= 320.5,
        };
      })()`);

      expect(renameMetrics.docFits).toBe(true);
      expect(renameMetrics.renameFormFits).toBe(true);
      expect(renameMetrics.clippedSelectors).toEqual([]);
      expect(renameMetrics.saveVisible).toBe(true);
      expect(renameMetrics.cancelVisible).toBe(true);
    } finally {
      await session.setViewport(1280, 900);
    }
  }, 45_000);
});
