import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("ExternalLookupControl on Reading History and Passed/DNF cards in Chromium", () => {
  let historySession: CdpBrowserSession;
  let decisionsSession: CdpBrowserSession;

  beforeAll(async () => {
    const historyBundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_history_external_lookups_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_HistoryExternalLookupsHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";
            import type { ExternalLinkTemplate } from "#lib/external-links.js";

            const cacheKey = {};
            const sessionKey = {};
            const externalLinkTemplates: ExternalLinkTemplate[] = [
              {
                id: "catalog-isbn13",
                label: "Catalog ISBN-13",
                url_template: "https://catalog.example.org/isbn13/{isbn13}",
                enabled: true,
              },
              {
                id: "catalog-isbn10",
                label: "Catalog ISBN-10",
                url_template: "https://catalog.example.org/isbn10/{isbn10}",
                enabled: true,
              },
            ];
          </script>

          <main>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              decisionsSearch=""
              browserTimeZone="UTC"
              profileHeaders={{}}
              {externalLinkTemplates}
              onManageExternalLinks={() => {}}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_history_external_lookups_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_HistoryExternalLookupsHost.svelte";

          const items = [
            {
              id: 11,
              title: "Piranesi",
              author: "Susanna Clarke",
              additional_authors: "",
              isbn: "978-1-63557-563-7",
              rating: 5,
              read_at: "2026-02-14",
              source: "manual",
              created_at: "2026-02-14T12:00:00Z",
              rank_score: null,
              algorithm_score: 95,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 12,
              title: "Station Eleven",
              author: "Emily St. John Mandel",
              additional_authors: "",
              isbn: "0-14-312774-8",
              rating: 4,
              read_at: "2025-11-08",
              source: "goodreads_csv",
              created_at: "2025-11-08T12:00:00Z",
              rank_score: null,
              algorithm_score: 90,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 13,
              title: "Modern Press Book",
              author: "Alex Author",
              additional_authors: "",
              isbn: "979-8-200-70720-1",
              rating: 4,
              read_at: "2025-05-01",
              source: "manual",
              created_at: "2025-05-01T12:00:00Z",
              rank_score: null,
              algorithm_score: 88,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          window.fetch = async (input) => {
            const url =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.href
                  : input.url;
            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history")) {
              return new Response(JSON.stringify({ items }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            return new Response(JSON.stringify({ ok: true }), {
              status: 200,
              headers: { "content-type": "application/json" },
            });
          };

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });

    const decisionsBundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_decisions_external_lookups_entry.svelte.ts",
      files: {
        "src/routes/__virtual_decisions_external_lookups_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { goto } from "$app/navigation";
          import ReaderPage from "./+page.svelte";

          const makeBook = (
            id: number,
            title: string,
            author: string,
            status: string,
            isbn13: string,
            isbn10: string,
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
            score: 84,
            metadata_confidence: 0.95,
            explanation: ["Matches your speculative fiction shelf."],
            reason: "Matches your speculative fiction shelf.",
            status,
            note: "",
            isbn13,
            isbn10,
            recommendation_run_id: "",
          });

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-ext-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: [],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [
              makeBook(
                501,
                "Hyperion",
                "Dan Simmons",
                "rejected",
                "9780553283686",
                "0553283685",
              ),
              makeBook(
                502,
                "Gnomon",
                "Nick Harkaway",
                "dnf",
                "9781524732097",
                "1524732095",
              ),
            ],
            decisions_has_more: false,
            decision_genres: ["Sci-Fi"],
            history: [],
            readCount: 0,
            shortlistCount: 0,
            candidateCount: 2,
            acceptedCandidateCount: 2,
            priorDecisionCount: 2,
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
              external_link_templates: [
                {
                  id: "worldcat",
                  label: "WorldCat",
                  url_template: "https://search.worldcat.org/search?q={query}",
                  enabled: true,
                },
                {
                  id: "catalog-isbn13",
                  label: "Catalog ISBN-13",
                  url_template: "https://catalog.example.org/isbn13/{isbn13}",
                  enabled: true,
                },
              ],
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
            initialView: "decisions",
            activeView: "decisions",
          };

          window.fetch = async () =>
            new Response(JSON.stringify({ items: [], has_more: false }), {
              status: 200,
              headers: { "content-type": "application/json" },
            });

          const pageProps = $state({
            data: initialData,
            form: null as Record<string, unknown> | null,
          });

          (window as unknown as Record<string, unknown>).__decisionsHarness = {
            goToDecisions: async () => {
              await goto("/?view=decisions");
              flushSync();
            },
          };

          mount(ReaderPage, {
            target: document.getElementById("app")!,
            props: pageProps as never,
          });
          flushSync();
        `,
      },
    });

    historySession = await CdpBrowserSession.launch();
    await historySession.loadBundle(historyBundle);

    decisionsSession = await CdpBrowserSession.launch();
    await decisionsSession.loadBundle(decisionsBundle);
  }, 60_000);

  afterAll(async () => {
    await historySession?.close();
    await decisionsSession?.close();
  });

  it("renders derived {isbn13} and {isbn10} ExternalLookupControl links on Reading History cards", async () => {
    const result = await historySession.evaluate<{
      piranesiLinks: Array<{ id: string | null; href: string | null }>;
      stationLinks: Array<{ id: string | null; href: string | null }>;
      modernSingleHref: string | null;
      modernHasMenu: boolean;
    }>(`(async () => {
      for (let i = 0; i < 40 && document.querySelectorAll('section[aria-label="Read books"] article').length < 3; i++) {
        await new Promise((r) => setTimeout(r, 25));
      }

      const cards = Array.from(document.querySelectorAll('section[aria-label="Read books"] article'));
      const findCard = (title) => cards.find((card) => card.querySelector('h2')?.textContent?.trim() === title);

      const openDetailsAndCollectLinks = async (title) => {
        const card = findCard(title);
        const summary = card.querySelector('details summary');
        summary.click();
        await new Promise((r) => setTimeout(r, 30));
        const trigger = card.querySelector('button[data-card-action="external-lookup-menu"]');
        trigger.click();
        await new Promise((r) => setTimeout(r, 30));
        const panelId = trigger.getAttribute('aria-controls');
        const panel = document.getElementById(panelId);
        const links = Array.from(panel.querySelectorAll('a[data-external-lookup-item]')).map((a) => ({
          id: a.getAttribute('data-external-lookup-item'),
          href: a.getAttribute('href'),
        }));
        trigger.click();
        await new Promise((r) => setTimeout(r, 20));
        return links;
      };

      const piranesiLinks = await openDetailsAndCollectLinks('Piranesi');
      const stationLinks = await openDetailsAndCollectLinks('Station Eleven');

      const modernCard = findCard('Modern Press Book');
      modernCard.querySelector('details summary').click();
      await new Promise((r) => setTimeout(r, 30));
      const singleLink = modernCard.querySelector('a[data-external-lookup-single="catalog-isbn13"]');
      const modernHasMenu = Boolean(modernCard.querySelector('button[data-card-action="external-lookup-menu"]'));

      return {
        piranesiLinks,
        stationLinks,
        modernSingleHref: singleLink?.getAttribute('href') ?? null,
        modernHasMenu,
      };
    })()`);

    expect(result.piranesiLinks).toEqual([
      {
        id: "catalog-isbn13",
        href: "https://catalog.example.org/isbn13/9781635575637",
      },
      {
        id: "catalog-isbn10",
        href: "https://catalog.example.org/isbn10/163557563X",
      },
    ]);
    expect(result.stationLinks).toEqual([
      {
        id: "catalog-isbn13",
        href: "https://catalog.example.org/isbn13/9780143127741",
      },
      {
        id: "catalog-isbn10",
        href: "https://catalog.example.org/isbn10/0143127748",
      },
    ]);
    expect(result.modernSingleHref).toBe(
      "https://catalog.example.org/isbn13/9798200707201",
    );
    expect(result.modernHasMenu).toBe(false);
  });

  it("renders ExternalLookupControl on Passed and Did not finish cards with distinct popover IDs", async () => {
    const result = await decisionsSession.evaluate<{
      rejectedControlsId: string | null;
      dnfControlsId: string | null;
      rejectedLinks: Array<{ id: string | null; href: string | null }>;
      dnfLinks: Array<{ id: string | null; href: string | null }>;
    }>(`(async () => {
      await window.__decisionsHarness.goToDecisions();
      for (let i = 0; i < 40 && !document.querySelector('[data-book-card="501"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }

      const rejectedCard = document.querySelector('[data-book-card="501"]');
      const dnfCard = document.querySelector('[data-book-card="502"]');

      const rejectedTrigger = rejectedCard?.querySelector('button[data-card-action="external-lookup-menu"]');
      const dnfTrigger = dnfCard?.querySelector('button[data-card-action="external-lookup-menu"]');

      const rejectedControlsId = rejectedTrigger?.getAttribute('aria-controls') ?? null;
      const dnfControlsId = dnfTrigger?.getAttribute('aria-controls') ?? null;

      rejectedTrigger?.click();
      await new Promise((r) => setTimeout(r, 30));
      const rejectedPanel = rejectedControlsId ? document.getElementById(rejectedControlsId) : null;
      const rejectedLinks = Array.from(rejectedPanel?.querySelectorAll('a[data-external-lookup-item]') ?? []).map((a) => ({
        id: a.getAttribute('data-external-lookup-item'),
        href: a.getAttribute('href'),
      }));
      rejectedTrigger?.click();
      await new Promise((r) => setTimeout(r, 20));

      dnfTrigger?.click();
      await new Promise((r) => setTimeout(r, 30));
      const dnfPanel = dnfControlsId ? document.getElementById(dnfControlsId) : null;
      const dnfLinks = Array.from(dnfPanel?.querySelectorAll('a[data-external-lookup-item]') ?? []).map((a) => ({
        id: a.getAttribute('data-external-lookup-item'),
        href: a.getAttribute('href'),
      }));

      return {
        rejectedControlsId,
        dnfControlsId,
        rejectedLinks,
        dnfLinks,
      };
    })()`);

    expect(result.rejectedControlsId).toBe("external-lookup-panel-rejected-501");
    expect(result.dnfControlsId).toBe("external-lookup-panel-dnf-502");
    expect(result.rejectedControlsId).not.toBe(result.dnfControlsId);
    expect(result.rejectedLinks).toEqual([
      {
        id: "worldcat",
        href: "https://search.worldcat.org/search?q=Hyperion%20Dan%20Simmons",
      },
      {
        id: "catalog-isbn13",
        href: "https://catalog.example.org/isbn13/9780553283686",
      },
    ]);
    expect(result.dnfLinks).toEqual([
      {
        id: "worldcat",
        href: "https://search.worldcat.org/search?q=Gnomon%20Nick%20Harkaway",
      },
      {
        id: "catalog-isbn13",
        href: "https://catalog.example.org/isbn13/9781524732097",
      },
    ]);
  });
});
