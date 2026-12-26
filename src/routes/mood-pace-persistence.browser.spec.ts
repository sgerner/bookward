import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Discover and Shortlist mood/pace/strictness URL persistence", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];

  async function waitForCondition(expression: string, label: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + 5000;
      while (Date.now() < deadline) {
        if (${expression}) return true;
        await new Promise((resolve) => setTimeout(resolve, 20));
      }
      return Boolean(${expression});
    })()`);
    expect(ok, `Timed out waiting for: ${label}`).toBe(true);
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_mood_pace_persistence_entry.svelte.ts",
      files: {
        "src/routes/__virtual_mood_pace_persistence_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const makeBook = (
            id: number,
            title: string,
            status: "recommended" | "saved",
            moods: string[],
            pace: "slow" | "medium" | "fast",
          ) => ({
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
            moods,
            pace,
            series_label: null,
            score: 94 - id,
            metadata_confidence: 0.95,
            explanation: ["High reader affinity"],
            reason: "High reader affinity",
            status,
            recommendation_run_id: "run-ssr-1",
          });

          const buildReaderData = (overrides: Record<string, unknown> = {}) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-mood-persist-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-ssr-1",
            books: [
              makeBook(101, "Discover Dark Fast", "recommended", ["dark", "tense"], "fast"),
              makeBook(102, "Discover Cozy Slow", "recommended", ["hopeful"], "slow"),
              makeBook(201, "Shortlist Exact Match", "saved", ["dark", "mysterious"], "slow"),
              makeBook(202, "Shortlist Partial Match", "saved", ["dark"], "fast"),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Science Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: 2,
            candidateCount: 4,
            acceptedCandidateCount: 4,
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
            ...overrides,
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(
            overrides: Record<string, unknown> = {},
            mountUrl = "http://bookward.test/",
          ) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildReaderData(overrides);
            window.history.replaceState({}, "", mountUrl);
            setHarnessPage({
              url: new URL(mountUrl),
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

          Object.assign(window, {
            __flush: flushSync,
            __mountReader: mountReader,
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          if (req.url.pathname !== "/api/recommendations") return null;
          recommendationsRequests.push(req.url.search);
          return {
            status: 200,
            body: JSON.stringify({ items: [], has_more: false }),
          };
        },
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  const lastRequest = () =>
    new URLSearchParams(recommendationsRequests.at(-1) ?? "");

  it("persists Discover moods, pace, and strictness in the URL, survives refresh and back/forward, and clears cleanly", async () => {
    recommendationsRequests.length = 0;
    await session.evaluate(`window.__mountReader({}, "http://bookward.test/")`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-discover-mood-pace-disclosure]'))`,
      "Discover mood & pace disclosure",
    );

    // Open Discover disclosure and select dark mood, fast pace, and exact strictness.
    await session.evaluate(`(() => {
      const details = document.querySelector('[data-discover-mood-pace-disclosure]');
      details.open = true;
      document.querySelector('[data-discover-mood-pill="dark"]').click();
      document.querySelector('[data-discover-pace-pill="fast"]').click();
      const slider = document.querySelector('#discover-mood-strictness');
      slider.value = "2";
      slider.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await expect
      .poll(() => session.evaluate<string>(`window.location.search`))
      .toBe("?mood=dark&pace=fast&mood_strictness=exact");
    await expect
      .poll(() => ({
        moods: lastRequest().getAll("mood"),
        pace: lastRequest().get("pace"),
        strictness: lastRequest().get("mood_strictness"),
      }))
      .toEqual({
        moods: ["dark"],
        pace: "fast",
        strictness: "exact",
      });

    // Simulate a full page refresh at the persisted URL.
    const refreshedUrl = await session.evaluate<string>(`window.location.href`);
    await session.evaluate(
      `window.__mountReader({}, ${JSON.stringify(refreshedUrl)})`,
    );
    await waitForCondition(
      `Boolean(document.querySelector('#discover-mood-strictness'))`,
      "Discover strictness slider after refresh",
    );
    const afterRefresh = await session.evaluate<{
      darkPressed: string | null;
      fastPressed: string | null;
      sliderValue: string;
    }>(`(() => ({
      darkPressed: document.querySelector('[data-discover-mood-pill="dark"]')?.getAttribute("aria-pressed") ?? null,
      fastPressed: document.querySelector('[data-discover-pace-pill="fast"]')?.getAttribute("aria-pressed") ?? null,
      sliderValue: document.querySelector('#discover-mood-strictness')?.value ?? "",
    }))()`);
    expect(afterRefresh).toEqual({
      darkPressed: "true",
      fastPressed: "true",
      sliderValue: "2",
    });

    // Clear Discover filters and confirm URL and UI reset to defaults.
    await session.evaluate(`(() => {
      const clearBtn = Array.from(document.querySelectorAll("button")).find((btn) =>
        btn.textContent?.trim() === "Clear filters"
      );
      clearBtn?.click();
    })()`);
    await expect
      .poll(() => session.evaluate<string>(`window.location.search`))
      .toBe("");
    const afterClear = await session.evaluate<{
      darkPressed: string | null;
      fastPressed: string | null;
      sliderValue: string;
    }>(`(() => ({
      darkPressed: document.querySelector('[data-discover-mood-pill="dark"]')?.getAttribute("aria-pressed") ?? null,
      fastPressed: document.querySelector('[data-discover-pace-pill="fast"]')?.getAttribute("aria-pressed") ?? null,
      sliderValue: document.querySelector('#discover-mood-strictness')?.value ?? "",
    }))()`);
    expect(afterClear).toEqual({
      darkPressed: "false",
      fastPressed: "false",
      sliderValue: "0",
    });

    // Simulate browser back/forward (popstate) restoring Discover filters and then clearing them again.
    await session.evaluate(`(() => {
      window.history.pushState({}, "", "http://bookward.test/?mood=tense&pace=slow&mood_strictness=balanced");
      window.dispatchEvent(new PopStateEvent("popstate"));
    })()`);
    await waitForCondition(
      `document.querySelector('[data-discover-mood-pill="tense"]')?.getAttribute("aria-pressed") === "true"`,
      "Discover tense mood restored via popstate",
    );
    const afterBack = await session.evaluate<{
      tensePressed: string | null;
      slowPressed: string | null;
      sliderValue: string;
    }>(`(() => ({
      tensePressed: document.querySelector('[data-discover-mood-pill="tense"]')?.getAttribute("aria-pressed") ?? null,
      slowPressed: document.querySelector('[data-discover-pace-pill="slow"]')?.getAttribute("aria-pressed") ?? null,
      sliderValue: document.querySelector('#discover-mood-strictness')?.value ?? "",
    }))()`);
    expect(afterBack).toEqual({
      tensePressed: "true",
      slowPressed: "true",
      sliderValue: "1",
    });
  });

  it("preserves exact Shortlist strictness across refresh, keeps Discover and Shortlist independent on navigation, and clears Shortlist URL params", async () => {
    // Load Shortlist directly from a shared exact URL.
    await session.evaluate(
      `window.__mountReader({}, "http://bookward.test/?view=saved&mood=dark&mood=mysterious&pace=slow&mood_strictness=exact")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector('#shortlist-mood-strictness'))`,
      "Shortlist strictness slider on direct load",
    );

    // Exact strictness must NOT degrade to flexible: only the exact-matching book is shown.
    const shortlistState = await session.evaluate<{
      sliderValue: string;
      titles: string[];
    }>(`(() => ({
      sliderValue: document.querySelector('#shortlist-mood-strictness')?.value ?? "",
      titles: Array.from(document.querySelectorAll('#main-content article h2')).map((el) => el.textContent?.trim() ?? ""),
    }))()`);
    expect(shortlistState.sliderValue).toBe("2");
    expect(shortlistState.titles).toEqual(["Shortlist Exact Match"]);

    // Navigate to Discover via the top nav tab: Discover starts clean and does not inherit Shortlist's filters.
    await session.evaluate(`(() => {
      const discoverTab = Array.from(document.querySelectorAll('nav a, nav button')).find((el) =>
        el.textContent?.trim().startsWith("Discover")
      );
      discoverTab?.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-discover-mood-pace-disclosure]'))`,
      "Discover view after tab switch",
    );
    expect(await session.evaluate<string>(`window.location.search`)).toBe("");
    const discoverState = await session.evaluate<{
      darkPressed: string | null;
      sliderValue: string;
    }>(`(() => ({
      darkPressed: document.querySelector('[data-discover-mood-pill="dark"]')?.getAttribute("aria-pressed") ?? null,
      sliderValue: document.querySelector('#discover-mood-strictness')?.value ?? "",
    }))()`);
    expect(discoverState).toEqual({
      darkPressed: "false",
      sliderValue: "0",
    });

    // Switch back to Shortlist: Shortlist's exact filters are still intact in both UI and URL.
    await session.evaluate(`(() => {
      const shortlistTab = Array.from(document.querySelectorAll('nav a, nav button')).find((el) =>
        el.textContent?.trim().startsWith("Shortlist")
      );
      shortlistTab?.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('#shortlist-mood-strictness'))`,
      "Shortlist view restored after tab switch",
    );
    expect(await session.evaluate<string>(`window.location.search`)).toBe(
      "?view=saved&mood=dark&mood=mysterious&pace=slow&mood_strictness=exact",
    );

    // Clear Shortlist filters: URL strips mood, pace, and mood_strictness and both books appear.
    await session.evaluate(`(() => {
      const clearBtn = Array.from(document.querySelectorAll("button")).find((btn) =>
        btn.textContent?.trim() === "Clear filters"
      );
      clearBtn?.click();
    })()`);
    await expect
      .poll(() => session.evaluate<string>(`window.location.search`))
      .toBe("?view=saved");
    const afterShortlistClear = await session.evaluate<string[]>(`
      Array.from(document.querySelectorAll('#main-content article h2')).map((el) => el.textContent?.trim() ?? "")
    `);
    expect(afterShortlistClear).toEqual([
      "Shortlist Exact Match",
      "Shortlist Partial Match",
    ]);
  });
});
