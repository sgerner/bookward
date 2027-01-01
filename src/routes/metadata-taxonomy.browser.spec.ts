import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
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
