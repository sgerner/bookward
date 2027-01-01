import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  OPEN_BOOK_DETAILS,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Custom fields per-profile loading, Settings retry/reload, and Reading History saved-view guard in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_custom_fields_entry.svelte.ts",
      files: {
        "src/routes/__virtual_custom_fields_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import ReaderPage from "./+page.svelte";
          import SettingsView from "../lib/components/reader/SettingsView.svelte";
          import ReadingHistoryPanel from "../lib/components/reader/ReadingHistoryPanel.svelte";

          type CustomFieldDef = {
            id: number;
            slug: string;
            label: string;
            field_type: "text" | "number" | "date" | "boolean" | "select";
            options: string[];
            position: number;
          };

          const makeBook = (
            id: number,
            title: string,
            author: string,
            status: string,
            score: number,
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
            tags: [],
            recommendation_run_id: null,
          });

          const makePageData = (
            initialView: "discover" | "saved" | "decisions" | "settings",
            profileId: string,
          ) => ({
            user: {
              id: 1,
              username: profileId,
              display_name: profileId,
              role: "admin",
              profile_id: profileId,
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-cf-1001",
            initialView,
            initialSettingsView: SettingsView,
            initialReadingHistoryPanel: ReadingHistoryPanel,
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
              makeBook(101, "Piranesi", "Susanna Clarke", "recommended", 95),
              makeBook(102, "Leviathan Wakes", "James S. A. Corey", "saved", 90),
            ],
            shortlistCount: 1,
            candidateCount: 2,
            acceptedCandidateCount: 2,
            decisions: [
              makeBook(201, "A Memory Called Empire", "Arkady Martine", "rejected", 92),
            ],
            decisions_has_more: false,
            decision_genres: ["Sci-Fi"],
            recommendation_genres: ["Sci-Fi"],
            recommendations_has_more: false,
            sources: [],
            history: [
              {
                id: 301,
                title: "Dune",
                author: "Frank Herbert",
                rating: 5,
                read_at: "2026-01-15",
                source: "manual",
                tags: [],
              },
            ],
            readCount: 1,
            priorDecisionCount: 1,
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
              saved_filter_presets: [],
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

          const defaultProfileDefinitions = (): Record<string, CustomFieldDef[]> => ({
            alice: [
              {
                id: 1,
                slug: "signed_copy",
                label: "Signed copy",
                field_type: "boolean",
                options: [],
                position: 0,
              },
            ],
            bob: [
              {
                id: 2,
                slug: "book_club",
                label: "Book club",
                field_type: "text",
                options: [],
                position: 0,
              },
            ],
            charlie: [
              {
                id: 3,
                slug: "gift_giver",
                label: "Gift giver",
                field_type: "text",
                options: [],
                position: 0,
              },
            ],
            empty: [],
          });

          const defaultProfileValues = (): Record<
            string,
            { candidates: Record<string, Record<string, string | boolean>>; reads: Record<string, Record<string, string | boolean>> }
          > => ({
            alice: {
              candidates: {
                "101": { signed_copy: true },
                "201": { signed_copy: true },
              },
              reads: {
                "301": { signed_copy: true },
              },
            },
            bob: {
              candidates: {
                "101": { book_club: "March 2026" },
                "201": { book_club: "April 2026" },
              },
              reads: {},
            },
            charlie: {
              candidates: {
                "101": { gift_giver: "Sam" },
              },
              reads: {},
            },
            empty: { candidates: {}, reads: {} },
          });

          let mounted: ReturnType<typeof mount> | null = null;
          let liveProps = $state<{ data: ReturnType<typeof makePageData> }>({
            data: makePageData("discover", "alice"),
          });
          const originalFetch = window.fetch.bind(window);
          let defsByProfile = defaultProfileDefinitions();
          let valuesByProfile = defaultProfileValues();
          let failNextCustomFieldsLoad = false;
          let failNextDelete = false;
          let deferredProfiles = new Set<string>();
          const deferredResolvers: Array<{ profile: string; url: string; resolve: () => void; aborted: boolean }> = [];
          let deferredMutationMethod: string | null = null;
          const deferredMutations: Array<{ profile: string; method: string; resolve: () => void }> = [];
          const requestLog: Array<{ url: string; method: string; profile: string; aborted: boolean }> = [];

          const readProfileHeader = (headers: HeadersInit | undefined): string => {
            if (!headers) return "";
            if (headers instanceof Headers) return headers.get("x-bookward-profile") ?? "";
            if (Array.isArray(headers)) {
              const pair = headers.find(([k]) => k.toLowerCase() === "x-bookward-profile");
              return pair ? pair[1] : "";
            }
            const record = headers as Record<string, string>;
            return record["x-bookward-profile"] ?? record["X-Bookward-Profile"] ?? "";
          };

          const installFetchStub = () => {
            window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
              const url = typeof input === "string" ? input : input.toString();
              const method = (init?.method ?? "GET").toUpperCase();
              const profile = readProfileHeader(init?.headers);
              const entry = { url, method, profile, aborted: Boolean(init?.signal?.aborted) };
              if (url.startsWith("/api/custom-fields")) {
                requestLog.push(entry);
              }

              if (
                (url === "/api/custom-fields" || url === "/api/custom-fields?include_values=1") &&
                method === "GET"
              ) {
                if (deferredProfiles.has(profile)) {
                  await new Promise<void>((resolve) => {
                    const record = { profile, url, resolve, aborted: false };
                    deferredResolvers.push(record);
                    init?.signal?.addEventListener("abort", () => {
                      record.aborted = true;
                      entry.aborted = true;
                    });
                  });
                }
                if (failNextCustomFieldsLoad) {
                  failNextCustomFieldsLoad = false;
                  return new Response(
                    JSON.stringify({ detail: "Custom fields service unavailable." }),
                    { status: 503, headers: { "content-type": "application/json" } },
                  );
                }
                const definitions = defsByProfile[profile] ?? [];
                const values = valuesByProfile[profile] ?? { candidates: {}, reads: {} };
                return new Response(
                  JSON.stringify(
                    url.includes("include_values=1")
                      ? { definitions, values, max_definitions: 20 }
                      : { definitions, max_definitions: 20 },
                  ),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }

              const bookValuesMatch = url.match(/^\\/api\\/custom-fields\\/books\\/(candidate|read)\\/(\\d+)$/);
              if (bookValuesMatch && method === "GET") {
                const [, kind, id] = bookValuesMatch;
                const bucket = kind === "candidate" ? "candidates" : "reads";
                const values = valuesByProfile[profile]?.[bucket]?.[id] ?? {};
                return new Response(JSON.stringify({ values }), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              }

              if (url.startsWith("/api/custom-fields") && method !== "GET") {
                if (deferredMutationMethod === method) {
                  deferredMutationMethod = null;
                  await new Promise<void>((resolve) => {
                    deferredMutations.push({ profile, method, resolve });
                  });
                }
                const requestBody =
                  typeof init?.body === "string"
                    ? JSON.parse(init.body) as Record<string, unknown>
                    : {};
                if (url === "/api/custom-fields" && method === "POST") {
                  const definitions = defsByProfile[profile] ?? [];
                  const maxId = Object.values(defsByProfile)
                    .flat()
                    .reduce((max, definition) => Math.max(max, definition.id), 0);
                  const label = String(requestBody.label ?? "");
                  const created = {
                    id: maxId + 1,
                    slug: label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, ""),
                    label,
                    field_type: String(requestBody.field_type ?? "text") as CustomFieldDef["field_type"],
                    options: Array.isArray(requestBody.options) ? requestBody.options.map(String) : [],
                    position: definitions.length,
                  };
                  defsByProfile[profile] = [...definitions, created];
                  return new Response(JSON.stringify(created), {
                    status: 200,
                    headers: { "content-type": "application/json" },
                  });
                }

                const updateMatch = url.match(/^\\/api\\/custom-fields\\/(\\d+)$/);
                if (updateMatch && method === "PUT") {
                  const id = Number(updateMatch[1]);
                  const definitions = defsByProfile[profile] ?? [];
                  const updated = definitions.find((definition) => definition.id === id);
                  if (updated && typeof requestBody.label === "string") {
                    updated.label = requestBody.label;
                    if (Array.isArray(requestBody.options)) {
                      updated.options = requestBody.options.map(String);
                    }
                  }
                  return new Response(JSON.stringify(updated ?? {}), {
                    status: 200,
                    headers: { "content-type": "application/json" },
                  });
                }
              }

              const deleteMatch = url.match(/^\\/api\\/custom-fields\\/(\\d+)$/);
              if (deleteMatch && method === "DELETE") {
                if (failNextDelete) {
                  failNextDelete = false;
                  return new Response(
                    JSON.stringify({ detail: "Delete failed on server." }),
                    { status: 500, headers: { "content-type": "application/json" } },
                  );
                }
                const id = Number(deleteMatch[1]);
                defsByProfile[profile] = (defsByProfile[profile] ?? []).filter((d) => d.id !== id);
                return new Response(JSON.stringify({ deleted: true }), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              }

              if (url.startsWith("/api/recommendations") && method === "GET") {
                return new Response(
                  JSON.stringify({
                    items: [
                      makeBook(201, "A Memory Called Empire", "Arkady Martine", "rejected", 92),
                    ],
                    has_more: false,
                    genres: ["Sci-Fi"],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }

              if (
                url.startsWith("/api/lists") ||
                url.startsWith("/api/relationships") ||
                url.startsWith("/api/tags") ||
                url.startsWith("/api/backups") ||
                url.startsWith("/api/catalog-quality") ||
                url.startsWith("/api/digest") ||
                url.startsWith("/api/metadata-taxonomy") ||
                url.startsWith("/api/reading-history") ||
                url.startsWith("/api/reads")
              ) {
                return new Response(
                  JSON.stringify({
                    lists: [],
                    relationships: [],
                    tags: [],
                    values: [],
                    items: [],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }

              return originalFetch(input, init);
            };
          };

          const mountReader = async (
            initialView: "discover" | "saved" | "decisions" | "settings",
            profileId = "alice",
            options?: { failLoad?: boolean; query?: string },
          ) => {
            if (mounted) {
              unmount(mounted);
              mounted = null;
            }
            defsByProfile = defaultProfileDefinitions();
            valuesByProfile = defaultProfileValues();
            failNextCustomFieldsLoad = Boolean(options?.failLoad);
            failNextDelete = false;
            deferredMutationMethod = null;
            deferredMutations.length = 0;
            deferredProfiles = new Set();
            deferredResolvers.length = 0;
            requestLog.length = 0;
            installFetchStub();

            const target = document.getElementById("app")!;
            target.innerHTML = "";
            const url = options?.query
              ? "/?view=" + initialView + "&" + options.query
              : "/?view=" + initialView;
            await goto(url);
            liveProps.data = makePageData(initialView, profileId);
            mounted = mount(ReaderPage, {
              target,
              props: liveProps as never,
            });
            flushSync();
          };

          Object.assign(window, {
            __cfHarness: {
              mountReader,
              goTo: async (url: string) => {
                await goto(url);
                flushSync();
              },
              switchProfile: (nextProfileId: string) => {
                liveProps.data = {
                  ...liveProps.data,
                  user: {
                    ...liveProps.data.user,
                    username: nextProfileId,
                    display_name: nextProfileId,
                    profile_id: nextProfileId,
                  },
                };
                flushSync();
              },
              setDeferredProfile: (profile: string, deferred: boolean) => {
                if (deferred) deferredProfiles.add(profile);
                else deferredProfiles.delete(profile);
              },
              flushDeferred: (profile: string) => {
                const matching = deferredResolvers.filter((r) => r.profile === profile);
                const abortedCount = matching.filter((r) => r.aborted).length;
                for (const item of matching) item.resolve();
                return { count: matching.length, abortedCount };
              },
              setFailNextDelete: (value: boolean) => {
                failNextDelete = value;
              },
              deferNextMutation: (method: string) => {
                deferredMutationMethod = method.toUpperCase();
              },
              flushDeferredMutation: (profile: string, method: string) => {
                const normalizedMethod = method.toUpperCase();
                const matching = deferredMutations.filter(
                  (item) => item.profile === profile && item.method === normalizedMethod,
                );
                for (let index = deferredMutations.length - 1; index >= 0; index -= 1) {
                  if (
                    deferredMutations[index].profile === profile &&
                    deferredMutations[index].method === normalizedMethod
                  ) {
                    deferredMutations.splice(index, 1);
                  }
                }
                for (const item of matching) item.resolve();
                return matching.length;
              },
              getDeferredMutationCount: (profile: string, method: string) =>
                deferredMutations.filter(
                  (item) => item.profile === profile && item.method === method.toUpperCase(),
                ).length,
              getRequestLog: () => requestLog.map((item) => ({ ...item })),
            },
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("loads custom fields on Discover and non-read Decisions and isolates Book Details across profile switches", async () => {
    const result = await session.evaluate<{
      discoverHasSection: boolean;
      discoverHasSignedCopy: boolean;
      decisionsHasSection: boolean;
      decisionsHasSignedCopy: boolean;
      charlieAborted: number;
      bobHasSection: boolean;
      bobHasBookClub: boolean;
      bobHasSignedCopy: boolean;
      bobHasGiftGiver: boolean;
      bobBookClubValue: string;
      emptyHasSection: boolean;
    }>(`(async () => {
      ${OPEN_BOOK_DETAILS}
      await window.__cfHarness.mountReader("discover", "alice");
      await new Promise((r) => setTimeout(r, 60));

      await openDetails(101);
      await new Promise((r) => setTimeout(r, 60));
      const discoverSection = document.querySelector('[data-book-custom-fields-section="candidate-101"]');
      const discoverHasSection = Boolean(discoverSection);
      const discoverHasSignedCopy = Boolean(discoverSection?.textContent?.includes("Signed copy"));
      document.querySelector('[data-book-details-close]')?.click();

      // Switch to non-read Decisions (rejected) and verify BookDetailsModal renders custom fields
      await window.__cfHarness.goTo("/?view=decisions&filter=rejected");
      await new Promise((r) => setTimeout(r, 60));
      await openDetails(201);
      await new Promise((r) => setTimeout(r, 60));
      const decisionsSection = document.querySelector('[data-book-custom-fields-section="candidate-201"]');
      const decisionsHasSection = Boolean(decisionsSection);
      const decisionsHasSignedCopy = Boolean(decisionsSection?.textContent?.includes("Signed copy"));
      document.querySelector('[data-book-details-close]')?.click();

      // Return to Discover and test rapid profile switch: alice -> charlie (deferred) -> bob
      await window.__cfHarness.goTo("/?view=discover");
      await new Promise((r) => setTimeout(r, 40));
      window.__cfHarness.setDeferredProfile("charlie", true);
      window.__cfHarness.switchProfile("charlie");
      await new Promise((r) => setTimeout(r, 20));
      window.__cfHarness.switchProfile("bob");
      await new Promise((r) => setTimeout(r, 60));

      // Resolve slow charlie request after bob has already loaded
      const flushed = window.__cfHarness.flushDeferred("charlie");
      await new Promise((r) => setTimeout(r, 40));

      await openDetails(101);
      await new Promise((r) => setTimeout(r, 60));
      const bobSection = document.querySelector('[data-book-custom-fields-section="candidate-101"]');
      const bobHasSection = Boolean(bobSection);
      const bobHasBookClub = Boolean(bobSection?.textContent?.includes("Book club"));
      const bobHasSignedCopy = Boolean(bobSection?.textContent?.includes("Signed copy"));
      const bobHasGiftGiver = Boolean(bobSection?.textContent?.includes("Gift giver"));
      const bobInput = bobSection?.querySelector('[data-custom-field-input="book_club"]');
      const bobBookClubValue = bobInput instanceof HTMLInputElement ? bobInput.value : "";

      // Switch to a profile with no custom fields while on Discover
      window.__cfHarness.switchProfile("empty");
      await new Promise((r) => setTimeout(r, 60));
      const emptyHasSection = Boolean(
        document.querySelector('[data-book-custom-fields-section="candidate-101"]'),
      );
      document.querySelector('[data-book-details-close]')?.click();

      return {
        discoverHasSection,
        discoverHasSignedCopy,
        decisionsHasSection,
        decisionsHasSignedCopy,
        charlieAborted: flushed.abortedCount,
        bobHasSection,
        bobHasBookClub,
        bobHasSignedCopy,
        bobHasGiftGiver,
        bobBookClubValue,
        emptyHasSection,
      };
    })()`);

    expect(result.discoverHasSection).toBe(true);
    expect(result.discoverHasSignedCopy).toBe(true);
    expect(result.decisionsHasSection).toBe(true);
    expect(result.decisionsHasSignedCopy).toBe(true);
    expect(result.charlieAborted).toBeGreaterThanOrEqual(1);
    expect(result.bobHasSection).toBe(true);
    expect(result.bobHasBookClub).toBe(true);
    expect(result.bobHasSignedCopy).toBe(false);
    expect(result.bobHasGiftGiver).toBe(false);
    expect(result.bobBookClubValue).toBe("March 2026");
    expect(result.emptyHasSection).toBe(false);
  });

  it("shows Try again on Settings load failure, preserves definitions on mutation failure, and reloads on profile switch", async () => {
    const result = await session.evaluate<{
      loadErrorText: string;
      hasRetryButton: boolean;
      hasEmptyStateDuringLoadError: boolean;
      afterRetryHasSignedCopy: boolean;
      afterRetryHasLoadError: boolean;
      mutationErrorText: string;
      listStillVisibleOnMutationError: boolean;
      charlieAborted: number;
      afterSwitchItems: string[];
      editFormClearedOnSwitch: boolean;
      errorClearedOnSwitch: boolean;
    }>(`(async () => {
      await window.__cfHarness.mountReader("settings", "alice", {
        failLoad: true,
        query: "tab=library",
      });
      await new Promise((r) => setTimeout(r, 60));

      const loadErrorEl = document.querySelector('[data-custom-fields-load-error]');
      const loadErrorText = loadErrorEl?.textContent?.trim() ?? "";
      const retryBtn = document.querySelector('[data-custom-fields-retry]');
      const hasRetryButton = Boolean(retryBtn);
      const hasEmptyStateDuringLoadError = Boolean(
        document.querySelector('[data-custom-fields-empty]'),
      );

      // Click Try again and verify recovery
      retryBtn?.click();
      await new Promise((r) => setTimeout(r, 60));
      const afterRetryHasSignedCopy = Boolean(
        document.querySelector('[data-custom-field-item="signed_copy"]'),
      );
      const afterRetryHasLoadError = Boolean(
        document.querySelector('[data-custom-fields-load-error]'),
      );

      // Trigger a delete mutation error and confirm loaded definitions stay visible
      window.__cfHarness.setFailNextDelete(true);
      document.querySelector('[data-custom-field-delete="1"]')?.click();
      await new Promise((r) => setTimeout(r, 20));
      document.querySelector('[data-custom-field-confirm-delete="1"]')?.click();
      await new Promise((r) => setTimeout(r, 60));

      const mutationErrorText =
        document.querySelector('[data-custom-fields-error]')?.textContent?.trim() ?? "";
      const listStillVisibleOnMutationError = Boolean(
        document.querySelector('[data-custom-field-item="signed_copy"]'),
      );

      // Open edit form, then rapidly switch alice -> charlie (deferred) -> bob
      document.querySelector('[data-custom-field-edit="1"]')?.click();
      await new Promise((r) => setTimeout(r, 20));
      window.__cfHarness.setDeferredProfile("charlie", true);
      window.__cfHarness.switchProfile("charlie");
      await new Promise((r) => setTimeout(r, 20));
      window.__cfHarness.switchProfile("bob");
      await new Promise((r) => setTimeout(r, 60));
      const flushed = window.__cfHarness.flushDeferred("charlie");
      await new Promise((r) => setTimeout(r, 40));

      const afterSwitchItems = Array.from(
        document.querySelectorAll('[data-custom-field-item]'),
      ).map((el) => el.getAttribute('data-custom-field-item') ?? "");
      const editFormClearedOnSwitch = !document.querySelector('[data-custom-field-save-edit]');
      const errorClearedOnSwitch = !document.querySelector('[data-custom-fields-error]');

      return {
        loadErrorText,
        hasRetryButton,
        hasEmptyStateDuringLoadError,
        afterRetryHasSignedCopy,
        afterRetryHasLoadError,
        mutationErrorText,
        listStillVisibleOnMutationError,
        charlieAborted: flushed.abortedCount,
        afterSwitchItems,
        editFormClearedOnSwitch,
        errorClearedOnSwitch,
      };
    })()`);

    expect(result.loadErrorText).toContain("Custom fields service unavailable.");
    expect(result.hasRetryButton).toBe(true);
    expect(result.hasEmptyStateDuringLoadError).toBe(false);
    expect(result.afterRetryHasSignedCopy).toBe(true);
    expect(result.afterRetryHasLoadError).toBe(false);
    expect(result.mutationErrorText).toContain("Delete failed on server.");
    expect(result.listStillVisibleOnMutationError).toBe(true);
    expect(result.charlieAborted).toBeGreaterThanOrEqual(1);
    expect(result.afterSwitchItems).toEqual(["book_club"]);
    expect(result.editFormClearedOnSwitch).toBe(true);
    expect(result.errorClearedOnSwitch).toBe(true);
  });

  it("ignores deferred create, update, and delete responses after switching profiles", async () => {
    const result = await session.evaluate<{
      pendingResetAfterCreateSwitch: boolean;
      newerCreateStillPending: boolean;
      staleCreateIgnored: boolean;
      staleUpdateIgnored: boolean;
      pendingResetAfterDeleteSwitch: boolean;
      staleDeleteIgnored: boolean;
    }>(`(async () => {
      const waitFor = async (fn, timeoutMs = 4000) => {
        const startedAt = Date.now();
        while (Date.now() - startedAt < timeoutMs) {
          if (fn()) return;
          await new Promise((resolve) => setTimeout(resolve, 20));
        }
        throw new Error("Timed out waiting for condition");
      };
      const setInput = (input, value) => {
        input.value = value;
        input.dispatchEvent(new Event("input", { bubbles: true }));
      };

      await window.__cfHarness.mountReader("settings", "alice", {
        query: "tab=library",
      });
      await waitFor(() => document.querySelector('[data-custom-field-item="signed_copy"]'));

      window.__cfHarness.deferNextMutation("POST");
      setInput(document.querySelector("#new-custom-field-label"), "Late Alice create");
      document.querySelector('[data-custom-field-create-submit]').click();
      await waitFor(() => window.__cfHarness.getDeferredMutationCount("alice", "POST") === 1);

      window.__cfHarness.switchProfile("bob");
      await waitFor(() => document.querySelector('[data-custom-field-item="book_club"]'));
      const pendingResetAfterCreateSwitch =
        document.querySelector('[data-custom-field-create-submit]')?.getAttribute("aria-busy") === "false";

      window.__cfHarness.deferNextMutation("POST");
      setInput(document.querySelector("#new-custom-field-label"), "Bob field");
      document.querySelector('[data-custom-field-create-submit]').click();
      await waitFor(() => window.__cfHarness.getDeferredMutationCount("bob", "POST") === 1);

      window.__cfHarness.flushDeferredMutation("alice", "POST");
      await new Promise((resolve) => setTimeout(resolve, 30));
      const newerCreateStillPending =
        document.querySelector('[data-custom-field-create-submit]')?.getAttribute("aria-busy") === "true";
      window.__cfHarness.flushDeferredMutation("bob", "POST");
      await waitFor(() => document.querySelector('[data-custom-field-item="bob_field"]'));
      const staleCreateIgnored =
        !document.body.textContent?.includes("Late Alice create") &&
        document.querySelector('[data-custom-field-item="book_club"]')?.textContent?.includes("Book club");

      window.__cfHarness.switchProfile("alice");
      await waitFor(() => document.querySelector('[data-custom-field-item="signed_copy"]'));
      document.querySelector('[data-custom-field-edit="1"]').click();
      await waitFor(() => document.querySelector("#edit-custom-field-label-1"));
      window.__cfHarness.deferNextMutation("PUT");
      setInput(document.querySelector("#edit-custom-field-label-1"), "Late Alice update");
      document.querySelector('[data-custom-field-save-edit="1"]').click();
      await waitFor(() => window.__cfHarness.getDeferredMutationCount("alice", "PUT") === 1);
      window.__cfHarness.switchProfile("bob");
      await waitFor(() => document.querySelector('[data-custom-field-item="book_club"]'));
      window.__cfHarness.flushDeferredMutation("alice", "PUT");
      await new Promise((resolve) => setTimeout(resolve, 30));
      const staleUpdateIgnored =
        document.querySelector('[data-custom-field-item="book_club"]')?.textContent?.includes("Book club") &&
        !document.body.textContent?.includes("Updated custom field ");

      document.querySelector('[data-custom-field-delete="2"]').click();
      await waitFor(() => document.querySelector('[data-custom-field-confirm-delete="2"]'));
      window.__cfHarness.deferNextMutation("DELETE");
      document.querySelector('[data-custom-field-confirm-delete="2"]').click();
      await waitFor(() => window.__cfHarness.getDeferredMutationCount("bob", "DELETE") === 1);
      window.__cfHarness.switchProfile("charlie");
      await waitFor(() => document.querySelector('[data-custom-field-item="gift_giver"]'));
      const pendingResetAfterDeleteSwitch =
        document.querySelector('[data-custom-field-create-submit]')?.getAttribute("aria-busy") === "false";
      window.__cfHarness.flushDeferredMutation("bob", "DELETE");
      await new Promise((resolve) => setTimeout(resolve, 30));
      const staleDeleteIgnored =
        document.querySelector('[data-custom-field-item="gift_giver"]')?.textContent?.includes("Gift giver") &&
        !document.body.textContent?.includes("Deleted custom field ");

      return {
        pendingResetAfterCreateSwitch,
        newerCreateStillPending,
        staleCreateIgnored,
        staleUpdateIgnored,
        pendingResetAfterDeleteSwitch,
        staleDeleteIgnored,
      };
    })()`);

    expect(result.pendingResetAfterCreateSwitch).toBe(true);
    expect(result.newerCreateStillPending).toBe(true);
    expect(result.staleCreateIgnored).toBe(true);
    expect(result.staleUpdateIgnored).toBe(true);
    expect(result.pendingResetAfterDeleteSwitch).toBe(true);
    expect(result.staleDeleteIgnored).toBe(true);
  });

  it("keeps open edits and the Shortlist filter when the same profile's data reloads", async () => {
    const result = await session.evaluate<{
      editedLabel: string;
      filterField: string;
      filterValue: string;
      filterFieldAfterSwitch: string;
    }>(`(async () => {
      const waitFor = async (fn, timeoutMs = 4000) => {
        const startedAt = Date.now();
        while (Date.now() - startedAt < timeoutMs) {
          const found = fn();
          if (found) return found;
          await new Promise((resolve) => setTimeout(resolve, 20));
        }
        throw new Error("Timed out waiting for condition");
      };
      const pick = (select, value) => {
        select.value = value;
        select.dispatchEvent(new Event("change", { bubbles: true }));
      };
      const fieldSelector = '[data-custom-field-filter-select="shortlist"]';
      const valueSelector = '[data-custom-field-filter-value="shortlist"]';

      await window.__cfHarness.mountReader("settings", "alice", { query: "tab=library" });
      (await waitFor(() => document.querySelector('[data-custom-field-edit="1"]'))).click();
      const label = await waitFor(() => document.querySelector("#edit-custom-field-label-1"));
      label.value = "Unsaved label";
      label.dispatchEvent(new Event("input", { bubbles: true }));
      window.__cfHarness.switchProfile("alice");
      await new Promise((resolve) => setTimeout(resolve, 60));
      const editedLabel = document.querySelector("#edit-custom-field-label-1")?.value ?? "";

      await window.__cfHarness.mountReader("saved", "alice");
      pick(await waitFor(() => document.querySelector(fieldSelector)), "signed_copy");
      pick(await waitFor(() => document.querySelector(valueSelector)), "true");
      await new Promise((resolve) => setTimeout(resolve, 20));
      window.__cfHarness.switchProfile("alice");
      await new Promise((resolve) => setTimeout(resolve, 60));
      const filterField = document.querySelector(fieldSelector)?.value ?? "";
      const filterValue = document.querySelector(valueSelector)?.value ?? "";

      window.__cfHarness.switchProfile("bob");
      await waitFor(() => document.querySelector(fieldSelector + ' option[value="book_club"]'));
      const filterFieldAfterSwitch = document.querySelector(fieldSelector).value;

      return { editedLabel, filterField, filterValue, filterFieldAfterSwitch };
    })()`);

    expect(result).toEqual({
      editedLabel: "Unsaved label",
      filterField: "signed_copy",
      filterValue: "true",
      filterFieldAfterSwitch: "",
    });
  });

  it("omits deleted custom field slugs from saved Reading History view payloads", async () => {
    const result = await session.evaluate<{
      beforeDeleteCustomField: unknown;
      afterDeleteCustomField: unknown;
    }>(`(async () => {
      await window.__cfHarness.mountReader("decisions", "alice", {
        query: "filter=read",
      });
      await new Promise((r) => setTimeout(r, 80));

      // Open filters panel in Reading History
      const filtersToggle = document.querySelector('[aria-controls="reading-history-more-filters"]');
      if (filtersToggle && filtersToggle.getAttribute("aria-expanded") !== "true") {
        filtersToggle.click();
        await new Promise((r) => setTimeout(r, 40));
      }

      // Select signed_copy = true
      const fieldSelect = document.querySelector('[data-custom-field-filter-select="history"]');
      if (fieldSelect instanceof HTMLSelectElement) {
        fieldSelect.value = "signed_copy";
        fieldSelect.dispatchEvent(new Event("change", { bubbles: true }));
      }
      await new Promise((r) => setTimeout(r, 30));

      const valueSelect = document.querySelector('[data-custom-field-filter-value="history"]');
      if (valueSelect instanceof HTMLSelectElement) {
        valueSelect.value = "true";
        valueSelect.dispatchEvent(new Event("change", { bubbles: true }));
      }
      await new Promise((r) => setTimeout(r, 30));

      // Open Saved views and Save current view form to inspect serialized filters
      const savedViewsToggle = document.querySelector('[data-reading-history-saved-views-toggle]');
      if (savedViewsToggle && savedViewsToggle.getAttribute("aria-expanded") !== "true") {
        savedViewsToggle.click();
        await new Promise((r) => setTimeout(r, 40));
      }
      document.querySelector('[data-open-save-view-btn]')?.click();
      await new Promise((r) => setTimeout(r, 30));

      const beforeInput = document.querySelector('#reading-history-saved-views input[name="filters"]');
      const beforePayload = beforeInput instanceof HTMLInputElement ? JSON.parse(beforeInput.value) : null;

      // Navigate to Settings -> Library and delete signed_copy
      await window.__cfHarness.goTo("/?view=settings&tab=library");
      await new Promise((r) => setTimeout(r, 80));
      document.querySelector('[data-custom-field-delete="1"]')?.click();
      await new Promise((r) => setTimeout(r, 20));
      document.querySelector('[data-custom-field-confirm-delete="1"]')?.click();
      await new Promise((r) => setTimeout(r, 80));

      // Return to Reading History and inspect the serialized saved-view filters payload
      await window.__cfHarness.goTo("/?view=decisions&filter=read");
      await new Promise((r) => setTimeout(r, 80));

      const savedViewsToggleAfter = document.querySelector('[data-reading-history-saved-views-toggle]');
      if (savedViewsToggleAfter && savedViewsToggleAfter.getAttribute("aria-expanded") !== "true") {
        savedViewsToggleAfter.click();
        await new Promise((r) => setTimeout(r, 40));
      }
      const openSaveBtnAfter = document.querySelector('[data-open-save-view-btn]');
      if (openSaveBtnAfter) {
        openSaveBtnAfter.click();
        await new Promise((r) => setTimeout(r, 30));
      }

      const afterInput = document.querySelector('#reading-history-saved-views input[name="filters"]');
      const afterPayload = afterInput instanceof HTMLInputElement ? JSON.parse(afterInput.value) : null;

      return {
        beforeDeleteCustomField: beforePayload?.custom_field ?? null,
        afterDeleteCustomField: afterPayload?.custom_field ?? null,
      };
    })()`);

    expect(result.beforeDeleteCustomField).toEqual({
      field: "signed_copy",
      operator: "eq",
      value: "true",
    });
    expect(result.afterDeleteCustomField).toBeNull();
  });
});
