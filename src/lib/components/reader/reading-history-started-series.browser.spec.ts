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

            const cacheKey = {};
            const sessionKey = {};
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

          const startedSeriesItems = [
            {
              series_key: "the locked tomb",
              display_name: "The Locked Tomb",
              author: "Tamsyn Muir",
              read_volumes: ["1", "3"],
              latest_volume: "3",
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
              read_volumes: ["2"],
              latest_volume: "2",
              read_count: 1,
              discover_count: 1,
              shortlist_count: 1,
              upcoming_count: 0,
              next_candidate_title: "Record of a Spaceborn Few (Wayfarers, #3)",
              next_candidate_volume: "3",
            },
          ];

          window.fetch = async (input) => {
            const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
            if (url.includes("/api/reading-history/started-series")) {
              return new Response(JSON.stringify({ items: startedSeriesItems }), {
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
              return new Response(JSON.stringify({ items: historyItems }), {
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
});
