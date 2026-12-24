import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("AuthorBacklistModal Filter Decisions clears stale Decisions filters", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_author_backlist_decisions_entry.svelte.ts",
      files: {
        "src/routes/__virtual_author_backlist_decisions_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { goto } from "$app/navigation";
          import { page } from "$app/state";
          import ReaderPage from "./+page.svelte";

          const makeBook = (
            id: number,
            title: string,
            status: string,
            opts: {
              author?: string;
              genres?: string[];
            } = {},
          ) => ({
            id,
            title,
            author: opts.author ?? "Author " + id,
            synopsis: "Synopsis for " + title,
            cover_url: "",
            source_url: "https://books.example/" + id,
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2024-05-01",
            published_kind: "published",
            genres: opts.genres ?? ["Fantasy"],
            series_label: null,
            personal_tags: [],
            score: 92,
            metadata_confidence: 0.95,
            explanation: ["Matches reader taste"],
            reason: "Matches reader taste",
            status,
            recommendation_run_id: status === "recommended" ? "run-author-1" : "",
          });

          const discoverBooks = [
            makeBook(101, "The Fifth Season", "recommended", {
              author: "N. K. Jemisin",
              genres: ["Fantasy"],
            }),
          ];

          const decisionBooks = [
            makeBook(301, "The Killing Moon", "rejected", {
              author: "N. K. Jemisin",
              genres: ["Fantasy"],
            }),
            makeBook(302, "The Shadowed Sun", "dnf", {
              author: "N. K. Jemisin",
              genres: ["Fantasy"],
            }),
            makeBook(303, "Murder on the Orient Express", "rejected", {
              author: "Agatha Christie",
              genres: ["Mystery"],
            }),
          ];

          const authorSummary = {
            display_name: "N. K. Jemisin",
            canonical_key: "n k jemisin",
            followed: false,
            muted: false,
            read_count: 0,
            average_rating: null,
            upcoming_count: 0,
            counts: {
              read: 0,
              shortlist: 0,
              discover: 1,
              past_decisions: 2,
            },
            read: [],
            shortlist: [],
            discover: [
              {
                id: 101,
                title: "The Fifth Season",
                author: "N. K. Jemisin",
                status: "recommended",
                release_date: "2024-05-01",
                date_kind: "published",
                first_publication_year: 2015,
                release_status: "published",
                series_label: null,
                series_name: null,
                series_volume: null,
                series_continuation: false,
                score: 92,
                cover_url: null,
                source_name: "Speculative Review",
                recommendation_run_id: 1,
              },
            ],
            past_decisions: [
              {
                id: 301,
                title: "The Killing Moon",
                author: "N. K. Jemisin",
                status: "rejected",
                release_date: "2024-05-01",
                date_kind: "published",
                first_publication_year: 2012,
                release_status: "published",
                series_label: null,
                series_name: null,
                series_volume: null,
                series_continuation: false,
                score: 88,
                cover_url: null,
                source_name: "Speculative Review",
                recommendation_run_id: null,
              },
              {
                id: 302,
                title: "The Shadowed Sun",
                author: "N. K. Jemisin",
                status: "dnf",
                release_date: "2024-05-01",
                date_kind: "published",
                first_publication_year: 2012,
                release_status: "published",
                series_label: null,
                series_name: null,
                series_volume: null,
                series_continuation: false,
                score: 86,
                cover_url: null,
                source_name: "Speculative Review",
                recommendation_run_id: null,
              },
            ],
          };

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-author-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-author-1",
            books: [...discoverBooks],
            recommendations_has_more: false,
            recommendation_genres: ["Fantasy", "Mystery"],
            decisions: [...decisionBooks],
            decisions_has_more: false,
            decision_genres: ["Fantasy", "Mystery"],
            history: [],
            readCount: 0,
            shortlistCount: 0,
            candidateCount: 4,
            acceptedCandidateCount: 4,
            priorDecisionCount: 3,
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
                enabled: true,
                book_count: 4,
              },
            ],
            filterPresets: [],
            personalTags: [],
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
              muted_authors: [],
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
            },
            initialSourcesView: null,
            initialSettingsView: null,
          };

          const win = window as unknown as Record<string, unknown>;
          win.__recommendationQueries = [] as string[];
          win.__navigateTo = async (urlStr: string) => {
            await goto(urlStr, { shallow: true, replaceState: true });
            flushSync();
          };

          window.fetch = async (input) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/authors/summary")) {
              return new Response(JSON.stringify(authorSummary), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/recommendations")) {
              (win.__recommendationQueries as string[]).push(url);
              const parsed = new URL(url, window.location.origin);
              const status = parsed.searchParams.get("status") ?? "recommended";
              const search = (parsed.searchParams.get("search") ?? "").trim().toLowerCase();
              const genre = (parsed.searchParams.get("genre") ?? "").trim().toLowerCase();
              const pool =
                status === "decisions" || status === "rejected" || status === "maybe_later" || status === "dnf"
                  ? decisionBooks.filter((book) =>
                      status === "decisions" ? true : book.status === status,
                    )
                  : discoverBooks;
              const items = pool.filter((book) => {
                if (
                  search &&
                  !book.title.toLowerCase().includes(search) &&
                  !book.author.toLowerCase().includes(search)
                ) {
                  return false;
                }
                if (
                  genre &&
                  !book.genres.some((g) => g.trim().toLowerCase() === genre)
                ) {
                  return false;
                }
                return true;
              });
              return new Response(
                JSON.stringify({ items, has_more: false, recommendation_run_id: "run-author-1" }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }
            return new Response(JSON.stringify({ items: [] }), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          const startUrl = new URL("http://bookward.test/?view=decisions&filter=dnf");
          window.history.replaceState({}, "", startUrl.toString());
          page.url = startUrl;

          mount(ReaderPage, {
            target: document.getElementById("app")!,
            props: { data: initialData, form: null },
          });
          flushSync();
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("clears decisionsGenre and dnfRevisitLaterOnly and renders the author's past decisions", async () => {
    const result = await session.evaluate<{
      heading: string;
      params: Record<string, string>;
      searchInputValue: string;
      genreSelectValue: string;
      renderedTitles: string[];
      latestDecisionQuery: string;
      dnfRevisitPressedAfterSwitch: string | null;
      dnfRenderedTitles: string[];
    }>(`(async () => {
      const findDecisionsGenreSelect = () => {
        const labels = Array.from(document.querySelectorAll("label"));
        const genreLabel = labels.find((label) =>
          (label.textContent ?? "").replace(/\\s+/g, " ").trim() === "Genre for past decisions"
        );
        if (!genreLabel || !genreLabel.htmlFor) return null;
        return document.getElementById(genreLabel.htmlFor);
      };

      // 1. Seed stale Decisions genre ("Mystery") and DNF revisit-later filter on the DNF tab
      for (let i = 0; i < 60 && !findDecisionsGenreSelect(); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const genreSelect = findDecisionsGenreSelect();
      if (!genreSelect) {
        throw new Error("Decisions Genre select not found");
      }
      genreSelect.value = "Mystery";
      genreSelect.dispatchEvent(new Event("change", { bubbles: true }));

      const revisitBtn = document.querySelector("[data-dnf-revisit-filter]");
      if (!revisitBtn) {
        throw new Error("DNF revisit-later button not found");
      }
      revisitBtn.click();
      await new Promise((r) => setTimeout(r, 40));
      if (revisitBtn.getAttribute("aria-pressed") !== "true") {
        throw new Error("Expected DNF revisit-later filter to be active before jump");
      }

      // 2. Navigate to Discover and open the Author Backlist modal for N. K. Jemisin
      await window.__navigateTo("/?view=discover");
      for (let i = 0; i < 60 && !document.querySelector("[data-author-backlist-trigger]"); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const authorTrigger = document.querySelector("[data-author-backlist-trigger]");
      if (!authorTrigger) {
        throw new Error("Author backlist trigger not found");
      }
      authorTrigger.click();

      // 3. Wait for the Filter Decisions button in AuthorBacklistModal and click it
      for (let i = 0; i < 80 && !document.querySelector('[data-author-bucket-filter="decisions"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const filterDecisionsBtn = document.querySelector('[data-author-bucket-filter="decisions"]');
      if (!filterDecisionsBtn) {
        throw new Error("Filter Decisions button not found in AuthorBacklistModal");
      }
      window.__recommendationQueries = [];
      filterDecisionsBtn.click();

      // 4. Wait for Decisions view to render the author's past decisions
      for (let i = 0; i < 80; i++) {
        const titles = Array.from(document.querySelectorAll("article h2")).map((el) =>
          (el.textContent ?? "").trim()
        );
        if (titles.includes("The Killing Moon") && titles.includes("The Shadowed Sun")) {
          break;
        }
        await new Promise((r) => setTimeout(r, 25));
      }

      const url = new URL(window.location.href);
      const searchInput = document.querySelector('input[aria-label="Search past decisions"]');
      const clearedGenreSelect = findDecisionsGenreSelect();
      const renderedTitles = Array.from(document.querySelectorAll("article h2")).map((el) =>
        (el.textContent ?? "").trim()
      );
      const decisionQueries = window.__recommendationQueries.filter((q) =>
        q.includes("status=decisions")
      );
      const latestDecisionQuery = decisionQueries[decisionQueries.length - 1] ?? "";

      // 5. Switch to the DNF tab and confirm dnfRevisitLaterOnly was cleared
      await window.__navigateTo("/?view=decisions&filter=dnf");
      for (let i = 0; i < 60 && !document.querySelector("[data-dnf-revisit-filter]"); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      for (let i = 0; i < 60; i++) {
        const titles = Array.from(document.querySelectorAll("article h2")).map((el) =>
          (el.textContent ?? "").trim()
        );
        if (titles.includes("The Shadowed Sun")) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const dnfRevisitBtn = document.querySelector("[data-dnf-revisit-filter]");
      const dnfRenderedTitles = Array.from(document.querySelectorAll("article h2")).map((el) =>
        (el.textContent ?? "").trim()
      );

      return {
        heading: document.querySelector("[data-view-heading]")?.textContent?.trim() ?? "",
        params: Object.fromEntries(url.searchParams.entries()),
        searchInputValue: searchInput ? searchInput.value : "",
        genreSelectValue: clearedGenreSelect ? clearedGenreSelect.value : "MISSING",
        renderedTitles,
        latestDecisionQuery,
        dnfRevisitPressedAfterSwitch: dnfRevisitBtn
          ? dnfRevisitBtn.getAttribute("aria-pressed")
          : null,
        dnfRenderedTitles,
      };
    })()`);

    expect(result.heading).toBe("Past decisions.");
    expect(result.params.view).toBe("decisions");
    expect(result.params.filter).toBeUndefined();
    expect(result.searchInputValue).toBe("N. K. Jemisin");
    expect(result.genreSelectValue).toBe("");
    expect(result.renderedTitles).toContain("The Killing Moon");
    expect(result.renderedTitles).toContain("The Shadowed Sun");
    expect(result.renderedTitles).not.toContain("Murder on the Orient Express");
    expect(result.latestDecisionQuery).toContain("search=N.+K.+Jemisin");
    expect(result.latestDecisionQuery).not.toContain("genre=Mystery");
    expect(result.dnfRevisitPressedAfterSwitch).toBe("false");
    expect(result.dnfRenderedTitles).toContain("The Shadowed Sun");
  });
});
