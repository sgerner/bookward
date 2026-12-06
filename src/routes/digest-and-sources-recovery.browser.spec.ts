import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { OPML_LIMIT_MESSAGE } from "../lib/server/engine";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Digest preview/filtering without auto-paging and Sources 503/413 recovery journeys", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];
  const shortlistBulkPayloads: Array<{ ids: string[]; runIds: string[] }> = [];
  let saveFiltersStatus: 200 | 503 = 503;
  let importOpmlStatus: 200 | 503 = 503;
  let exportOpmlStatus: 200 | 503 = 503;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_digest_sources_entry.svelte.ts",
      files: {
        "src/routes/__virtual_digest_sources_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";
          import ErrorPage from "./+error.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const makeBook = (id: number, title: string, score: number, status = "recommended") => ({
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
            genres: ["Science Fiction"],
            series_label: null,
            score,
            metadata_confidence: 0.95,
            explanation: ["High reader affinity"],
            reason: "High reader affinity",
            status,
            recommendation_run_id: status === "recommended" ? "run-digest-900" : "",
          });

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-digest-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-digest-900",
            books: [
              makeBook(701, "Permutation City", 95),
              makeBook(702, "Diaspora", 92),
              makeBook(703, "Low Score Entry", 74),
            ],
            recommendations_has_more: true,
            recommendation_genres: ["Science Fiction"],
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
              digest: {
                enabled: true,
                channels: ["email"],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 90,
                maximum_books: 5,
                only_new: true,
                app_url: "http://bookward.test",
                discord_webhook_set: false,
                email_to: "reader@example.org",
                email_from: "bookward@example.org",
                smtp_host: "smtp.example.org",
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
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(initialHref: string) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildReaderData();
            window.history.replaceState({}, "", initialHref);
            setHarnessPage({
              url: new URL(initialHref, "http://bookward.test/"),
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

          function mountError(status: number, message: string) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            setHarnessPage({
              url: new URL("http://bookward.test/?view=sources"),
              status,
              error: { message },
            });
            activeMount = mount(ErrorPage, { target });
            flushSync();
          }

          Object.assign(window, {
            __flush: flushSync,
            __goto: goto,
            __page: page,
            __setHarnessPage: setHarnessPage,
            __mountReader: mountReader,
            __mountError: mountError,
            __applySavedFilters: (includeGenres: string[], excludeGenres: string[]) => {
              liveData.value = {
                ...liveData.value,
                sources: liveData.value.sources.map((s) =>
                  s.id === 7
                    ? { ...s, filters: { include_genres: includeGenres, exclude_genres: excludeGenres } }
                    : s,
                ),
              };
            },
          });

          mountReader("http://bookward.test/?view=settings");
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          if (req.url.pathname === "/api/recommendations") {
            recommendationsRequests.push(req.url.pathname + req.url.search);
            return {
              status: 200,
              body: JSON.stringify({ items: [], has_more: false }),
            };
          }

          if (req.url.pathname === "/api/digest/preview") {
            return {
              status: 200,
              body: JSON.stringify({
                period: "2026-W49",
                count: 2,
                minimum_score: 90,
                maximum_books: 5,
                items: [
                  { id: 701, title: "Permutation City", author: "Author 701", score: 95 },
                  { id: 702, title: "Diaspora", author: "Author 702", score: 92 },
                ],
              }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/shortlistBulk")) {
            const raw = req.postData ?? "";
            const idMatches = Array.from(
              raw.matchAll(/name="ids"\r?\n\r?\n([^\r\n]+)/g),
              (m) => m[1],
            );
            const runMatches = Array.from(
              raw.matchAll(/name="run_ids"\r?\n\r?\n([^\r\n]+)/g),
              (m) => m[1],
            );
            shortlistBulkPayloads.push({ ids: idMatches, runIds: runMatches });
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: "Added 2 books to your shortlist.",
                  delta: {
                    books: [
                      { id: 701, status: "saved" },
                      { id: 702, status: "saved" },
                    ],
                  },
                },
              }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/configureSourceFilters")) {
            if (saveFiltersStatus === 503) {
              return {
                status: 503,
                body: JSON.stringify({
                  type: "failure",
                  status: 503,
                  data: {
                    message: "Bookward's recommendation engine is unavailable.",
                  },
                }),
              };
            }
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: "Source filters saved.",
                },
              }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/importOpml")) {
            if (importOpmlStatus === 503) {
              return {
                status: 503,
                body: JSON.stringify({
                  type: "failure",
                  status: 503,
                  data: {
                    message: "Bookward's recommendation engine is unavailable.",
                  },
                }),
              };
            }
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  opmlImport: {
                    imported: 2,
                    duplicates: 0,
                    skipped: 0,
                    skipReasons: [],
                  },
                },
              }),
            };
          }

          if (req.url.pathname === "/api/sources/opml") {
            if (exportOpmlStatus === 503) {
              return {
                status: 503,
                headers: { "content-type": "application/json; charset=utf-8" },
                body: JSON.stringify({
                  detail: "Recommendation engine unreachable",
                  message: "Bookward's recommendation engine is unavailable.",
                }),
              };
            }
            return {
              status: 200,
              headers: {
                "content-type": "text/x-opml; charset=utf-8",
                "content-disposition": 'attachment; filename="bookward-sources.opml"',
              },
              body: '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><body></body></opml>',
            };
          }

          return null;
        },
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("previews Digest in Settings, opens ?view=discover&digest=1 with zero auto-paging fetches, restores Clear/View all focus, and submits shortlistBulk", async () => {
    recommendationsRequests.length = 0;
    shortlistBulkPayloads.length = 0;

    // 1. Wait for SettingsView, run Preview current matches, and click Open in Discover
    await session.evaluate(`(async () => {
      for (let i = 0; i < 40 && !Array.from(document.querySelectorAll("button")).some((b) => b.textContent?.includes("Preview matching books")); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const previewBtn = Array.from(document.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Preview matching books"),
      );
      if (!previewBtn) throw new Error("Digest preview button missing; page text: " + document.body.innerText);
      previewBtn.click();
      for (let i = 0; i < 40 && !document.querySelector('a[href="/?view=discover&digest=1"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const openLink = document.querySelector('a[href="/?view=discover&digest=1"]');
      if (!openLink) throw new Error("Digest preview did not render; page text: " + document.body.innerText);
      openLink.click();
      window.__flush();
    })()`);

    // Allow IntersectionObserver & microtasks plenty of time to fire if DiscoverLoadMoreFooter were mounted
    await new Promise((resolve) => setTimeout(resolve, 120));

    const digestViewCheck = await session.evaluate<{
      locationSearch: string;
      digestBannerPresent: boolean;
      visibleCardTitles: string[];
      hasLoadMoreFooter: boolean;
    }>(`(() => ({
      locationSearch: window.location.search,
      digestBannerPresent: Boolean(document.querySelector('section[aria-label="Digest review"]')),
      visibleCardTitles: Array.from(document.querySelectorAll("#main-content article h2")).map(
        (el) => el.textContent?.trim() ?? "",
      ),
      hasLoadMoreFooter: Boolean(document.querySelector('[aria-label="More recommendations"]')),
    }))()`);

    expect(digestViewCheck).toEqual({
      locationSearch: "?view=discover&digest=1",
      digestBannerPresent: true,
      visibleCardTitles: ["Permutation City", "Diaspora"],
      hasLoadMoreFooter: false,
    });
    expect(recommendationsRequests).toEqual([]);

    // 2. Select all visible, focus Clear and press Enter -> focus must stay inside Digest review (not body!)
    await session.evaluate(`(() => {
      const selectAll = Array.from(
        document.querySelectorAll('section[aria-label="Digest review"] button'),
      ).find((b) => b.textContent?.includes("Select all visible"));
      selectAll.click();
      window.__flush();
      const clearBtn = Array.from(
        document.querySelectorAll('section[aria-label="Digest review"] button'),
      ).find((b) => b.textContent?.trim() === "Clear");
      clearBtn.focus();
    })()`);

    await session.pressKey("Enter");
    await session.evaluate(`window.__flush()`);

    const afterClearFocus = await session.evaluate<{
      activeText: string;
      isBody: boolean;
      clearStillPresent: boolean;
    }>(`(() => ({
      activeText: document.activeElement?.textContent?.trim() ?? "",
      isBody: document.activeElement === document.body,
      clearStillPresent: Array.from(
        document.querySelectorAll('section[aria-label="Digest review"] button'),
      ).some((b) => b.textContent?.trim() === "Clear"),
    }))()`);

    expect(afterClearFocus).toEqual({
      activeText: "Select all visible",
      isBody: false,
      clearStillPresent: false,
    });

    // 3. Focus View all and press Enter -> Digest banner unmounts and focus lands inside Discover (#main-content)
    await session.evaluate(`(() => {
      const viewAllBtn = Array.from(
        document.querySelectorAll('section[aria-label="Digest review"] button'),
      ).find((b) => b.textContent?.includes("View all"));
      viewAllBtn.focus();
    })()`);

    await session.pressKey("Enter");
    await new Promise((resolve) => setTimeout(resolve, 35));

    const afterViewAllFocus = await session.evaluate<{
      digestBannerPresent: boolean;
      locationSearch: string;
      focusInsideMain: boolean;
      isBody: boolean;
      visibleCardCount: number;
    }>(`(() => ({
      digestBannerPresent: Boolean(document.querySelector('section[aria-label="Digest review"]')),
      locationSearch: window.location.search,
      focusInsideMain: Boolean(document.getElementById("main-content")?.contains(document.activeElement)),
      isBody: document.activeElement === document.body,
      visibleCardCount: document.querySelectorAll("#main-content article").length,
    }))()`);

    expect(afterViewAllFocus).toEqual({
      digestBannerPresent: false,
      locationSearch: "",
      focusInsideMain: true,
      isBody: false,
      visibleCardCount: 3,
    });

    // 4. Re-enter ?view=discover&digest=1, select picks, and submit shortlistBulk
    await session.evaluate(`(async () => {
      await window.__goto("?view=discover&digest=1", { shallow: true });
      window.__flush();
      const selectAll = Array.from(
        document.querySelectorAll('section[aria-label="Digest review"] button'),
      ).find((b) => b.textContent?.includes("Select all visible"));
      selectAll.click();
      window.__flush();
      const submitBtn = Array.from(
        document.querySelectorAll('section[aria-label="Digest review"] button[type="submit"]'),
      )[0];
      submitBtn.click();
      for (let i = 0; i < 30 && document.querySelectorAll("#main-content article").length > 0; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
    })()`);

    expect(shortlistBulkPayloads).toEqual([
      {
        ids: ["701", "702"],
        runIds: ["701:run-digest-900", "702:run-digest-900"],
      },
    ]);
  });

  it("preserves Sources genre filter drafts on 503, resets OPML file input on success, handles 503 OPML export inline, and shows non-CSV 413 messages on +error.svelte", async () => {
    await session.evaluate(`window.__mountReader("http://bookward.test/?view=sources")`);
    await session.evaluate(`(async () => {
      for (let i = 0; i < 40 && !document.getElementById("sources-panel-tab-permanent"); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
    })()`);

    // 1. Genre filter draft preserved across 503 failure, then synced on 200 save
    saveFiltersStatus = 503;
    const after503FilterSave = await session.evaluate<{
      detailsOpen: boolean;
      includeValue: string;
      excludeValue: string;
    }>(`(async () => {
      const form = document.querySelector('form[action="?/configureSourceFilters"]');
      const details = form.closest("details");
      details.open = true;
      details.dispatchEvent(new Event("toggle"));

      const includeInput = form.querySelector('input[name="includeGenres"]');
      const excludeInput = form.querySelector('input[name="excludeGenres"]');
      includeInput.value = "cyberpunk, space opera";
      includeInput.dispatchEvent(new Event("input", { bubbles: true }));
      excludeInput.value = "romance";
      excludeInput.dispatchEvent(new Event("input", { bubbles: true }));

      const saveBtn = form.querySelector('button[value="save"]');
      saveBtn.click();
      for (let i = 0; i < 30 && saveBtn.getAttribute("aria-busy") === "true"; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      return {
        detailsOpen: details.open,
        includeValue: includeInput.value,
        excludeValue: excludeInput.value,
      };
    })()`);

    expect(after503FilterSave).toEqual({
      detailsOpen: true,
      includeValue: "cyberpunk, space opera",
      excludeValue: "romance",
    });

    saveFiltersStatus = 200;
    const after200FilterSave = await session.evaluate<{
      includeValue: string;
      excludeValue: string;
    }>(`(async () => {
      const form = document.querySelector('form[action="?/configureSourceFilters"]');
      const saveBtn = form.querySelector('button[value="save"]');
      window.__applySavedFilters(["cyberpunk", "space opera"], ["romance"]);
      saveBtn.click();
      for (let i = 0; i < 30 && saveBtn.getAttribute("aria-busy") === "true"; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));
      return {
        includeValue: form.querySelector('input[name="includeGenres"]').value,
        excludeValue: form.querySelector('input[name="excludeGenres"]').value,
      };
    })()`);

    expect(after200FilterSave).toEqual({
      includeValue: "cyberpunk, space opera",
      excludeValue: "romance",
    });

    // 2. Switch to Import -> OPML tab; verify file input stays populated on 503 and resets on 200 success
    importOpmlStatus = 503;
    const opmlUploadOutcome = await session.evaluate<{
      filesCountAfter503: number;
      filesCountAfter200: number;
      importSummaryVisible: boolean;
    }>(`(async () => {
      document.getElementById("sources-panel-tab-import").click();
      window.__flush();
      document.getElementById("import-mode-tab-opml").click();
      window.__flush();

      const form = document.querySelector('form[action="?/importOpml"]');
      const fileInput = form.querySelector('input[type="file"][name="file"]');
      const dt = new DataTransfer();
      dt.items.add(new File(['<opml version="2.0"><body/></opml>'], "feeds.opml", { type: "text/xml" }));
      fileInput.files = dt.files;
      fileInput.dispatchEvent(new Event("change", { bubbles: true }));

      const submitBtn = form.querySelector('button[type="submit"]');
      submitBtn.click();
      for (let i = 0; i < 30 && submitBtn.getAttribute("aria-busy") === "true"; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));
      const filesCountAfter503 = fileInput.files?.length ?? 0;

      return {
        filesCountAfter503,
        filesCountAfter200: -1,
        importSummaryVisible: false,
      };
    })()`);
    expect(opmlUploadOutcome.filesCountAfter503).toBe(1);

    importOpmlStatus = 200;
    const opmlSuccessOutcome = await session.evaluate<{
      filesCountAfter200: number;
      importSummaryText: string;
    }>(`(async () => {
      const form = document.querySelector('form[action="?/importOpml"]');
      const fileInput = form.querySelector('input[type="file"][name="file"]');
      const submitBtn = form.querySelector('button[type="submit"]');
      submitBtn.click();
      for (let i = 0; i < 30 && submitBtn.getAttribute("aria-busy") === "true"; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));
      return {
        filesCountAfter200: fileInput.files?.length ?? 0,
        importSummaryText: document.getElementById("import-mode-panel")?.textContent?.replace(/\\s+/g, " ") ?? "",
      };
    })()`);
    expect(opmlSuccessOutcome.filesCountAfter200).toBe(0);
    expect(opmlSuccessOutcome.importSummaryText).toContain("2 added");

    // 3. OPML export 503 renders inline alert without navigating to raw JSON, then clears on 200
    exportOpmlStatus = 503;
    const opmlExport503 = await session.evaluate<{
      pathname: string;
      inlineAlertText: string;
    }>(`(async () => {
      const exportLink = document.querySelector('a[href="/api/sources/opml"]');
      exportLink.click();
      for (let i = 0; i < 30 && !exportLink.parentElement?.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      return {
        pathname: window.location.pathname,
        inlineAlertText: exportLink.parentElement?.querySelector('[role="alert"]')?.textContent?.trim() ?? "",
      };
    })()`);

    expect(opmlExport503).toEqual({
      pathname: "/",
      inlineAlertText: "Bookward's recommendation engine is unavailable.",
    });

    exportOpmlStatus = 200;
    const opmlExport200AlertPresent = await session.evaluate<boolean>(`(async () => {
      const exportLink = document.querySelector('a[href="/api/sources/opml"]');
      exportLink.click();
      for (let i = 0; i < 30 && exportLink.parentElement?.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      return Boolean(exportLink.parentElement?.querySelector('[role="alert"]'));
    })()`);
    expect(opmlExport200AlertPresent).toBe(false);

    // 4. Non-CSV 413 error page renders reactive page.error?.message (OPML_LIMIT_MESSAGE) and Back to Sources link
    const opml413View = await session.evaluate<{
      heading: string;
      bodyText: string;
      actionHref: string | null;
      actionText: string;
    }>(`(() => {
      window.__mountError(413, ${JSON.stringify(OPML_LIMIT_MESSAGE)});
      const link = document.querySelector("#main-content .card a.btn");
      return {
        heading: document.querySelector("#main-content h1")?.textContent?.trim() ?? "",
        bodyText: document.querySelector("#main-content .card p")?.textContent?.trim() ?? "",
        actionHref: link?.getAttribute("href") ?? null,
        actionText: link?.textContent?.trim() ?? "",
      };
    })()`);

    expect(opml413View).toEqual({
      heading: "File too large",
      bodyText: OPML_LIMIT_MESSAGE,
      actionHref: "/?view=sources",
      actionText: "Back to Sources",
    });
  });
});
