import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  OPEN_BOOK_DETAILS,
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("personal tags keyboard focus, URL reload, and stale filter sync in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_personal_tags_entry.svelte.ts",
      files: {
        "src/routes/__virtual_ReadingHistoryTagsHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "../lib/components/reader/ReadingHistoryPanel.svelte";

            const cacheKey = {};
            const sessionKey = {};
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
            />
          </main>
        `,
        "src/routes/__virtual_personal_tags_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import ReaderPage from "./+page.svelte";
          import ReadingHistoryTagsHost from "./__virtual_ReadingHistoryTagsHost.svelte";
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
            recommendation_run_id: status === "recommended" ? "run-tags-1001" : "",
          });

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-tags-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-tags-1001",
            books: [
              makeBook(201, "Piranesi", "Susanna Clarke", "saved", 95, ["favorites", "owned"]),
              makeBook(202, "Solaris", "Stanislaw Lem", "saved", 91, ["sci-fi"]),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 401, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15", tags: ["favorites", "classic"] },
            ],
            readCount: 1,
            shortlistCount: 2,
            candidateCount: 2,
            acceptedCandidateCount: 2,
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
              total: 2,
              accepted: 2,
              pending: 0,
              rejected: 0,
              high_confidence: 2,
              low_confidence: 0,
            },
            muted_authors: [],
            api_tokens: [],
            initialView: "saved",
            activeView: "saved",
            initialSettingsView: SettingsView,
          };

          const historyItems = [
            {
              id: 401,
              title: "Dune",
              author: "Frank Herbert",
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
              tags: ["favorites", "classic"],
            },
            {
              id: 402,
              title: "Hyperion",
              author: "Dan Simmons",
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
              tags: ["sci-fi"],
            },
          ];

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/recommendations/") && url.endsWith("/tags")) {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as { tags?: string[] };
              return new Response(
                JSON.stringify({ id: 201, tags: parsed.tags ?? [], status: "saved", job_id: null }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/reading-history/401") && init?.method === "PUT") {
              const parsed = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as { tags?: string[] };
              historyItems[0] = { ...historyItems[0], tags: parsed.tags ?? [] };
              return new Response(
                JSON.stringify({ item: { tags: parsed.tags ?? [], source: "manual" } }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/reading-history/scores")) {
              return new Response(
                JSON.stringify({ scores: [] }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.includes("/api/reading-history")) {
              return new Response(
                JSON.stringify({ items: historyItems }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return new Response(
              JSON.stringify([]),
              { status: 200, headers: { "content-type": "application/json" } },
            );
          };

          const root = document.getElementById("app") ?? document.body;
          let activeApp: Record<string, unknown> | null = null;

          const mountShortlistWithUrl = async (urlPath: string) => {
            if (activeApp) {
              unmount(activeApp);
              activeApp = null;
            }
            root.innerHTML = "";
            await goto(urlPath, { replaceState: true, shallow: true });
            activeApp = mount(ReaderPage, {
              target: root,
              props: {
                data: {
                  ...initialData,
                  books: initialData.books.map((b) => ({ ...b, tags: [...b.tags] })),
                },
                form: null,
              },
            }) as Record<string, unknown>;
            flushSync();
          };

          const mountReadingHistory = () => {
            if (activeApp) {
              unmount(activeApp);
              activeApp = null;
            }
            root.innerHTML = "";
            activeApp = mount(ReadingHistoryTagsHost, {
              target: root,
            }) as Record<string, unknown>;
            flushSync();
          };

          (window as unknown as Record<string, unknown>).__personalTagsHarness = {
            mountShortlistWithUrl,
            mountReadingHistory,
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

  it("restores Shortlist ?tag= on reload, clears URL on stale tag removal, and preserves keyboard focus", async () => {
    const result = await session.evaluate<string>(`(async () => {
      const harness = window.__personalTagsHarness;
      await harness.mountShortlistWithUrl("/?view=saved&tag=favorites");

      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 60; i += 1) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 25));
        }
        throw new Error("Timed out waiting for: " + label);
      };

      // 1. Reload with ?view=saved&tag=favorites initializes savedTag and filters to Piranesi only
      await waitFor(() => document.querySelectorAll('article[data-book-card]').length === 1, "initial filtered card");
      const initialCardIds = Array.from(document.querySelectorAll('article[data-book-card]')).map((el) => el.getAttribute('data-book-card'));
      const initialSearch = window.location.search;

      // 2. Open tag editor -> Escape -> focus returns to Add tag button (not document.body)
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
      const addBtn = document.querySelector('[data-add-book-tag="201"]');
      addBtn.focus();
      addBtn.click();
      await waitFor(() => document.getElementById('book-tag-input-201') === document.activeElement, "tag input focused");
      document.getElementById('book-tag-input-201').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await waitFor(() => document.querySelector('[data-add-book-tag="201"]') === document.activeElement, "focus restored after Escape");
      const afterEscapeFocus = document.activeElement?.getAttribute('data-add-book-tag');

      // 3. Open tag editor -> Cancel -> focus returns to Add tag button
      document.querySelector('[data-add-book-tag="201"]').click();
      await waitFor(() => Boolean(document.querySelector('[data-cancel-book-tag="201"]')), "cancel button visible");
      const cancelBtn = document.querySelector('[data-cancel-book-tag="201"]');
      cancelBtn.focus();
      cancelBtn.click();
      await waitFor(() => document.querySelector('[data-add-book-tag="201"]') === document.activeElement, "focus restored after Cancel");
      const afterCancelFocus = document.activeElement?.getAttribute('data-add-book-tag');

      // 4. Open tag editor -> Save new tag -> focus returns to Add tag button
      document.querySelector('[data-add-book-tag="201"]').click();
      await waitFor(() => Boolean(document.getElementById('book-tag-input-201')), "tag input visible for add");
      const inputEl = document.getElementById('book-tag-input-201');
      inputEl.value = 'book-club';
      inputEl.dispatchEvent(new Event('input', { bubbles: true }));
      const saveBtn = document.querySelector('[data-save-book-tag="201"]');
      saveBtn.focus();
      saveBtn.click();
      await waitFor(() => Boolean(document.querySelector('[data-remove-book-tag="201:book-club"]')), "added tag rendered");
      await waitFor(() => document.querySelector('[data-add-book-tag="201"]') === document.activeElement, "focus restored after Save");
      const afterSaveFocus = document.activeElement?.getAttribute('data-add-book-tag');

      // 5. Remove "favorites" (the last matching filtered tag) -> clears URL ?tag= & moves focus to adjacent remove button ("owned")
      const removeFavBtn = document.querySelector('[data-remove-book-tag="201:favorites"]');
      removeFavBtn.focus();
      removeFavBtn.click();
      await waitFor(() => !document.querySelector('[data-remove-book-tag="201:favorites"]'), "favorites tag removed");
      await waitFor(() => !new URLSearchParams(window.location.search).has('tag'), "tag query param cleared");
      await waitFor(() => document.activeElement?.getAttribute('data-remove-book-tag') === '201:owned', "focus moved to adjacent remove button");
      const afterRemoveFavFocus = document.activeElement?.getAttribute('data-remove-book-tag');
      const clearedSearch = window.location.search;
      const cardsAfterClear = document.querySelectorAll('article[data-book-card]').length;

      // 6. Remove remaining tags until none left -> focus moves to Add tag button (never document.body)
      document.querySelector('[data-remove-book-tag="201:owned"]').click();
      await waitFor(() => !document.querySelector('[data-remove-book-tag="201:owned"]'), "owned tag removed");
      await waitFor(() => document.activeElement?.getAttribute('data-remove-book-tag') === '201:book-club', "focus moved to book-club remove button");
      document.querySelector('[data-remove-book-tag="201:book-club"]').click();
      await waitFor(() => !document.querySelector('[data-remove-book-tag="201:book-club"]'), "last tag removed");
      await waitFor(() => document.querySelector('[data-add-book-tag="201"]') === document.activeElement, "focus moved to Add tag after last removal");
      const afterRemoveLastFocus = document.activeElement?.getAttribute('data-add-book-tag');

      return JSON.stringify({
        initialCardIds,
        initialSearch,
        afterEscapeFocus,
        afterCancelFocus,
        afterSaveFocus,
        afterRemoveFavFocus,
        clearedSearch,
        cardsAfterClear,
        afterRemoveLastFocus,
      });
    })()`);

    const parsed = JSON.parse(result);
    expect(parsed.initialCardIds).toEqual(["201"]);
    expect(parsed.initialSearch).toContain("tag=favorites");
    expect(parsed.afterEscapeFocus).toBe("201");
    expect(parsed.afterCancelFocus).toBe("201");
    expect(parsed.afterSaveFocus).toBe("201");
    expect(parsed.afterRemoveFavFocus).toBe("201:owned");
    expect(parsed.clearedSearch).not.toContain("tag=");
    expect(parsed.cardsAfterClear).toBe(2);
    expect(parsed.afterRemoveLastFocus).toBe("201");
  });

  it("recovers keyboard focus and resets stale tag filter in ReadingHistoryPanel", async () => {
    const result = await session.evaluate<string>(`(async () => {
      const harness = window.__personalTagsHarness;
      harness.mountReadingHistory();

      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 60; i += 1) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 25));
        }
        throw new Error("Timed out waiting for: " + label);
      };

      ${OPEN_BOOK_DETAILS}
      await waitFor(() => Boolean(document.querySelector('[data-read-card="401"]')), "reading history loaded");
      document.querySelector('[data-reading-history-more-filters]').click();
      await waitFor(() => Boolean(document.getElementById('reading-history-tag-filter')), "more filters open");

      // 1. Select "favorites" in tag filter select
      const tagSelect = Array.from(document.querySelectorAll('select')).find((sel) =>
        Array.from(sel.options).some((opt) => opt.value === 'favorites'),
      );
      if (!tagSelect) throw new Error("Reading history tag filter select not found");
      tagSelect.value = 'favorites';
      tagSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await waitFor(() => document.querySelectorAll('article').length === 1, "filtered to 1 read card");

      // 2. Escape & Cancel focus recovery
      await openDetails(401);
      const addBtn = document.querySelector('[data-add-read-tag="401"]');
      addBtn.focus();
      addBtn.click();
      await waitFor(() => document.getElementById('read-tag-input-401') === document.activeElement, "read tag input focused");
      document.getElementById('read-tag-input-401').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await waitFor(() => document.querySelector('[data-add-read-tag="401"]') === document.activeElement, "read focus restored after Escape");
      const afterEscapeFocus = document.activeElement?.getAttribute('data-add-read-tag');

      document.querySelector('[data-add-read-tag="401"]').click();
      await waitFor(() => Boolean(document.querySelector('[data-cancel-read-tag="401"]')), "read cancel button visible");
      const cancelBtn = document.querySelector('[data-cancel-read-tag="401"]');
      cancelBtn.focus();
      cancelBtn.click();
      await waitFor(() => document.querySelector('[data-add-read-tag="401"]') === document.activeElement, "read focus restored after Cancel");
      const afterCancelFocus = document.activeElement?.getAttribute('data-add-read-tag');

      // 3. Remove "favorites" (last matching tag) -> clears active tag filter bar & moves focus to adjacent remove button ("classic")
      const removeFavBtn = document.querySelector('[data-remove-read-tag="401:favorites"]');
      removeFavBtn.focus();
      removeFavBtn.click();
      await waitFor(() => !document.querySelector('[data-remove-read-tag="401:favorites"]'), "favorites removed from read");
      await waitFor(() => !document.querySelector('[data-reading-history-active-tag-bar]'), "active tag filter bar cleared");
      await waitFor(() => document.activeElement?.getAttribute('data-remove-read-tag') === '401:classic', "focus moved to classic remove button");
      const afterRemoveFavFocus = document.activeElement?.getAttribute('data-remove-read-tag');
      const selectValueAfterRemove = tagSelect.value;
      const cardsAfterReset = document.querySelectorAll('article').length;

      // 4. Re-add "favorites" -> filter must stay cleared (does not snap back) & focus returns to Add tag button
      document.querySelector('[data-add-read-tag="401"]').click();
      await waitFor(() => Boolean(document.getElementById('read-tag-input-401')), "read tag input visible for re-add");
      const inputEl = document.getElementById('read-tag-input-401');
      inputEl.value = 'favorites';
      inputEl.dispatchEvent(new Event('input', { bubbles: true }));
      const saveBtn = document.querySelector('[data-save-read-tag="401"]');
      saveBtn.focus();
      saveBtn.click();
      await waitFor(() => Boolean(document.querySelector('[data-remove-read-tag="401:favorites"]')), "favorites re-added");
      await waitFor(() => document.querySelector('[data-add-read-tag="401"]') === document.activeElement, "focus restored after Save");
      const afterSaveFocus = document.activeElement?.getAttribute('data-add-read-tag');
      const selectValueAfterReadd = tagSelect.value;
      const cardsAfterReadd = document.querySelectorAll('article').length;
      const activeBarAfterReadd = Boolean(document.querySelector('[data-reading-history-active-tag-bar]'));

      return JSON.stringify({
        afterEscapeFocus,
        afterCancelFocus,
        afterRemoveFavFocus,
        selectValueAfterRemove,
        cardsAfterReset,
        afterSaveFocus,
        selectValueAfterReadd,
        cardsAfterReadd,
        activeBarAfterReadd,
      });
    })()`);

    const parsed = JSON.parse(result);
    expect(parsed.afterEscapeFocus).toBe("401");
    expect(parsed.afterCancelFocus).toBe("401");
    expect(parsed.afterRemoveFavFocus).toBe("401:classic");
    expect(parsed.selectValueAfterRemove).toBe("");
    expect(parsed.cardsAfterReset).toBe(2);
    expect(parsed.afterSaveFocus).toBe("401");
    expect(parsed.selectValueAfterReadd).toBe("");
    expect(parsed.cardsAfterReadd).toBe(2);
    expect(parsed.activeBarAfterReadd).toBe(false);
  });

  it("supports multi-tag intersections and -tag exclusions with removable chips and URL persistence", async () => {
    const result = await session.evaluate<string>(`(async () => {
      const harness = window.__personalTagsHarness;
      await harness.mountShortlistWithUrl("/?view=saved&tag=favorites&tag=owned&exclude_tag=cozy");

      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 60; i += 1) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 25));
        }
        throw new Error("Timed out waiting for: " + label);
      };

      await waitFor(() => document.querySelectorAll('article[data-book-card]').length === 1, "multi-tag shortlist match");
      const shortlistCardIds = Array.from(document.querySelectorAll('article[data-book-card]')).map((el) => el.getAttribute('data-book-card'));
      const includedChips = Array.from(document.querySelectorAll('[data-shortlist-included-tag-chip]')).map((el) => el.getAttribute('data-shortlist-included-tag-chip'));
      const excludedChips = Array.from(document.querySelectorAll('[data-shortlist-excluded-tag-chip]')).map((el) => el.textContent?.trim());

      // Removing an included chip updates URL and keeps remaining filters active
      document.querySelector('[data-shortlist-included-tag-chip="favorites"]').click();
      await waitFor(() => !document.querySelector('[data-shortlist-included-tag-chip="favorites"]'), "favorites chip removed");
      const searchAfterRemove = window.location.search;

      // Reading History multi-tag include + exclude
      harness.mountReadingHistory();
      await waitFor(() => document.querySelectorAll('article').length === 2, "reading history 2 books");
      document.querySelector('[data-reading-history-more-filters]').click();
      await waitFor(() => Boolean(document.getElementById('reading-history-exclude-tag-filter')), "more filters open");
      const excludeSelect = document.getElementById('reading-history-exclude-tag-filter');
      if (!excludeSelect) throw new Error("Reading history exclude tag select not found");
      excludeSelect.value = 'favorites';
      excludeSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await waitFor(() => document.querySelectorAll('article').length === 1, "reading history excluded favorites");
      const historyExcludedChipText = document.querySelector('[data-reading-history-excluded-tag-chip="favorites"]')?.textContent?.trim();

      return JSON.stringify({
        shortlistCardIds,
        includedChips,
        excludedChips,
        searchAfterRemove,
        historyExcludedChipText,
      });
    })()`);

    const parsed = JSON.parse(result);
    expect(parsed.shortlistCardIds).toEqual(["201"]);
    expect(parsed.includedChips).toEqual(["favorites", "owned"]);
    expect(parsed.excludedChips).toEqual(["-cozy"]);
    expect(parsed.searchAfterRemove).toContain("tag=owned");
    expect(parsed.searchAfterRemove).toContain("exclude_tag=cozy");
    expect(parsed.searchAfterRemove).not.toContain("tag=favorites");
    expect(parsed.historyExcludedChipText).toBe("-favorites");
  });

  it("aligns Shortlist and Reading History Add tag accessible names with their exact visible labels", async () => {
    await session.evaluate(`(async () => {
      const harness = window.__personalTagsHarness;
      await harness.mountShortlistWithUrl("/?view=saved");
      for (let i = 0; i < 60 && !document.querySelector('article[data-book-card="201"]'); i += 1) {
        await new Promise((r) => setTimeout(r, 25));
      }
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
    })()`);

    const shortlistAddTagAx = await session.getAxSummary('[data-add-book-tag="201"]');
    const shortlistAddTagVisible = await session.evaluate<string>(
      `(document.querySelector('[data-add-book-tag="201"]')?.innerText ?? '').replace(/\\s+/g, ' ').trim()`,
    );
    expect(shortlistAddTagVisible).toBe("Add tag");
    expect(shortlistAddTagAx.name).toBe("Add tag to Piranesi");
    expect(shortlistAddTagAx.name.startsWith(shortlistAddTagVisible)).toBe(true);

    await session.evaluate(`(async () => {
      const harness = window.__personalTagsHarness;
      harness.mountReadingHistory();
      for (let i = 0; i < 60 && !document.querySelector('[data-read-card="401"]'); i += 1) {
        await new Promise((r) => setTimeout(r, 25));
      }
      ${OPEN_BOOK_DETAILS}
      await openDetails(401);
    })()`);

    const historyAddTagAx = await session.getAxSummary('[data-add-read-tag="401"]');
    const historyAddTagVisible = await session.evaluate<string>(
      `(document.querySelector('[data-add-read-tag="401"]')?.innerText ?? '').replace(/\\s+/g, ' ').trim()`,
    );
    expect(historyAddTagVisible).toBe("Add tag");
    expect(historyAddTagAx.name).toBe("Add tag to Dune");
    expect(historyAddTagAx.name.startsWith(historyAddTagVisible)).toBe(true);
  });
});
