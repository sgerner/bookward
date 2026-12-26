import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Shortlist missing-metadata filter chips and bulk country/language edit (Chromium)", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_shortlist_metadata_audit_entry.svelte.ts",
      files: {
        "src/routes/__virtual_ShortlistMetadataHost.svelte": `
          <script lang="ts">
            import ReaderPage from "./+page.svelte";

            let {
              initialData,
            }: {
              initialData: Record<string, unknown>;
            } = $props();
          </script>

          <ReaderPage data={initialData as never} form={null} />
        `,
        "src/routes/__virtual_shortlist_metadata_audit_entry.svelte.ts": `
          import { mount } from "svelte";
          import { goto } from "$app/navigation";
          import Host from "./__virtual_ShortlistMetadataHost.svelte";
          import SettingsView from "../lib/components/reader/SettingsView.svelte";

          const shortlistRecords: Array<Record<string, unknown>> = [
            {
              id: 401,
              title: "Complete Shortlist Book",
              author: "Author One",
              synopsis: "Full metadata synopsis.",
              cover_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
              source_url: "https://books.example/401",
              source_id: 7,
              source_name: "Speculative Review",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-03-01",
              published_kind: "published",
              first_publication_year: 2026,
              page_count: 320,
              genres: ["Sci-Fi"],
              series_label: null,
              series_name: null,
              series_volume: null,
              is_standalone: true,
              series_continuation: false,
              series_context: null,
              known_author: false,
              score: 91,
              metadata_confidence: 0.95,
              explanation: ["Matches your shelf."],
              reason: "Matches your shelf.",
              status: "saved",
              isbn13: "9780143127741",
              isbn10: null,
              note: "",
              content_warnings: null,
              matched_content_warnings: [],
              tags: [],
              owned: false,
              book_format: "print",
              narrator: null,
              translator: null,
              original_language: "English",
              country: "United Kingdom",
              audio_minutes: null,
              shelf_location: null,
              acquisition_source: null,
              acquired_at: null,
              purchase_price: null,
              copy_condition: null,
              inventory_status: null,
              last_verified_at: null,
              recommended_by: null,
              moods: ["hopeful"],
              pace: "medium",
              active_loan: null,
              awards: [],
              recommendation_run_id: "",
            },
            {
              id: 402,
              title: "Shortlist Missing Country And Cover",
              author: "Author Two",
              synopsis: "Missing metadata synopsis.",
              cover_url: "",
              source_url: "https://books.example/402",
              source_id: 7,
              source_name: "Speculative Review",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-04-01",
              published_kind: "published",
              first_publication_year: 2026,
              page_count: null,
              genres: [],
              series_label: null,
              series_name: null,
              series_volume: null,
              is_standalone: true,
              series_continuation: false,
              series_context: null,
              known_author: false,
              score: 88,
              metadata_confidence: 0.6,
              explanation: ["Matches your shelf."],
              reason: "Matches your shelf.",
              status: "saved",
              isbn13: null,
              isbn10: null,
              note: "",
              content_warnings: null,
              matched_content_warnings: [],
              tags: [],
              owned: false,
              book_format: "ebook",
              narrator: null,
              translator: null,
              original_language: null,
              country: null,
              audio_minutes: null,
              shelf_location: null,
              acquisition_source: null,
              acquired_at: null,
              purchase_price: null,
              copy_condition: null,
              inventory_status: null,
              last_verified_at: null,
              recommended_by: null,
              moods: [],
              pace: null,
              active_loan: null,
              awards: [],
              recommendation_run_id: "",
            },
          ];

          const bulkRequests: Array<Record<string, unknown>> = [];
          (window as unknown as Record<string, unknown>).__shortlistBulkRequests = bulkRequests;

          const jsonResponse = (body: unknown) =>
            new Response(JSON.stringify(body), {
              status: 200,
              headers: { "content-type": "application/json" },
            });

          window.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
            const method = (init?.method ?? "GET").toUpperCase();

            if (url.includes("/api/recommendations/bulk-edit") && method === "POST") {
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              bulkRequests.push(body);
              const restoreItems = Array.isArray(body.restore_items)
                ? (body.restore_items as Array<Record<string, unknown>>)
                : null;
              const itemsOut: Array<Record<string, unknown>> = [];
              let updated = 0;

              if (restoreItems) {
                for (const restore of restoreItems) {
                  const rec = shortlistRecords.find((r) => r.id === restore.id);
                  if (!rec) continue;
                  const prevLang = (rec.original_language as string | null) ?? null;
                  const prevCountry = (rec.country as string | null) ?? null;
                  if ("original_language" in restore) {
                    rec.original_language = restore.original_language ?? null;
                  }
                  if ("country" in restore) {
                    rec.country = restore.country ?? null;
                  }
                  updated += 1;
                  itemsOut.push({
                    id: rec.id,
                    tags: rec.tags ?? [],
                    previous_tags: rec.tags ?? [],
                    original_language: rec.original_language ?? null,
                    previous_original_language: prevLang,
                    country: rec.country ?? null,
                    previous_country: prevCountry,
                    status: rec.status,
                    previous_status: rec.status,
                    decision_id: null,
                    changed: true,
                    capped_tags: [],
                  });
                }
              } else {
                const ids = Array.isArray(body.ids) ? (body.ids as number[]) : [];
                for (const id of ids) {
                  const rec = shortlistRecords.find((r) => r.id === id);
                  if (!rec) continue;
                  const prevLang = (rec.original_language as string | null) ?? null;
                  const prevCountry = (rec.country as string | null) ?? null;
                  if ("original_language" in body) {
                    rec.original_language = body.original_language ?? null;
                  }
                  if ("country" in body) {
                    rec.country = body.country ?? null;
                  }
                  const changed =
                    rec.original_language !== prevLang || rec.country !== prevCountry;
                  if (changed) updated += 1;
                  itemsOut.push({
                    id: rec.id,
                    tags: rec.tags ?? [],
                    previous_tags: rec.tags ?? [],
                    original_language: rec.original_language ?? null,
                    previous_original_language: prevLang,
                    country: rec.country ?? null,
                    previous_country: prevCountry,
                    status: rec.status,
                    previous_status: rec.status,
                    decision_id: null,
                    changed,
                    capped_tags: [],
                  });
                }
              }

              return jsonResponse({
                updated,
                skipped: 0,
                capped_count: 0,
                items: itemsOut,
                decisions: [],
                positions: [],
                job_id: null,
              });
            }

            return jsonResponse({});
          }) as typeof fetch;

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-audit",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-audit-1",
            books: shortlistRecords,
            recommendations_has_more: false,
            recommendation_genres: ["Speculative", "Literary"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 0,
            shortlistCount: shortlistRecords.length,
            candidateCount: shortlistRecords.length,
            acceptedCandidateCount: shortlistRecords.length,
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
            readingChallengesLoaded: true,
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

          const target = document.createElement("div");
          document.body.appendChild(target);
          void goto("/?view=saved", { replaceState: true, shallow: true }).then(() => {
            mount(Host, { target, props: { initialData } });
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForExpr(expr: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 80; i += 1) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return false;
    })()`);
    expect(ok, `Timed out waiting for: ${expr}`).toBe(true);
  }

  it("adds an optional filter, and clears it when it is hidden", async () => {
    const option = `document.querySelector('[data-shortlist-filter-option="origin"]')`;
    const country = `document.querySelector('[data-shortlist-filters] [data-country-filter]')`;
    const cards = `document.querySelectorAll('article[data-book-card]').length`;
    await waitForExpr(`Boolean(document.querySelector("[data-shortlist-filter-menu]"))`);
    await session.evaluate(`document.querySelector("[data-shortlist-filter-menu]").click()`);
    await waitForExpr(`Boolean(${option}) && ${country} === null && ${cards} === 2`);
    await session.evaluate(`${option}.click()`);
    await waitForExpr(`Boolean(${country}) && ${option}.getAttribute("aria-pressed") === "true"`);

    const setCountry = (value: string) =>
      session.evaluate(`(() => {
        const input = ${country};
        input.value = ${JSON.stringify(value)};
        input.dispatchEvent(new Event("input", { bubbles: true }));
      })()`);
    await setCountry("Nowhere");
    await waitForExpr(`${cards} === 0`);
    // Emptying the input keeps it on screen.
    await setCountry("");
    await waitForExpr(`${cards} === 2 && Boolean(${country})`);

    await setCountry("Nowhere");
    await waitForExpr(`${cards} === 0`);
    await session.evaluate(`${option}.click()`);
    await waitForExpr(`${cards} === 2 && ${country} === null`);
    await session.evaluate(`document.querySelector("[data-shortlist-filter-menu]").click()`);
    await waitForExpr(`document.querySelector("#shortlist-filter-menu") === null`);
  });

  it("filters shortlisted books with missing-field chips and bulk-edits country with undo", async () => {
    await waitForExpr(`Boolean(document.querySelector("[data-shortlist-filter-menu]"))`);
    expect(
      await session.evaluate(`Boolean(document.querySelector("[data-shortlist-metadata-audit]"))`),
    ).toBe(false);
    await session.evaluate(`document.querySelector("[data-shortlist-filter-menu]").click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-shortlist-filter-option="missing"]'))`);
    await session.evaluate(`document.querySelector('[data-shortlist-filter-option="missing"]').click()`);
    await waitForExpr(`Boolean(document.querySelector("[data-shortlist-metadata-audit]"))`);

    const summary = await session.evaluate<string | undefined>(
      `document.querySelector("[data-shortlist-metadata-audit-summary]")?.textContent?.trim()`,
    );
    expect(summary).toContain("1 of 2 books missing details");

    await waitForExpr(`Boolean(document.querySelector('[data-shortlist-missing-pill="country"]'))`);

    // Click Missing country chip -> filters to book 402
    await session.evaluate(`(() => {
      document.querySelector('[data-shortlist-missing-pill="country"]')?.click();
    })()`);
    await waitForExpr(`document.querySelector('[data-shortlist-missing-pill="country"]')?.getAttribute("aria-pressed") === "true"`);

    const filteredTitles = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll("article h2, article h3")).map((el) => el.textContent?.trim() ?? "")`,
    );
    expect(filteredTitles).toContain("Shortlist Missing Country And Cover");
    expect(filteredTitles).not.toContain("Complete Shortlist Book");

    // Open bulk select mode, select visible, set country to "France"
    await session.evaluate(`(() => {
      document.querySelector("[data-shortlist-select-toggle]")?.click();
    })()`);
    await waitForExpr(`Boolean(document.querySelector("[data-shortlist-bulk-bar]"))`);

    await session.evaluate(`(() => {
      document.querySelector("[data-shortlist-select-all]")?.click();
    })()`);
    await waitForExpr(`(document.querySelector("[data-shortlist-selected-count]")?.textContent ?? "").trim().startsWith("1 selected")`);

    await session.evaluate(`(() => {
      const input = document.querySelector("[data-shortlist-bulk-country-input]");
      input.value = "France";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector("[data-shortlist-bulk-country-btn]")?.click();
    })()`);

    await waitForExpr(`(document.querySelector('[data-shortlist-missing-pill="country"]')?.textContent ?? "").includes("(0)")`);

    const requests = await session.evaluate<Array<Record<string, unknown>>>(
      `window.__shortlistBulkRequests`,
    );
    expect(requests[0]).toMatchObject({
      ids: [402],
      country: "France",
    });

    // Click Undo in the notification banner -> restores missing country count to 1
    await waitForExpr(`Boolean(document.querySelector("[data-shortlist-bulk-undo-btn]"))`);
    await session.evaluate(`(() => {
      document.querySelector("[data-shortlist-bulk-undo-btn]")?.click();
    })()`);
    await waitForExpr(`(document.querySelector('[data-shortlist-missing-pill="country"]')?.textContent ?? "").includes("(1)")`);
  }, 60_000);
});
