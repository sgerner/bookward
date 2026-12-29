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

          const makePageData = () => ({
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
            initialView: "settings",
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

          let tagState = [
            { tag: "sci-fi", read_count: 18, shortlist_count: 4, total_count: 22, preset_count: 1, smart_list_count: 3 },
            { tag: "sci-fi-favorites", read_count: 6, shortlist_count: 1, total_count: 7, preset_count: 1, smart_list_count: 2 },
            { tag: "book-club", read_count: 11, shortlist_count: 3, total_count: 14, preset_count: 1, smart_list_count: 1 },
            { tag: "goodreads-2024", read_count: 7, shortlist_count: 0, total_count: 7, preset_count: 0, smart_list_count: 1 },
          ];

          (window as unknown as Record<string, unknown>).__tagTest = {
            calls,
            async mountSettings() {
              if (mounted) {
                unmount(mounted);
                mounted = null;
              }
              window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
                const url = typeof input === "string" ? input : input.toString();
                const method = (init?.method ?? "GET").toUpperCase();
                let parsedBody: unknown = null;
                if (typeof init?.body === "string") {
                  try { parsedBody = JSON.parse(init.body); } catch { parsedBody = init.body; }
                }
                if (url.startsWith("/api/tags")) {
                  calls.push({ url, method, body: parsedBody });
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
                  return new Response(
                    JSON.stringify({
                      from_tag: "sci-fi-favorites",
                      to_tag: "sci-fi",
                      merged: true,
                      updated_reads: 6,
                      updated_candidates: 1,
                      updated_shortlist: 1,
                      updated_presets: 1,
                      updated_smart_lists: 2,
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
              await goto("/?view=settings");
              mounted = mount(ReaderPage, {
                target,
                props: { data: makePageData() as never, form: null },
              });
              flushSync();
            },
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
  }, 30_000);
});
