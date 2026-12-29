import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Settings Personal tags manager, merge/delete flows, and cross-view sync in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_tag_management_entry.svelte.ts",
      files: {
        "src/routes/__virtual_tag_management_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import ReaderPage from "./+page.svelte";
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
            series_position: null,
            score,
            score_explanation: "Matches your reading history.",
            source_count: 1,
            source_urls: ["https://books.example/" + id],
            status,
            note: "",
            tags,
            recommendation_run_id: null,
          });

          const makePageData = (initialView: "settings" | "saved" = "settings") => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "default",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-tags-1001",
            initialView,
            initialSettingsView: SettingsView,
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
            books: [
              makeBook(101, "Piranesi", "Susanna Clarke", "saved", 93, [
                "sci-fi-favorites",
                "book-club",
              ]),
              makeBook(102, "Leviathan Wakes", "James S. A. Corey", "saved", 90, [
                "sci-fi",
              ]),
            ],
            shortlistCount: 2,
            candidateCount: 2,
            acceptedCandidateCount: 2,
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            recommendation_genres: ["Sci-Fi"],
            recommendations_has_more: false,
            sources: [],
            history: [
              {
                id: 1,
                title: "Dune",
                author: "Frank Herbert",
                rating: 5,
                read_at: "2026-01-15",
                source: "manual",
                tags: ["sci-fi", "book-club"],
              },
            ],
            readCount: 1,
            priorDecisionCount: 0,
            preparation: {
              active: false,
              scanning: false,
              scoring: false,
            },
            overviewJobs: [],
            profile: {
              goodreads_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
              default_source_enabled: 1,
              default_source_id: 7,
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
              external_link_templates: [],
              muted_authors: [],
              api_tokens: [],
              saved_filter_presets: [
                {
                  id: "preset-sf-favs",
                  name: "Sci-Fi Favorites",
                  view: "saved",
                  filters: {
                    q: "",
                    genre: "",
                    exclude_genres: [],
                    published_after: "",
                    published_before: "",
                    length: "",
                    series_mode: "all",
                    author_familiarity: "all",
                    release_status: "all",
                    source_id: null,
                    sort: "score",
                    tag: "sci-fi-favorites",
                  },
                },
              ],
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 70,
                maximum_books: 5,
                only_new: true,
                app_url: "",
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
                mode: "off",
                provider: "",
                model: "",
                api_url: "",
                api_key_set: false,
              },
            },
          });

          let mounted: ReturnType<typeof mount> | null = null;
          const originalFetch = window.fetch.bind(window);
          const calls: Array<{ url: string; method: string; body: unknown }> = [];

          const makeInitialTagState = () => [
            { tag: "sci-fi", read_count: 18, shortlist_count: 4, total_count: 22, preset_count: 1, smart_list_count: 3 },
            { tag: "sci-fi-favorites", read_count: 6, shortlist_count: 1, total_count: 7, preset_count: 1, smart_list_count: 2 },
            { tag: "book-club", read_count: 11, shortlist_count: 3, total_count: 14, preset_count: 1, smart_list_count: 1 },
            { tag: "goodreads-2024", read_count: 7, shortlist_count: 0, total_count: 7, preset_count: 0, smart_list_count: 1 },
          ];

          const makeInitialListsState = () => [
            {
              id: 11,
              name: "Sci-Fi Smart",
              description: "Tagged sci-fi books",
              list_kind: "smart",
              rules: {
                scope: "all",
                tags: ["sci-fi"],
                exclude_tags: [],
                genres: [],
                exclude_genres: [],
                min_rating: null,
                max_rating: null,
                min_score: null,
                series_mode: "all",
                release_status: "all",
                sort: "score",
              },
              item_count: 2,
              members: [],
              created_at: "2026-03-01T00:00:00Z",
              updated_at: "2026-03-01T00:00:00Z",
            },
            {
              id: 12,
              name: "Goodreads 2024 Smart",
              description: "Tagged goodreads-2024 books",
              list_kind: "smart",
              rules: {
                scope: "all",
                tags: ["goodreads-2024"],
                exclude_tags: [],
                genres: [],
                exclude_genres: [],
                min_rating: null,
                max_rating: null,
                min_score: null,
                series_mode: "all",
                release_status: "all",
                sort: "score",
              },
              item_count: 7,
              members: [],
              created_at: "2026-03-01T00:00:00Z",
              updated_at: "2026-03-01T00:00:00Z",
            },
          ];

          let tagState = makeInitialTagState();
          let listsState = makeInitialListsState();
          let renameUpdatedSmartLists = 2;

          const mountReader = async (
            initialView: "settings" | "saved",
            options?: { renameUpdatedSmartLists?: number },
          ) => {
            if (mounted) {
              unmount(mounted);
              mounted = null;
            }
            calls.length = 0;
            tagState = makeInitialTagState();
            listsState = makeInitialListsState();
            renameUpdatedSmartLists = options?.renameUpdatedSmartLists ?? 2;

            window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
              const url = typeof input === "string" ? input : input.toString();
              const method = (init?.method ?? "GET").toUpperCase();
              let parsedBody: unknown = null;
              if (typeof init?.body === "string") {
                try { parsedBody = JSON.parse(init.body); } catch { parsedBody = init.body; }
              }
              if (url.startsWith("/api/tags") || url === "/api/lists") {
                calls.push({ url, method, body: parsedBody });
              }
              if (url === "/api/lists" && method === "GET") {
                return new Response(JSON.stringify({ lists: listsState }), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              }
              const listDetailMatch = url.match(/^\\/api\\/lists\\/(\\d+)$/);
              if (listDetailMatch && method === "GET") {
                const listId = Number(listDetailMatch[1]);
                const summary = listsState.find((entry) => entry.id === listId) ?? listsState[0];
                return new Response(
                  JSON.stringify({
                    list: summary ? { ...summary, items: [] } : null,
                  }),
                  {
                    status: summary ? 200 : 404,
                    headers: { "content-type": "application/json" },
                  },
                );
              }
              if (url === "/api/relationships" && method === "GET") {
                return new Response(JSON.stringify({ relationships: [] }), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              }
              if (url === "/api/tags" && method === "GET") {
                return new Response(JSON.stringify({ tags: tagState }), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              }
              if (url === "/api/tags/rename" && method === "POST") {
                tagState = [
                  { tag: "sci-fi", read_count: 24, shortlist_count: 5, total_count: 29, preset_count: 2, smart_list_count: 4 },
                  { tag: "book-club", read_count: 11, shortlist_count: 3, total_count: 14, preset_count: 1, smart_list_count: 1 },
                  { tag: "goodreads-2024", read_count: 7, shortlist_count: 0, total_count: 7, preset_count: 0, smart_list_count: 1 },
                ];
                listsState = listsState.map((entry) =>
                  entry.id === 11
                    ? { ...entry, item_count: 5, updated_at: "2026-03-02T00:00:00Z" }
                    : entry,
                );
                return new Response(
                  JSON.stringify({
                    from_tag: "sci-fi-favorites",
                    to_tag: "sci-fi",
                    merged: true,
                    updated_reads: 6,
                    updated_candidates: 1,
                    updated_shortlist: 1,
                    updated_presets: 1,
                    updated_smart_lists: renameUpdatedSmartLists,
                    saved_filter_presets: [
                      {
                        id: "preset-sf-favs",
                        name: "Sci-Fi Favorites",
                        view: "saved",
                        filters: {
                          q: "",
                          genre: "",
                          exclude_genres: [],
                          published_after: "",
                          published_before: "",
                          length: "",
                          series_mode: "all",
                          author_familiarity: "all",
                          release_status: "all",
                          source_id: null,
                          sort: "score",
                          tag: "sci-fi",
                        },
                      },
                    ],
                    tags: tagState,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              if (url === "/api/tags/delete" && method === "POST") {
                tagState = tagState.filter((entry) => entry.tag !== "goodreads-2024");
                listsState = listsState.map((entry) =>
                  entry.id === 12
                    ? {
                        ...entry,
                        item_count: 0,
                        rules: { ...entry.rules, tags: [] },
                        updated_at: "2026-03-03T00:00:00Z",
                      }
                    : entry,
                );
                return new Response(
                  JSON.stringify({
                    tag: "goodreads-2024",
                    updated_reads: 7,
                    updated_candidates: 0,
                    updated_shortlist: 0,
                    updated_presets: 0,
                    updated_smart_lists: 1,
                    saved_filter_presets: [],
                    tags: tagState,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              if (url.startsWith("/api/backups") || url.startsWith("/api/catalog-quality") || url.startsWith("/api/digest")) {
                return new Response(JSON.stringify({}), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              }
              return originalFetch(input, init);
            };

            const target = document.getElementById("app")!;
            target.innerHTML = "";
            await goto(initialView === "saved" ? "/?view=saved" : "/?view=settings");
            mounted = mount(ReaderPage, {
              target,
              props: { data: makePageData(initialView) as never, form: null },
            });
            flushSync();
          };

          (window as unknown as Record<string, unknown>).__tagTest = {
            calls,
            mountSettings: () => mountReader("settings"),
            mountShortlist: (options?: { renameUpdatedSmartLists?: number }) =>
              mountReader("saved", options),
          };
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("filters, sorts, merges with amber warning, and deletes tags with impact counts", async () => {
    const result = await session.evaluate<string>(`(async () => {
      const api = window.__tagTest;
      await api.mountSettings();

      const waitFor = async (fn, ms = 3000) => {
        const deadline = Date.now() + ms;
        while (Date.now() < deadline) {
          const val = fn();
          if (val) return val;
          await new Promise((r) => setTimeout(r, 25));
        }
        return null;
      };

      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 4);
      const initialCountText = document.querySelector('[data-personal-tags-count]')?.textContent?.trim() ?? "";
      const sourceUsageText = document.querySelector('[data-personal-tag-row="sci-fi-favorites"]')?.textContent?.replace(/\\s+/g, ' ').trim() ?? "";

      // Filter tags
      const filterInput = document.getElementById('settings-personal-tags-filter');
      filterInput.value = 'sci-fi';
      filterInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 2);
      const filteredCount = document.querySelectorAll('[data-personal-tag-row]').length;

      // Clear filter and sort alphabetically
      filterInput.value = '';
      filterInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 4);
      const sortSelect = document.getElementById('settings-personal-tags-sort');
      sortSelect.value = 'alphabetical';
      sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await new Promise((r) => setTimeout(r, 40));
      const alphaOrder = Array.from(document.querySelectorAll('[data-personal-tag-row]')).map((el) => el.getAttribute('data-personal-tag-row'));

      // Inline merge sci-fi-favorites -> sci-fi
      document.querySelector('[data-rename-tag="sci-fi-favorites"]').click();
      const renameInput = await waitFor(() => document.getElementById('personal-tag-rename-input'));
      renameInput.value = 'sci-fi';
      renameInput.dispatchEvent(new Event('input', { bubbles: true }));
      const mergeNotice = await waitFor(() => document.querySelector('[data-tag-merge-notice]'));
      const mergeNoticeText = mergeNotice?.textContent?.replace(/\\s+/g, ' ').trim() ?? "";
      const submitBtnLabel = document.querySelector('[data-submit-rename-tag="sci-fi-favorites"]')?.textContent?.trim() ?? "";

      document.querySelector('[data-submit-rename-tag="sci-fi-favorites"]').click();
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 3);

      // Inline delete goodreads-2024
      document.querySelector('[data-delete-tag="goodreads-2024"]').click();
      const deleteImpact = await waitFor(() => document.querySelector('[data-tag-delete-impact]'));
      const deleteImpactText = deleteImpact?.textContent?.replace(/\\s+/g, ' ').trim() ?? "";
      document.querySelector('[data-confirm-delete-tag="goodreads-2024"]').click();
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 2);

      const finalRows = Array.from(document.querySelectorAll('[data-personal-tag-row]')).map((el) => el.getAttribute('data-personal-tag-row'));
      return JSON.stringify({
        initialCountText,
        sourceUsageText,
        filteredCount,
        alphaOrder,
        mergeNoticeText,
        submitBtnLabel,
        deleteImpactText,
        finalRows,
        calls: api.calls,
      });
    })()`);

    const parsed = JSON.parse(result);
    expect(parsed.initialCountText).toBe("4 tags");
    expect(parsed.sourceUsageText).toContain("6 reads · 1 shortlist · 1 saved view · 2 smart lists");
    expect(parsed.filteredCount).toBe(2);
    expect(parsed.alphaOrder).toEqual([
      "book-club",
      "goodreads-2024",
      "sci-fi",
      "sci-fi-favorites",
    ]);
    expect(parsed.submitBtnLabel).toBe("Merge tags");
    expect(parsed.mergeNoticeText).toContain("Matches existing tag sci-fi.");
    expect(parsed.mergeNoticeText).toContain("6 reads");
    expect(parsed.mergeNoticeText).toContain("1 shortlist book");
    expect(parsed.mergeNoticeText).toContain("1 saved view");
    expect(parsed.mergeNoticeText).toContain("2 smart lists");
    expect(parsed.deleteImpactText).toContain("goodreads-2024");
    expect(parsed.deleteImpactText).toContain("7 reads");
    expect(parsed.deleteImpactText).toContain("1 smart list");
    expect(parsed.deleteImpactText).toContain("affected smart lists will stay saved with this tag filter cleared");
    expect(parsed.finalRows).toEqual(["book-club", "sci-fi"]);
    expect(
      parsed.calls.some(
        (c: { url: string; method: string }) =>
          c.url === "/api/tags/rename" && c.method === "POST",
      ),
    ).toBe(true);
    expect(
      parsed.calls.some(
        (c: { url: string; method: string }) =>
          c.url === "/api/tags/delete" && c.method === "POST",
      ),
    ).toBe(true);
    expect(
      parsed.calls.some(
        (c: { url: string; method: string }) =>
          c.url === "/api/lists" && c.method === "GET",
      ),
    ).toBe(false);
  }, 30_000);

  it("reloads custom lists and updates Shortlist list tab counts after tag rename and delete", async () => {
    const result = await session.evaluate<string>(`(async () => {
      const api = window.__tagTest;
      // Use updated_smart_lists: 0 on rename to confirm unconditional invalidation
      // when merging tags into an existing tag without rewriting list rules.
      await api.mountShortlist({ renameUpdatedSmartLists: 0 });

      const waitFor = async (fn, ms = 3000) => {
        const deadline = Date.now() + ms;
        while (Date.now() < deadline) {
          const val = fn();
          if (val) return val;
          await new Promise((r) => setTimeout(r, 25));
        }
        return null;
      };

      const countListFetches = () =>
        api.calls.filter((c) => c.url === "/api/lists" && c.method === "GET").length;

      const clickNav = (label) => {
        const buttons = Array.from(
          document.querySelectorAll('nav[aria-label="Primary navigation"] button'),
        );
        const match = buttons.find((btn) =>
          (btn.textContent ?? "").includes(label),
        );
        if (!match) throw new Error("Missing nav button: " + label);
        match.click();
      };

      // Preload lists on Shortlist and open Lists panel to verify initial Smart Rule List counts.
      await waitFor(() => countListFetches() >= 1);
      const listsToggle = await waitFor(() =>
        document.querySelector('[data-shortlist-panel-toggle="lists"]'),
      );
      listsToggle.click();
      await waitFor(
        () =>
          document.querySelector('[data-custom-list-tab="11"]') &&
          document.querySelector('[data-custom-list-tab="12"]'),
      );
      const initialSciFiTabText =
        document
          .querySelector('[data-custom-list-tab="11"]')
          ?.textContent?.replace(/\\s+/g, " ")
          .trim() ?? "";
      const initialGoodreadsTabText =
        document
          .querySelector('[data-custom-list-tab="12"]')
          ?.textContent?.replace(/\\s+/g, " ")
          .trim() ?? "";

      // Navigate to Settings and rename/merge sci-fi-favorites -> sci-fi.
      clickNav("Settings");
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 4);
      const listFetchesBeforeRename = countListFetches();

      document.querySelector('[data-rename-tag="sci-fi-favorites"]').click();
      const renameInput = await waitFor(() => document.getElementById('personal-tag-rename-input'));
      renameInput.value = 'sci-fi';
      renameInput.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-submit-rename-tag="sci-fi-favorites"]').click();
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 3);
      await waitFor(() => countListFetches() > listFetchesBeforeRename);
      await new Promise((r) => setTimeout(r, 50));
      const listFetchesAfterRename = countListFetches();

      // Return to Shortlist (Lists panel remains open) and verify updated count
      // without triggering another /api/lists fetch.
      clickNav("Shortlist");
      await waitFor(() =>
        (
          document
            .querySelector('[data-custom-list-tab="11"]')
            ?.textContent?.replace(/\\s+/g, " ")
            .trim() ?? ""
        ).includes("5"),
      );
      const postRenameSciFiTabText =
        document
          .querySelector('[data-custom-list-tab="11"]')
          ?.textContent?.replace(/\\s+/g, " ")
          .trim() ?? "";
      const listFetchesAfterReturnFromRename = countListFetches();

      // Navigate back to Settings and delete goodreads-2024.
      clickNav("Settings");
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 3);
      const listFetchesBeforeDelete = countListFetches();

      document.querySelector('[data-delete-tag="goodreads-2024"]').click();
      await waitFor(() => document.querySelector('[data-confirm-delete-tag="goodreads-2024"]'));
      document.querySelector('[data-confirm-delete-tag="goodreads-2024"]').click();
      await waitFor(() => document.querySelectorAll('[data-personal-tag-row]').length === 2);
      await waitFor(() => countListFetches() > listFetchesBeforeDelete);
      await new Promise((r) => setTimeout(r, 50));
      const listFetchesAfterDelete = countListFetches();

      // Return to Shortlist and verify deleted tag's Smart Rule List tab count updated
      // without triggering another /api/lists fetch.
      clickNav("Shortlist");
      await waitFor(() =>
        (
          document
            .querySelector('[data-custom-list-tab="12"]')
            ?.textContent?.replace(/\\s+/g, " ")
            .trim() ?? ""
        ).includes("0"),
      );
      const postDeleteGoodreadsTabText =
        document
          .querySelector('[data-custom-list-tab="12"]')
          ?.textContent?.replace(/\\s+/g, " ")
          .trim() ?? "";
      const listFetchesAfterReturnFromDelete = countListFetches();

      return JSON.stringify({
        initialSciFiTabText,
        initialGoodreadsTabText,
        listFetchesBeforeRename,
        listFetchesAfterRename,
        listFetchesAfterReturnFromRename,
        postRenameSciFiTabText,
        listFetchesBeforeDelete,
        listFetchesAfterDelete,
        listFetchesAfterReturnFromDelete,
        postDeleteGoodreadsTabText,
      });
    })()`);

    const parsed = JSON.parse(result);
    expect(parsed.initialSciFiTabText).toContain("Sci-Fi Smart");
    expect(parsed.initialSciFiTabText).toContain("2");
    expect(parsed.initialGoodreadsTabText).toContain("Goodreads 2024 Smart");
    expect(parsed.initialGoodreadsTabText).toContain("7");
    expect(parsed.listFetchesAfterRename).toBeGreaterThan(
      parsed.listFetchesBeforeRename,
    );
    expect(parsed.listFetchesAfterReturnFromRename).toBe(
      parsed.listFetchesAfterRename,
    );
    expect(parsed.postRenameSciFiTabText).toContain("Sci-Fi Smart");
    expect(parsed.postRenameSciFiTabText).toContain("5");
    expect(parsed.listFetchesAfterDelete).toBeGreaterThan(
      parsed.listFetchesBeforeDelete,
    );
    expect(parsed.listFetchesAfterReturnFromDelete).toBe(
      parsed.listFetchesAfterDelete,
    );
    expect(parsed.postDeleteGoodreadsTabText).toContain("Goodreads 2024 Smart");
    expect(parsed.postDeleteGoodreadsTabText).toContain("0");
  }, 30_000);
});
