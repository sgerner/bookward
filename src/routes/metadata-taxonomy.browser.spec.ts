import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  OPEN_BOOK_DETAILS,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("SettingsView Metadata Taxonomy Manager in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_metadata_taxonomy_entry.ts",
      files: {
        "src/routes/__virtual_TaxonomyHost.svelte": `
          <script lang="ts">
            import SettingsView from "../lib/components/reader/SettingsView.svelte";
            import type { MetadataTaxonomyRenameResult } from "../lib/metadata-taxonomy.js";

            let restoreFenced = $state(false);
            let sessionKey = $state({});
            const mutatedResults: MetadataTaxonomyRenameResult[] = [];
            const announcedSuccesses: string[] = [];

            const mockData = {
              user: {
                id: 1,
                username: "reader",
                display_name: "Reader",
                role: "admin",
                profile_id: "profile-taxonomy-1",
                must_change_password: false,
                auth_methods: ["password"],
              },
              books: [],
              decisions: [],
              history: [],
              sources: [],
              readCount: 3,
              shortlistCount: 1,
              candidateCount: 2,
              acceptedCandidateCount: 2,
              priorDecisionCount: 0,
              preparation: { active: false, scanning: false, scoring: false },
              profile: {
                read_count: 3,
                embedding_backend: "fastembed",
                embedding_model: "",
                muted_series: [],
                muted_genres: [],
                muted_authors: [],
                followed_authors: [],
                saved_filter_presets: [],
                content_warnings: [],
                content_warning_mode: "flag",
                external_link_templates: [],
                api_tokens: [],
                digest: {
                  enabled: false,
                  channels: "",
                  day: 1,
                  time: "09:00",
                  timezone: "UTC",
                  minimum_score: 80,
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
              },
              catalog_quality: {
                statuses: [{ quality_status: "accepted", count: 2 }],
                identifiers: { total: 2, with_isbn13: 2, with_catalog_match: 2 },
                flags: {},
                version: "v1",
                audit: {
                  status: "idle",
                  active: false,
                  mode: "incremental",
                  last_mode: "incremental",
                  batch_size: 50,
                  subbatch_size: 10,
                  remaining: 0,
                  progress: 1,
                  started_at: null,
                  completed_at: null,
                  job_id: null,
                  last_error: null,
                  can_retry: false,
                },
              },
              backupStatus: {
                enabled: false,
                interval_hours: 24,
                retention_count: 7,
                recovery_hold: false,
                recovery_hold_at: null,
                last_success_at: null,
                last_error: null,
                next_backup_at: null,
                evidence_rotation_enabled: false,
                retention_enabled: true,
                backups: [],
              },
            };

            (window as unknown as Record<string, unknown>).__setRestoreFenced = (value: boolean) => {
              restoreFenced = value;
            };
            (window as unknown as Record<string, unknown>).__getMutatedResults = () => mutatedResults;
            (window as unknown as Record<string, unknown>).__getAnnouncedSuccesses = () => announcedSuccesses;
          </script>

          <SettingsView
            data={mockData as never}
            profile={mockData.profile as never}
            history={[]}
            backupStatus={mockData.backupStatus as never}
            catalogQuality={mockData.catalog_quality as never}
            hasLoadedCatalogQuality={true}
            historyHydrated={true}
            activeView="settings"
            activeTab="library"
            {sessionKey}
            readingHistoryCacheKey={{}}
            profileHeaders={{}}
            librarrUrl=""
            librarrConnected={false}
            configuredLibrarrMediaType="ebook"
            optimisticLibrarr={() => {}}
            revealedApiToken={null}
            setPending={() => () => {}}
            isPending={() => false}
            go={() => {}}
            announceActionSuccess={(msg) => announcedSuccesses.push(msg)}
            announceActionError={() => {}}
            onMetadataTaxonomyMutated={(res) => mutatedResults.push(res)}
            onCatalogAuditCompleted={() => {}}
            {restoreFenced}
            motionDuration={() => 0}
            motionDelay={() => 0}
          />
        `,
        "src/routes/__virtual_metadata_taxonomy_entry.ts": `
          import { flushSync, mount } from "svelte";
          import TaxonomyHost from "./__virtual_TaxonomyHost.svelte";

          const taxonomyStore: Record<string, Array<Record<string, unknown>>> = {
            publisher: [
              { value: "Tor Books", read_count: 4, candidate_count: 2, shortlist_count: 1, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 6, total_count: 6 },
              { value: "Tor", read_count: 2, candidate_count: 1, shortlist_count: 1, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 3, total_count: 3 },
              { value: "Orbit", read_count: 1, candidate_count: 0, shortlist_count: 0, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 1, total_count: 1 },
            ],
            narrator: [
              { value: "Michael Krammer", read_count: 2, candidate_count: 0, shortlist_count: 0, copy_count: 0, completion_count: 1, entity_note_count: 1, held_series_count: 0, preset_count: 0, book_count: 2, total_count: 4 },
              { value: "Michael Kramer", read_count: 5, candidate_count: 1, shortlist_count: 1, copy_count: 0, completion_count: 2, entity_note_count: 1, held_series_count: 0, preset_count: 0, book_count: 6, total_count: 9 },
            ],
            series: [
              { value: "Stormlight", read_count: 0, candidate_count: 1, shortlist_count: 1, copy_count: 0, completion_count: 0, entity_note_count: 1, held_series_count: 1, preset_count: 0, book_count: 1, total_count: 3 },
            ],
            imprint: [],
            translator: [],
            acquisition_source: [],
          };

          const renameCalls: Array<{ field: string; from_value: string; to_value: string }> = [];
          (window as unknown as Record<string, unknown>).__renameCalls = renameCalls;

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/tags")) {
              return new Response(JSON.stringify({ tags: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/taxonomy/rename") && init?.method === "POST") {
              const body = JSON.parse(typeof init.body === "string" ? init.body : "{}") as {
                field: string;
                from_value: string;
                to_value: string;
              };
              renameCalls.push(body);
              if (body.field === "publisher" && body.from_value === "Tor" && body.to_value === "Tor Books") {
                taxonomyStore.publisher = [
                  { value: "Tor Books", read_count: 6, candidate_count: 3, shortlist_count: 2, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 9, total_count: 9 },
                  { value: "Orbit", read_count: 1, candidate_count: 0, shortlist_count: 0, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 1, total_count: 1 },
                ];
                return new Response(
                  JSON.stringify({
                    field: "publisher",
                    from_value: "Tor",
                    to_value: "Tor Books",
                    merged: true,
                    updated_reads: 2,
                    updated_candidates: 1,
                    updated_shortlist: 1,
                    updated_copies: 0,
                    updated_completions: 0,
                    updated_entity_notes: 0,
                    updated_held_series: 0,
                    updated_presets: 0,
                    total_updated: 3,
                    values: taxonomyStore.publisher,
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              return new Response(JSON.stringify({ message: "Unexpected rename" }), {
                status: 400,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/taxonomy")) {
              const parsedUrl = new URL(url, window.location.origin);
              const field = parsedUrl.searchParams.get("field") ?? "publisher";
              return new Response(
                JSON.stringify({
                  field,
                  max_length: field === "series" || field === "acquisition_source" ? 120 : 300,
                  values: taxonomyStore[field] ?? [],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return new Response(JSON.stringify({}), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          const root = document.createElement("div");
          document.body.appendChild(root);
          mount(TaxonomyHost, { target: root });
          flushSync();
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1024, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("supports category switching, filtering, sorting, merge warnings, and rename updates", async () => {
    const result = await session.evaluate<{
      initialOrder: (string | null)[];
      alphaOrder: (string | null)[];
      filteredRows: (string | null)[];
      sameNameError: string;
      mergeNotice: string;
      postMergeRows: (string | null)[];
      postMergeStatus: string;
      mutatedCount: number;
      narratorRows: (string | null)[];
      disabledWhenFenced: boolean;
    }>(`(async () => {
      const waitFor = async (predicate, timeoutMs = 4000) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 25));
        }
        throw new Error("Timed out waiting for condition");
      };

      const rowNames = () =>
        Array.from(document.querySelectorAll("[data-taxonomy-row]")).map((el) =>
          el.getAttribute("data-taxonomy-row"),
        );

      // 1. Wait for initial Publishers load
      await waitFor(() => document.querySelectorAll("[data-taxonomy-row]").length === 3);
      const initialOrder = rowNames();

      // 2. Sort alphabetically
      const select = document.getElementById("settings-metadata-taxonomy-sort");
      select.value = "alphabetical";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      await waitFor(() => rowNames()[0] === "Orbit");
      const alphaOrder = rowNames();

      // 3. Filter by search query
      const filterInput = document.getElementById("settings-metadata-taxonomy-filter");
      filterInput.value = "tor";
      filterInput.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => rowNames().length === 2);
      const filteredRows = rowNames();

      // 4. Open inline rename editor for "Tor"
      document.querySelector('[data-rename-taxonomy-value="Tor"]').click();
      await waitFor(() => Boolean(document.getElementById("metadata-taxonomy-rename-input")));

      // Submitting unchanged name shows inline validation error
      document.querySelector('[data-submit-rename-taxonomy="Tor"]').click();
      await waitFor(() =>
        Boolean(document.querySelector("#metadata-taxonomy-settings [role='alert']")),
      );
      const sameNameError =
        document.querySelector("#metadata-taxonomy-settings [role='alert']")?.textContent?.trim() ?? "";

      // Typing "Tor Books" shows merge warning banner with exact counts
      const renameInput = document.getElementById("metadata-taxonomy-rename-input");
      renameInput.value = "Tor Books";
      renameInput.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector("[data-taxonomy-merge-notice]")));
      const mergeNotice =
        document.querySelector("[data-taxonomy-merge-notice]")?.textContent?.replace(/\\s+/g, " ").trim() ?? "";

      // 5. Confirm merge -> updates list, emits callback, shows post-save summary
      document.querySelector('[data-submit-rename-taxonomy="Tor"]').click();
      await waitFor(() => Boolean(document.querySelector("[data-taxonomy-status-summary]")));
      const postMergeRows = rowNames();
      const postMergeStatus =
        document.querySelector("[data-taxonomy-status-summary]")?.textContent?.replace(/\\s+/g, " ").trim() ?? "";
      const mutatedCount = (window.__getMutatedResults?.() ?? []).length;

      // 6. Switch category to Narrators
      document.querySelector('[data-taxonomy-category="narrator"]').click();
      await waitFor(() => Boolean(document.querySelector('[data-taxonomy-row="Michael Krammer"]')));
      const narratorRows = rowNames();

      // 7. Verify restoreFenced disables rename controls
      window.__setRestoreFenced(true);
      await waitFor(() => Boolean(document.querySelector('[data-rename-taxonomy-value="Michael Kramer"]')?.disabled));
      const disabledWhenFenced = Boolean(
        document.querySelector('[data-rename-taxonomy-value="Michael Kramer"]')?.disabled,
      );

      return {
        initialOrder,
        alphaOrder,
        filteredRows,
        sameNameError,
        mergeNotice,
        postMergeRows,
        postMergeStatus,
        mutatedCount,
        narratorRows,
        disabledWhenFenced,
      };
    })()`);

    expect(result.initialOrder).toEqual(["Tor Books", "Tor", "Orbit"]);
    expect(result.alphaOrder).toEqual(["Orbit", "Tor", "Tor Books"]);
    expect(result.filteredRows).toEqual(["Tor", "Tor Books"]);
    expect(result.sameNameError).toContain("different publisher");
    expect(result.mergeNotice).toContain("Matches existing publisher Tor Books");
    expect(result.mergeNotice).toContain("2 reads and 1 catalog book");
    expect(result.postMergeRows).toEqual(["Tor Books"]);
    expect(result.postMergeStatus).toContain('Merged "Tor" into "Tor Books"');
    expect(result.postMergeStatus).toContain("2 reads and 1 catalog book updated");
    expect(result.mutatedCount).toBe(1);
    expect(result.narratorRows).toEqual(["Michael Kramer", "Michael Krammer"]);
    expect(result.disabledWhenFenced).toBe(true);
  });
});

describe("Metadata taxonomy rename reconciles overrides and active filters across Settings, Shortlist, and Discover in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_metadata_taxonomy_cross_view_entry.svelte.ts",
      files: {
        "src/routes/__virtual_metadata_taxonomy_cross_view_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import ReaderPage from "./+page.svelte";
          import SettingsView from "../lib/components/reader/SettingsView.svelte";

          const makeBook = (
            id: number,
            title: string,
            author: string,
            status: "saved" | "recommended",
            overrides: Record<string, unknown> = {},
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
            genres: ["Fantasy"],
            series_label: null,
            series_position: null,
            score: 92,
            score_explanation: "Matches your reading history.",
            source_count: 1,
            source_urls: ["https://books.example/" + id],
            status,
            note: "",
            tags: [],
            publisher: null,
            imprint: null,
            narrator: null,
            translator: null,
            acquisition_source: null,
            copies: [],
            copy_count: 0,
            recommendation_run_id: status === "recommended" ? "run-taxonomy-1" : null,
            ...overrides,
          });

          const booksState: Array<Record<string, unknown>> = [
            makeBook(101, "Piranesi", "Susanna Clarke", "saved", {
              publisher: "Initial Press",
              imprint: "Tordotcom",
              acquisition_source: "Powell's",
              copies: [
                {
                  id: 501,
                  candidate_id: 101,
                  read_id: null,
                  is_primary: true,
                  book_format: "print",
                  isbn: null,
                  shelf_location: "Main Shelf",
                  ddc: null,
                  lcc: null,
                  call_number: null,
                  acquisition_source: "Powell's",
                  acquired_at: "2026-01-10",
                  purchase_price: null,
                  replacement_value: null,
                  copy_condition: "fine",
                  inventory_status: "present",
                  last_verified_at: null,
                  disposition_status: null,
                  deaccessioned_at: null,
                  disposal_proceeds: null,
                  note: "",
                  created_at: "2026-01-10T00:00:00Z",
                  updated_at: "2026-01-10T00:00:00Z",
                },
              ],
              copy_count: 1,
            }),
            makeBook(102, "A Wizard of Earthsea", "Ursula K. Le Guin", "saved", {
              publisher: "Orbit",
              imprint: "Orbit Classics",
            }),
            makeBook(201, "The Way of Kings", "Brandon Sanderson", "recommended", {
              publisher: "Tor",
              imprint: "Tordotcom",
            }),
            makeBook(202, "Ancillary Justice", "Ann Leckie", "recommended", {
              publisher: "Orbit",
              imprint: "Orbit UK",
            }),
          ];

          const taxonomyStore: Record<string, Array<Record<string, unknown>>> = {
            publisher: [
              { value: "Tor", read_count: 1, candidate_count: 2, shortlist_count: 1, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 3, total_count: 3 },
              { value: "Orbit", read_count: 1, candidate_count: 2, shortlist_count: 1, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 3, total_count: 3 },
            ],
            imprint: [
              { value: "Tordotcom", read_count: 0, candidate_count: 2, shortlist_count: 1, copy_count: 0, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 2, total_count: 2 },
            ],
            series: [],
            narrator: [],
            translator: [],
            acquisition_source: [
              { value: "Powell's", read_count: 0, candidate_count: 0, shortlist_count: 1, copy_count: 1, completion_count: 0, entity_note_count: 0, held_series_count: 0, preset_count: 0, book_count: 1, total_count: 2 },
            ],
          };

          const recommendationQueries: string[] = [];
          (window as unknown as Record<string, unknown>).__recommendationQueries = recommendationQueries;
          (window as unknown as Record<string, unknown>).__metadataPutCount = 0;

          const pageData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-taxonomy-reconcile",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-taxonomy-1",
            initialView: "saved" as const,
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
            books: booksState.map((book) => ({ ...book })),
            shortlistCount: 2,
            candidateCount: 4,
            acceptedCandidateCount: 4,
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            recommendation_genres: ["Fantasy"],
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
                tags: [],
              },
            ],
            readCount: 1,
            priorDecisionCount: 0,
            preparation: { active: false, scanning: false, scoring: false },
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
              followed_authors: [],
              muted_genres: [],
              muted_series: [],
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
          };

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            const parsedUrl = new URL(url, window.location.origin);

            const metadataMatch = parsedUrl.pathname.match(/^\\/api\\/recommendations\\/(\\d+)\\/metadata$/);
            if (metadataMatch && init?.method === "PUT") {
              const id = Number(metadataMatch[1]);
              const patch = JSON.parse(typeof init.body === "string" ? init.body : "{}") as Record<string, unknown>;
              const target = booksState.find((b) => b.id === id);
              if (target) {
                Object.assign(target, patch);
              }
              (window as unknown as Record<string, number>).__metadataPutCount += 1;
              return new Response(JSON.stringify(patch), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (parsedUrl.pathname === "/api/taxonomy/rename" && init?.method === "POST") {
              const body = JSON.parse(typeof init.body === "string" ? init.body : "{}") as {
                field: string;
                from_value: string;
                to_value: string;
              };
              const fromKey = body.from_value.trim().toLowerCase();
              for (const book of booksState) {
                const current = book[body.field];
                if (typeof current === "string" && current.trim().toLowerCase() === fromKey) {
                  book[body.field] = body.to_value;
                }
              }
              taxonomyStore[body.field] = (taxonomyStore[body.field] ?? []).map((entry) =>
                String(entry.value).trim().toLowerCase() === fromKey
                  ? { ...entry, value: body.to_value }
                  : entry,
              );
              return new Response(
                JSON.stringify({
                  field: body.field,
                  from_value: body.from_value,
                  to_value: body.to_value,
                  merged: false,
                  updated_reads: 0,
                  updated_candidates: 2,
                  updated_shortlist: 1,
                  updated_copies: 0,
                  updated_completions: 0,
                  updated_entity_notes: 0,
                  updated_held_series: 0,
                  updated_presets: 0,
                  total_updated: 2,
                  values: taxonomyStore[body.field] ?? [],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (parsedUrl.pathname === "/api/taxonomy") {
              const field = parsedUrl.searchParams.get("field") ?? "publisher";
              return new Response(
                JSON.stringify({
                  field,
                  max_length: field === "series" || field === "acquisition_source" ? 120 : 300,
                  values: taxonomyStore[field] ?? [],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (parsedUrl.pathname === "/api/recommendations") {
              recommendationQueries.push(parsedUrl.search);
              const pub = (parsedUrl.searchParams.get("publisher") ?? "").trim().toLowerCase();
              const imp = (parsedUrl.searchParams.get("imprint") ?? "").trim().toLowerCase();
              const items = booksState
                .filter((book) => book.status === "recommended")
                .filter((book) => !pub || String(book.publisher ?? "").trim().toLowerCase().includes(pub))
                .filter((book) => !imp || String(book.imprint ?? "").trim().toLowerCase().includes(imp))
                .map((book) => ({ ...book }));
              return new Response(
                JSON.stringify({
                  items,
                  has_more: false,
                  recommendation_run_id: "run-taxonomy-1",
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (parsedUrl.pathname === "/api/overview") {
              return new Response(
                JSON.stringify({
                  books: booksState.map((book) => ({ ...book })),
                  shortlistCount: 2,
                  candidateCount: 4,
                  acceptedCandidateCount: 4,
                  recommendation_run_id: "run-taxonomy-1",
                  recommendation_genres: ["Fantasy"],
                  recommendations_has_more: false,
                  readCount: 1,
                  priorDecisionCount: 0,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (parsedUrl.pathname === "/api/tags") {
              return new Response(JSON.stringify({ tags: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (parsedUrl.pathname === "/api/lists") {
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

          const root = document.createElement("div");
          document.body.appendChild(root);
          mount(ReaderPage, { target: root, props: { data: pageData as never } });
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

  it("updates renamed publisher, imprint, and acquisition filters and supported URLs", async () => {
    const result = await session.evaluate<{
      shortlistPublisherFilterAfterRename: string;
      shortlistImprintFilterAfterRename: string;
      shortlistAcquisitionFilterAfterRename: string;
      shortlistUrlAfterRename: string;
      shortlistBookPublisherInputAfterRename: string;
      shortlistBookImprintInputAfterRename: string;
      shortlistBookNarratorInputAfterRename: string;
      shortlistVisibleTitles: string[];
      discoverPublisherFilterAfterRename: string;
      discoverImprintFilterAfterRename: string;
      discoverUrlAfterRename: string;
      discoverVisibleTitles: string[];
      recommendationQueries: string[];
    }>(`(async () => {
      ${OPEN_BOOK_DETAILS}
      const waitFor = async (predicate, label = "condition", timeoutMs = 5000) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 25));
        }
        throw new Error("Timed out waiting for: " + label);
      };

      const clickNav = (label) => {
        const buttons = Array.from(
          document.querySelectorAll('nav[aria-label="Primary navigation"] button'),
        );
        const match = buttons.find((btn) => (btn.textContent ?? "").includes(label));
        if (!match) throw new Error("Missing nav button: " + label);
        match.click();
      };

      const setInputValue = (el, value, eventName) => {
        el.value = value;
        el.dispatchEvent(new Event(eventName, { bubbles: true }));
      };

      // 1. Navigate to Shortlist, open Book 101 Details and edit publisher ("Tor") and narrator ("Michael Krammer")
      // so client-side override maps are populated in this session.
      clickNav("Shortlist");
      await waitFor(
        () => (document.body.textContent ?? "").includes("Piranesi"),
        "shortlist Piranesi card rendered",
      );
      await openDetails(101);
      await waitFor(
        () => Boolean(document.querySelector('[data-book-publisher-input="101"]')),
        "shortlist book 101 publisher input",
      );
      const pubInput = document.querySelector('[data-book-publisher-input="101"]');
      setInputValue(pubInput, "Tor", "change");
      await waitFor(
        () => window.__metadataPutCount >= 1 && !pubInput.disabled && pubInput.value === "Tor",
        "publisher override saved",
      );
      await new Promise((r) => setTimeout(r, 50));

      const narratorInput = document.querySelector('[data-book-narrator-input="101"]');
      setInputValue(narratorInput, "Michael Krammer", "change");
      await waitFor(
        () => window.__metadataPutCount >= 2 && !narratorInput.disabled && narratorInput.value === "Michael Krammer",
        "narrator override saved",
      );
      await new Promise((r) => setTimeout(r, 50));
      document.querySelector('[data-book-details-close]').click();
      await waitFor(
        () => !document.querySelector('[data-book-details-close]'),
        "book details closed",
      );

      // 2. Open Shortlist More filters, enable Origin/Publisher filters, and filter by publisher="Tor" and imprint="Tordotcom".
      document.querySelector("[data-shortlist-filter-menu]").click();
      await waitFor(
        () => Boolean(document.querySelector('[data-shortlist-filter-option="origin"]')),
        "shortlist origin filter option",
      );
      document.querySelector('[data-shortlist-filter-option="origin"]').click();
      await waitFor(() => Boolean(document.querySelector("[data-publisher-filter]")), "shortlist publisher filter");
      setInputValue(document.querySelector("[data-publisher-filter]"), "Tor", "input");
      setInputValue(document.querySelector("[data-imprint-filter]"), "Tordotcom", "input");
      document.querySelector('[data-shortlist-filter-option="acquired"]').click();
      await waitFor(
        () => Boolean(document.querySelector("[data-shortlist-acquisition-source-filter]")),
        "shortlist acquisition source filter",
      );
      setInputValue(document.querySelector("[data-shortlist-acquisition-source-filter]"), "Powell's", "input");
      await waitFor(
        () =>
          (document.body.textContent ?? "").includes("Piranesi") &&
          !(document.body.textContent ?? "").includes("A Wizard of Earthsea"),
        "shortlist filtered to Piranesi",
      );

      // 3. Switch to Discover and filter by publisher="Tor" and imprint="Tordotcom".
      clickNav("Discover");
      await waitFor(() => Boolean(document.querySelector("[data-publisher-filter]")), "discover publisher filter");
      setInputValue(document.querySelector("[data-publisher-filter]"), "Tor", "input");
      setInputValue(document.querySelector("[data-imprint-filter]"), "Tordotcom", "input");
      await waitFor(
        () => (document.body.textContent ?? "").includes("The Way of Kings"),
        "discover filtered to The Way of Kings",
      );

      // 4. Switch to Settings and rename publisher "Tor" -> "Tor Books", then imprint "Tordotcom" -> "Tor.com".
      clickNav("Settings");
      await waitFor(
        () => Boolean(document.querySelector('[data-rename-taxonomy-value="Tor"]')),
        "settings taxonomy publisher Tor row",
      );
      document.querySelector('[data-rename-taxonomy-value="Tor"]').click();
      await waitFor(() => Boolean(document.getElementById("metadata-taxonomy-rename-input")), "publisher rename input");
      setInputValue(document.getElementById("metadata-taxonomy-rename-input"), "Tor Books", "input");
      document.querySelector('[data-submit-rename-taxonomy="Tor"]').click();
      await waitFor(
        () => Boolean(document.querySelector('[data-taxonomy-row="Tor Books"]')),
        "publisher renamed to Tor Books",
      );

      document.querySelector('[data-taxonomy-category="imprint"]').click();
      await waitFor(
        () => Boolean(document.querySelector('[data-rename-taxonomy-value="Tordotcom"]')),
        "settings taxonomy imprint Tordotcom row",
      );
      document.querySelector('[data-rename-taxonomy-value="Tordotcom"]').click();
      await waitFor(() => Boolean(document.getElementById("metadata-taxonomy-rename-input")), "imprint rename input");
      setInputValue(document.getElementById("metadata-taxonomy-rename-input"), "Tor.com", "input");
      document.querySelector('[data-submit-rename-taxonomy="Tordotcom"]').click();
      await waitFor(
        () => Boolean(document.querySelector('[data-taxonomy-row="Tor.com"]')),
        "imprint renamed to Tor.com",
      );

      document.querySelector('[data-taxonomy-category="acquisition_source"]').click();
      const oldSourceRenameSelector = '[data-rename-taxonomy-value="' + "Powell's" + '"]';
      const newSourceRowSelector = '[data-taxonomy-row="' + "Powell's Books" + '"]';
      await waitFor(
        () => Boolean(document.querySelector(oldSourceRenameSelector)),
        "settings taxonomy acquisition source Powell's row",
      );
      document.querySelector(oldSourceRenameSelector).click();
      await waitFor(() => Boolean(document.getElementById("metadata-taxonomy-rename-input")), "acquisition source rename input");
      setInputValue(document.getElementById("metadata-taxonomy-rename-input"), "Powell's Books", "input");
      document.querySelector('[data-submit-rename-taxonomy="' + "Powell's" + '"]').click();
      await waitFor(
        () => Boolean(document.querySelector(newSourceRowSelector)),
        "acquisition source renamed to Powell's Books",
      );

      // 5. Return to Shortlist and verify active filters + edited book overrides + unrelated override preserved.
      clickNav("Shortlist");
      await waitFor(
        () =>
          document.querySelector("[data-publisher-filter]")?.value === "Tor Books" &&
          document.querySelector("[data-imprint-filter]")?.value === "Tor.com" &&
          document.querySelector("[data-shortlist-acquisition-source-filter]")?.value === "Powell's Books" &&
          (document.body.textContent ?? "").includes("Piranesi"),
        "shortlist updated after rename",
      );
      const shortlistPublisherFilterAfterRename =
        document.querySelector("[data-publisher-filter]")?.value ?? "";
      const shortlistImprintFilterAfterRename =
        document.querySelector("[data-imprint-filter]")?.value ?? "";
      const shortlistAcquisitionFilterAfterRename =
        document.querySelector("[data-shortlist-acquisition-source-filter]")?.value ?? "";
      const shortlistUrlAfterRename = window.location.search;
      const shortlistVisibleTitles = Array.from(
        document.querySelectorAll("[data-shortlist-card] h2, [data-book-card] h2, article h2"),
      ).map((el) => el.textContent?.trim() ?? "");

      await openDetails(101);
      await waitFor(
        () => document.querySelector('[data-book-publisher-input="101"]')?.value === "Tor Books",
        "book 101 publisher override updated to Tor Books",
      );
      const shortlistBookPublisherInputAfterRename =
        document.querySelector('[data-book-publisher-input="101"]')?.value ?? "";
      const shortlistBookImprintInputAfterRename =
        document.querySelector('[data-book-imprint-input="101"]')?.value ?? "";
      const shortlistBookNarratorInputAfterRename =
        document.querySelector('[data-book-narrator-input="101"]')?.value ?? "";
      document.querySelector('[data-book-details-close]').click();
      await waitFor(
        () => !document.querySelector('[data-book-details-close]'),
        "book details closed after verification",
      );

      // 6. Return to Discover and verify active filters updated, matching book remains visible,
      // and the filtered Discover query requests the renamed publisher and imprint.
      clickNav("Discover");
      await waitFor(
        () =>
          document.querySelector("[data-publisher-filter]")?.value === "Tor Books" &&
          document.querySelector("[data-imprint-filter]")?.value === "Tor.com" &&
          window.location.search.includes("publisher=Tor+Books") &&
          window.location.search.includes("imprint=Tor.com") &&
          (document.body.textContent ?? "").includes("The Way of Kings") &&
          (window.__recommendationQueries ?? []).some(
            (q) => q.includes("publisher=Tor+Books") && q.includes("imprint=Tor.com"),
          ),
        "discover updated after rename",
      );
      const discoverPublisherFilterAfterRename =
        document.querySelector("[data-publisher-filter]")?.value ?? "";
      const discoverImprintFilterAfterRename =
        document.querySelector("[data-imprint-filter]")?.value ?? "";
      const discoverUrlAfterRename = window.location.search;
      const discoverVisibleTitles = Array.from(
        document.querySelectorAll("[data-book-card] h2, [data-book-card] h3, article h2"),
      ).map((el) => el.textContent?.trim() ?? "");

      return {
        shortlistPublisherFilterAfterRename,
        shortlistImprintFilterAfterRename,
        shortlistAcquisitionFilterAfterRename,
        shortlistUrlAfterRename,
        shortlistBookPublisherInputAfterRename,
        shortlistBookImprintInputAfterRename,
        shortlistBookNarratorInputAfterRename,
        shortlistVisibleTitles,
        discoverPublisherFilterAfterRename,
        discoverImprintFilterAfterRename,
        discoverUrlAfterRename,
        discoverVisibleTitles,
        recommendationQueries: window.__recommendationQueries ?? [],
      };
    })()`);

    expect(result.shortlistPublisherFilterAfterRename).toBe("Tor Books");
    expect(result.shortlistImprintFilterAfterRename).toBe("Tor.com");
    expect(result.shortlistAcquisitionFilterAfterRename).toBe("Powell's Books");
    expect(result.shortlistUrlAfterRename).toContain("publisher=Tor+Books");
    expect(result.shortlistUrlAfterRename).toContain("imprint=Tor.com");
    expect(result.shortlistBookPublisherInputAfterRename).toBe("Tor Books");
    expect(result.shortlistBookImprintInputAfterRename).toBe("Tor.com");
    expect(result.shortlistBookNarratorInputAfterRename).toBe("Michael Krammer");
    expect(result.shortlistVisibleTitles.some((t) => t.includes("Piranesi"))).toBe(true);
    expect(result.discoverPublisherFilterAfterRename).toBe("Tor Books");
    expect(result.discoverImprintFilterAfterRename).toBe("Tor.com");
    expect(result.discoverUrlAfterRename).toContain("publisher=Tor+Books");
    expect(result.discoverUrlAfterRename).toContain("imprint=Tor.com");
    expect(result.discoverVisibleTitles.some((t) => t.includes("The Way of Kings"))).toBe(true);
    expect(
      result.recommendationQueries.some(
        (q) => q.includes("publisher=Tor+Books") && q.includes("imprint=Tor.com"),
      ),
    ).toBe(true);
  }, 30_000);
});
