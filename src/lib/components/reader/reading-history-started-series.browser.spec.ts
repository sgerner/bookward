import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel started series section in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_started_series_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_StartedSeriesHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";

            const profiles = {
              alpha: { cacheKey: {}, sessionKey: {}, headers: { "x-test-profile": "alpha" } },
              beta: { cacheKey: {}, sessionKey: {}, headers: { "x-test-profile": "beta" } },
            };
            let activeProfile = $state<"alpha" | "beta">("alpha");
            const current = $derived(profiles[activeProfile]);

            (window as unknown as Record<string, unknown>).__switchProfile = (
              next: "alpha" | "beta",
            ) => {
              activeProfile = next;
            };
          </script>

          <main>
            <ReadingHistoryPanel
              cacheKey={current.cacheKey}
              sessionKey={current.sessionKey}
              isOpen={true}
              serverHistory={[]}
              decisionsSearch=""
              browserTimeZone="UTC"
              profileHeaders={current.headers}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
              onOpenSeriesInView={(view, seriesName) => {
                const calls = ((window as unknown as Record<string, unknown>).__openSeriesCalls ?? []) as Array<{ view: string; seriesName: string }>;
                calls.push({ view, seriesName });
                (window as unknown as Record<string, unknown>).__openSeriesCalls = calls;
              }}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_started_series_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_StartedSeriesHost.svelte";

          const historyItems = [
            {
              id: 1,
              title: "Nona the Ninth (The Locked Tomb, #3)",
              author: "Tamsyn Muir",
              additional_authors: "",
              rating: 4.5,
              read_at: "2026-02-14",
              source: "manual",
              created_at: "2026-02-14T12:00:00Z",
              series_label: "The Locked Tomb #3",
              series_name: "The Locked Tomb",
              series_volume: "3",
              series_key: "the locked tomb",
              rank_score: null,
              algorithm_score: 94,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 2,
              title: "A Closed and Common Orbit (Wayfarers, #2)",
              author: "Becky Chambers",
              additional_authors: "",
              rating: 5,
              read_at: "2025-11-08",
              source: "manual",
              created_at: "2025-11-08T12:00:00Z",
              series_label: "Wayfarers #2",
              series_name: "Wayfarers",
              series_volume: "2",
              series_key: "wayfarers",
              rank_score: null,
              algorithm_score: 92,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 3,
              title: "Piranesi",
              author: "Susanna Clarke",
              additional_authors: "",
              rating: 4,
              read_at: "2025-05-01",
              source: "manual",
              created_at: "2025-05-01T12:00:00Z",
              series_label: null,
              series_name: null,
              series_volume: null,
              series_key: null,
              rank_score: null,
              algorithm_score: 89,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          const betaHistoryItems = [
            {
              id: 10,
              title: "The Fifth Season (The Broken Earth, #1)",
              author: "N. K. Jemisin",
              additional_authors: "",
              rating: 5,
              read_at: "2026-01-10",
              source: "manual",
              created_at: "2026-01-10T12:00:00Z",
              series_label: "The Broken Earth #1",
              series_name: "The Broken Earth",
              series_volume: "1",
              series_key: "the broken earth",
              rank_score: null,
              algorithm_score: 96,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          const startedSeriesItems = [
            {
              series_key: "the locked tomb",
              display_name: "The Locked Tomb",
              author: "Tamsyn Muir",
              read_volumes: ["1", "3"],
              latest_volume: "3",
              missing_volumes: ["2"],
              entries: [
                {
                  title: "Prequel Tale (The Locked Tomb, #0.5)",
                  volume: "0.5",
                  role: "novella",
                  status: "read",
                  first_publication_year: 2023,
                },
                {
                  title: "Gideon the Ninth (The Locked Tomb, #1)",
                  volume: "1",
                  role: "core",
                  status: "read",
                  first_publication_year: 2019,
                },
                {
                  title: "Nona the Ninth (The Locked Tomb, #3)",
                  volume: "3",
                  role: "core",
                  status: "read",
                  first_publication_year: 2022,
                },
                {
                  title: "Alecto the Ninth (The Locked Tomb, #4)",
                  volume: "4",
                  role: "core",
                  status: "candidate",
                  first_publication_year: null,
                },
              ],
              read_count: 2,
              discover_count: 1,
              shortlist_count: 0,
              upcoming_count: 1,
              next_candidate_title: "Alecto the Ninth (The Locked Tomb, #4)",
              next_candidate_volume: "4",
            },
            {
              series_key: "wayfarers",
              display_name: "Wayfarers",
              author: "Becky Chambers",
              read_volumes: ["1-3"],
              latest_volume: "1-3",
              missing_volumes: [],
              entries: [
                {
                  title: "Wayfarers Omnibus (Wayfarers, #1-3)",
                  volume: "1-3",
                  role: "omnibus",
                  status: "read",
                  first_publication_year: 2018,
                },
                {
                  title: "The Galaxy, and the Ground Within (Wayfarers, #4)",
                  volume: "4",
                  role: "core",
                  status: "candidate",
                  first_publication_year: 2021,
                },
              ],
              read_count: 1,
              discover_count: 1,
              shortlist_count: 1,
              upcoming_count: 0,
              next_candidate_title: "Record of a Spaceborn Few (Wayfarers, #3)",
              next_candidate_volume: "3",
            },
          ];

          const betaStartedSeriesItems = [
            {
              series_key: "the broken earth",
              display_name: "The Broken Earth",
              author: "N. K. Jemisin",
              read_volumes: ["1"],
              latest_volume: "1",
              read_count: 1,
              discover_count: 1,
              shortlist_count: 0,
              upcoming_count: 0,
              next_candidate_title: "The Obelisk Gate",
              next_candidate_volume: "2",
            },
          ];

          const win = window as unknown as Record<string, unknown>;
          win.__startedSeriesMode = "ok";
          win.__startedSeriesRequests = [] as Array<string>;

          window.fetch = async (input, init) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            const headers = new Headers(init?.headers);
            const profile = headers.get("x-test-profile") ?? "alpha";
            if (url.includes("/api/reading-history/started-series")) {
              (win.__startedSeriesRequests as Array<string>).push(profile);
              const mode = win.__startedSeriesMode as string;
              if (mode === "http-error") {
                return new Response(
                  JSON.stringify({ message: "Started series service unavailable." }),
                  {
                    status: 503,
                    headers: { "content-type": "application/json" },
                  },
                );
              }
              if (mode === "network-error") {
                throw new TypeError("Failed to fetch");
              }
              const items = profile === "beta" ? betaStartedSeriesItems : startedSeriesItems;
              return new Response(JSON.stringify({ items }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            if (url.includes("/api/reading-history")) {
              const items = profile === "beta" ? betaHistoryItems : historyItems;
              return new Response(JSON.stringify({ items }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }
            return new Response(JSON.stringify({ message: "Not found" }), { status: 404 });
          };

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("renders collapsible Started series card, filters reads by series_key, clears filter, and fires Discover/Shortlist actions", async () => {
    const initialState = await session.evaluate<{
      hasSection: boolean;
      countText: string;
      rows: Array<string | null>;
      titles: Array<string | undefined>;
    }>(`(async () => {
      for (let i = 0; i < 40 && !document.querySelector('[data-started-series-section]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      return {
        hasSection: Boolean(document.querySelector('[data-started-series-section]')),
        countText: document.querySelector('[data-started-series-count]')?.textContent?.trim() ?? '',
        rows: Array.from(document.querySelectorAll('[data-started-series-row]')).map((el) => el.getAttribute('data-started-series-row')),
        titles: Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim()),
      };
    })()`);

    expect(initialState.hasSection).toBe(true);
    expect(initialState.countText).toBe("2 series in progress");
    expect(initialState.rows).toEqual(["the locked tomb", "wayfarers"]);
    expect(initialState.titles).toHaveLength(3);

    const filteredState = await session.evaluate<{
      titles: Array<string | undefined>;
      activeBarText: string;
    }>(`(async () => {
      document.querySelector('[data-started-series-select="the locked tomb"]').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        titles: Array.from(document.querySelectorAll('section[aria-label="Read books"] article h2')).map((el) => el.textContent?.trim()),
        activeBarText: document.querySelector('[data-reading-history-active-series-bar]')?.textContent?.trim() ?? '',
      };
    })()`);

    expect(filteredState.titles).toEqual([
      "Nona the Ninth (The Locked Tomb, #3)",
    ]);
    expect(filteredState.activeBarText).toContain("The Locked Tomb");

    // The filtering row offers the way back to the matching books.
    const shown = await session.evaluate<{ label: string; onBooks: boolean }>(`(async () => {
      document.getElementById('reading-history-tab-stats').click();
      await new Promise((r) => setTimeout(r, 30));
      const button = document.querySelector('[data-show-series-books="the locked tomb"]');
      const label = button.textContent.replace(/\\s+/g, ' ').trim();
      button.click();
      await new Promise((r) => setTimeout(r, 30));
      return { label, onBooks: !document.querySelector('[data-history-books]').hidden };
    })()`);
    expect(shown).toEqual({ label: "Show 1 book", onBooks: true });

    const afterClear = await session.evaluate<{
      titleCount: number;
      openCalls: Array<{ view: string; seriesName: string }>;
      expanded: string | null;
      hasBody: boolean;
    }>(`(async () => {
      document.querySelector('[data-clear-started-series-filter]').click();
      await new Promise((r) => setTimeout(r, 30));
      const titleCount = document.querySelectorAll('section[aria-label="Read books"] article h2').length;
      document.querySelector('[data-started-series-discover="the locked tomb"]').click();
      document.querySelector('[data-started-series-shortlist="wayfarers"]').click();
      document.getElementById('reading-history-started-series-toggle').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        titleCount,
        openCalls: window.__openSeriesCalls ?? [],
        expanded: document.getElementById('reading-history-started-series-toggle')?.getAttribute('aria-expanded') ?? null,
        hasBody: Boolean(document.getElementById('reading-history-started-series-body')),
      };
    })()`);

    expect(afterClear.titleCount).toBe(3);
    expect(afterClear.openCalls).toEqual([
      { view: "discover", seriesName: "The Locked Tomb" },
      { view: "saved", seriesName: "Wayfarers" },
    ]);
    expect(afterClear.expanded).toBe("false");
    expect(afterClear.hasBody).toBe(false);
  });

  it("re-fetches and displays Started series when switching away from and back to a cached profile", async () => {
    const result = await session.evaluate<{
      betaRows: Array<string | null>;
      restoredAlphaRows: Array<string | null>;
      requestSequence: Array<string>;
    }>(`(async () => {
      // Re-expand started series if collapsed from previous test
      const toggle = document.getElementById('reading-history-started-series-toggle');
      if (toggle && toggle.getAttribute('aria-expanded') === 'false') {
        toggle.click();
        await new Promise((r) => setTimeout(r, 20));
      }
      window.__startedSeriesMode = 'ok';
      window.__startedSeriesRequests = [];
      window.__switchProfile('beta');
      for (let i = 0; i < 40 && !document.querySelector('[data-started-series-row="the broken earth"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const betaRows = Array.from(document.querySelectorAll('[data-started-series-row]')).map((el) =>
        el.getAttribute('data-started-series-row'),
      );

      // Switch back to cached alpha profile (readingHistoryState is already "ready")
      window.__switchProfile('alpha');
      for (let i = 0; i < 40 && !document.querySelector('[data-started-series-row="the locked tomb"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const restoredAlphaRows = Array.from(document.querySelectorAll('[data-started-series-row]')).map((el) =>
        el.getAttribute('data-started-series-row'),
      );
      return {
        betaRows,
        restoredAlphaRows,
        requestSequence: [...window.__startedSeriesRequests],
      };
    })()`);

    expect(result.betaRows).toEqual(["the broken earth"]);
    expect(result.restoredAlphaRows).toEqual(["the locked tomb", "wayfarers"]);
    expect(result.requestSequence).toEqual(["beta", "alpha"]);
  });

  it("shows an accessible InlineAlert with Retry on HTTP error and network failure and recovers on click", async () => {
    const httpErrorResult = await session.evaluate<{
      hasSection: boolean;
      alertText: string;
      hasRetryButton: boolean;
      recoveredRows: Array<string | null>;
    }>(`(async () => {
      window.__startedSeriesMode = 'http-error';
      window.__switchProfile('beta');
      for (let i = 0; i < 40 && !document.querySelector('[data-started-series-section] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const section = document.querySelector('[data-started-series-section]');
      const alert = section?.querySelector('[role="alert"]');
      const retry = section?.querySelector('[data-started-series-retry]');
      const snapshot = {
        hasSection: Boolean(section),
        alertText: alert?.textContent?.trim() ?? '',
        hasRetryButton: Boolean(retry),
      };

      window.__startedSeriesMode = 'ok';
      retry?.click();
      for (let i = 0; i < 40 && !document.querySelector('[data-started-series-row="the broken earth"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const recoveredRows = Array.from(document.querySelectorAll('[data-started-series-row]')).map((el) =>
        el.getAttribute('data-started-series-row'),
      );
      return { ...snapshot, recoveredRows };
    })()`);

    expect(httpErrorResult.hasSection).toBe(true);
    expect(httpErrorResult.alertText).toContain("Started series service unavailable.");
    expect(httpErrorResult.hasRetryButton).toBe(true);
    expect(httpErrorResult.recoveredRows).toEqual(["the broken earth"]);

    const networkErrorResult = await session.evaluate<{
      hasSection: boolean;
      alertText: string;
      hasRetryButton: boolean;
      recoveredRows: Array<string | null>;
    }>(`(async () => {
      window.__startedSeriesMode = 'network-error';
      window.__switchProfile('alpha');
      for (let i = 0; i < 40 && !document.querySelector('[data-started-series-section] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const section = document.querySelector('[data-started-series-section]');
      const alert = section?.querySelector('[role="alert"]');
      const retry = section?.querySelector('[data-started-series-retry]');
      const snapshot = {
        hasSection: Boolean(section),
        alertText: alert?.textContent?.trim() ?? '',
        hasRetryButton: Boolean(retry),
      };

      window.__startedSeriesMode = 'ok';
      retry?.click();
      for (let i = 0; i < 40 && !document.querySelector('[data-started-series-row="the locked tomb"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const recoveredRows = Array.from(document.querySelectorAll('[data-started-series-row]')).map((el) =>
        el.getAttribute('data-started-series-row'),
      );
      return { ...snapshot, recoveredRows };
    })()`);

    expect(networkErrorResult.hasSection).toBe(true);
    expect(networkErrorResult.alertText).toContain("Started series could not be loaded.");
    expect(networkErrorResult.hasRetryButton).toBe(true);
    expect(networkErrorResult.recoveredRows).toEqual(["the locked tomb", "wayfarers"]);
  });

  it("renders missing-volume gap badges, role labels, and toggles volume vs publication order without extra fetches", async () => {
    const result = await session.evaluate<{
      lockedGapText: string;
      wayfarersHasGap: boolean;
      lockedRoles: Array<string | undefined>;
      wayfarersRoles: Array<string | undefined>;
      initialOrder: Array<string | undefined>;
      publicationOrder: Array<string | undefined>;
      restoredVolumeOrder: Array<string | undefined>;
      pubPressed: string | null;
      volPressedAfterRestore: string | null;
      fetchCountDelta: number;
    }>(`(async () => {
      const toggle = document.getElementById('reading-history-started-series-toggle');
      if (toggle && toggle.getAttribute('aria-expanded') === 'false') {
        toggle.click();
        await new Promise((r) => setTimeout(r, 25));
      }
      const lockedGapText =
        document.querySelector('[data-started-series-gap-badge="the locked tomb"]')?.textContent?.trim() ?? '';
      const wayfarersHasGap = Boolean(
        document.querySelector('[data-started-series-gap-badge="wayfarers"]'),
      );
      const readTitles = (key) =>
        Array.from(
          document.querySelectorAll(\`[data-started-series-entry="\${key}"] [data-started-series-entry-title]\`),
        ).map((el) => el.textContent?.trim());
      const readRoles = (key) =>
        Array.from(
          document.querySelectorAll(\`[data-started-series-entry="\${key}"] [data-started-series-entry-role]\`),
        ).map((el) => el.textContent?.trim());

      const lockedRoles = readRoles('the locked tomb');
      const wayfarersRoles = readRoles('wayfarers');
      const initialOrder = readTitles('the locked tomb');

      const fetchesBefore = (window.__startedSeriesRequests ?? []).length;
      const pubBtn = document.querySelector('[data-started-series-sort-publication="the locked tomb"]');
      pubBtn?.click();
      await new Promise((r) => setTimeout(r, 25));
      const publicationOrder = readTitles('the locked tomb');
      const pubPressed = pubBtn?.getAttribute('aria-pressed') ?? null;

      const volBtn = document.querySelector('[data-started-series-sort-volume="the locked tomb"]');
      volBtn?.click();
      await new Promise((r) => setTimeout(r, 25));
      const restoredVolumeOrder = readTitles('the locked tomb');
      const volPressedAfterRestore = volBtn?.getAttribute('aria-pressed') ?? null;
      const fetchesAfter = (window.__startedSeriesRequests ?? []).length;

      return {
        lockedGapText,
        wayfarersHasGap,
        lockedRoles,
        wayfarersRoles,
        initialOrder,
        publicationOrder,
        restoredVolumeOrder,
        pubPressed,
        volPressedAfterRestore,
        fetchCountDelta: fetchesAfter - fetchesBefore,
      };
    })()`);

    expect(result.lockedGapText).toBe("Missing #2");
    expect(result.wayfarersHasGap).toBe(false);
    expect(result.lockedRoles).toEqual(["Novella", "Core", "Core", "Core"]);
    expect(result.wayfarersRoles).toEqual(["Omnibus", "Core"]);
    expect(result.initialOrder).toEqual([
      "Prequel Tale (The Locked Tomb, #0.5)",
      "Gideon the Ninth (The Locked Tomb, #1)",
      "Nona the Ninth (The Locked Tomb, #3)",
      "Alecto the Ninth (The Locked Tomb, #4)",
    ]);
    // Publication order: 2019 (#1), 2022 (#3), 2023 (#0.5), undated (#4) at the end
    expect(result.publicationOrder).toEqual([
      "Gideon the Ninth (The Locked Tomb, #1)",
      "Nona the Ninth (The Locked Tomb, #3)",
      "Prequel Tale (The Locked Tomb, #0.5)",
      "Alecto the Ninth (The Locked Tomb, #4)",
    ]);
    expect(result.pubPressed).toBe("true");
    expect(result.restoredVolumeOrder).toEqual(result.initialOrder);
    expect(result.volPressedAfterRestore).toBe("true");
    expect(result.fetchCountDelta).toBe(0);
  });
});
