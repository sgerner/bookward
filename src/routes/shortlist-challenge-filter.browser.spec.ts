import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

function readMultipartField(raw: string | undefined, name: string): string {
  if (!raw) return "";
  const match = raw.match(new RegExp(`name="${name}"\\r?\\n\\r?\\n([^\\r\\n]+)`));
  if (match) return match[1];
  const params = new URLSearchParams(raw);
  return params.get(name) ?? "";
}

describe("Shortlist challenge filter, prompt badges, and open prompt search links", () => {
  let session: CdpBrowserSession;

  let prompt203Assigned = false;

  const makeChallenges = () => [
    {
      id: 10,
      title: "2026 Bingo",
      year: "2026",
      description: "",
      archived: false,
      layout_mode: "bingo",
      grid_size: 3,
      free_center: true,
      total_prompts: 3,
      completed_prompts: 1,
      planned_prompts: prompt203Assigned ? 2 : 1,
      duplicate_read_ids: [],
      duplicate_candidate_ids: [],
      bingo: {
        grid_size: 3,
        completed_rows: [],
        completed_cols: [],
        main_diagonal: false,
        anti_diagonal: false,
        total_bingos: 0,
        blackout: false,
      },
      prompts: [
        {
          id: 100,
          challenge_id: 10,
          title: "Winter World",
          position: 0,
          is_free_space: false,
          row: 0,
          col: 0,
          candidate_id: 201,
          read_id: null,
          status: "planned",
          completed: false,
          planned_book: {
            id: 201,
            title: "The Left Hand of Darkness",
            author: "Ursula K. Le Guin",
            status: "saved",
          },
          completed_book: null,
        },
        {
          id: 101,
          challenge_id: 10,
          title: "Translated Novel",
          position: 1,
          is_free_space: false,
          row: 0,
          col: 1,
          candidate_id: prompt203Assigned ? 203 : null,
          read_id: null,
          status: prompt203Assigned ? "planned" : "open",
          completed: false,
          planned_book: prompt203Assigned
            ? {
                id: 203,
                title: "The Memory Police",
                author: "Yoko Ogawa",
                status: "saved",
              }
            : null,
          completed_book: null,
        },
        {
          id: 102,
          challenge_id: 10,
          title: "Free Space",
          position: 4,
          is_free_space: true,
          row: 1,
          col: 1,
          candidate_id: null,
          read_id: null,
          status: "completed",
          completed: true,
          planned_book: null,
          completed_book: null,
        },
      ],
    },
    {
      id: 11,
      title: "Summer List",
      year: "2026",
      description: "",
      archived: false,
      layout_mode: "list",
      grid_size: null,
      free_center: false,
      total_prompts: 2,
      completed_prompts: 0,
      planned_prompts: 1,
      duplicate_read_ids: [],
      duplicate_candidate_ids: [],
      bingo: null,
      prompts: [
        {
          id: 110,
          challenge_id: 11,
          title: "Short Novel",
          position: 0,
          is_free_space: false,
          candidate_id: 201,
          read_id: null,
          status: "planned",
          completed: false,
          planned_book: {
            id: 201,
            title: "The Left Hand of Darkness",
            author: "Ursula K. Le Guin",
            status: "saved",
          },
          completed_book: null,
        },
        {
          id: 111,
          challenge_id: 11,
          title: "Island Mystery",
          position: 1,
          is_free_space: false,
          candidate_id: null,
          read_id: null,
          status: "open",
          completed: false,
          planned_book: null,
          completed_book: null,
        },
      ],
    },
    {
      id: 12,
      title: "2024 Archive",
      year: "2024",
      description: "",
      archived: true,
      layout_mode: "list",
      grid_size: null,
      free_center: false,
      total_prompts: 1,
      completed_prompts: 0,
      planned_prompts: 1,
      duplicate_read_ids: [],
      duplicate_candidate_ids: [],
      bingo: null,
      prompts: [
        {
          id: 120,
          challenge_id: 12,
          title: "Desert Classic",
          position: 0,
          is_free_space: false,
          candidate_id: 202,
          read_id: null,
          status: "planned",
          completed: false,
          planned_book: {
            id: 202,
            title: "Dune",
            author: "Frank Herbert",
            status: "saved",
          },
          completed_book: null,
        },
      ],
    },
  ];

  const makeShortlistBooks = () => [
    {
      id: 201,
      title: "The Left Hand of Darkness",
      author: "Ursula K. Le Guin",
      status: "saved",
    },
    {
      id: 202,
      title: "Dune",
      author: "Frank Herbert",
      status: "saved",
    },
    {
      id: 203,
      title: "The Memory Police",
      author: "Yoko Ogawa",
      status: "saved",
    },
  ];

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_shortlist_challenge_filter_entry.svelte.ts",
      files: {
        "src/routes/__virtual_shortlist_challenge_filter_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";
          import ReadingChallengesSection from "#lib/components/reader/ReadingChallengesSection.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const makeBook = (id: number, title: string, author: string, challengePrompts: unknown[]) => ({
            id,
            title,
            author,
            synopsis: "A speculative classic.",
            cover_url: "",
            source_url: "",
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "1994-01-01",
            published_kind: "published",
            genres: ["Sci-Fi"],
            series_label: null,
            score: 92,
            metadata_confidence: 0.95,
            explanation: ["Great fit"],
            reason: "Great fit",
            status: "saved",
            recommendation_run_id: "",
            challenge_prompts: challengePrompts,
          });

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-ch-filter-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: [
              makeBook(201, "The Left Hand of Darkness", "Ursula K. Le Guin", [
                { challenge_id: 10, challenge_title: "2026 Bingo", prompt_id: 100, prompt_title: "Winter World" },
                { challenge_id: 11, challenge_title: "Summer List", prompt_id: 110, prompt_title: "Short Novel" },
              ]),
              makeBook(202, "Dune", "Frank Herbert", []),
              makeBook(203, "The Memory Police", "Yoko Ogawa", []),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 0,
            shortlistCount: 3,
            candidateCount: 3,
            acceptedCandidateCount: 3,
            priorDecisionCount: 0,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: true,
              decisions: true,
              history: true,
              settings: true,
            },
            backupStatus: null,
            catalogQuality: null,
            digestDeliveries: [],
            digestReview: { requested: false, ids: [], books: [] },
            digestPreview: { requested: false, ids: [], books: [] },
            sources: [],
            readingChallenges: [],
            challengeShortlistBooks: [],
            readingChallengesLoaded: false,
            profile: {
              goodreads_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
              default_source_id: 1,
              default_source_enabled: 1,
              librar_url: "",
              librar_connected: 0,
              embedding_backend: "local",
              embedding_model: "hashing-768",
              embedding_url: "",
              embedding_api_key_set: false,
              nyt_api_key_set: false,
              google_books_api_key_set: false,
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
                minimum_score: 75,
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
              llm_rerank: {
                enabled: false,
                provider: "",
                api_url: "",
                model: "",
                api_key_set: false,
              },
              api_tokens: [],
            },
            initialSourcesView: null,
            initialSettingsView: null,
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function unmountActive() {
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            const target = document.getElementById("app")!;
            target.innerHTML = "";
          }

          function mountReader(initialHref: string, overrides: Record<string, unknown> = {}) {
            unmountActive();
            const target = document.getElementById("app")!;
            liveData.value = { ...buildReaderData(), ...overrides };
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

          function mountChallengesSection(challenges: unknown[], shortlistBooks: unknown[]) {
            unmountActive();
            const target = document.getElementById("app")!;
            const searchClicks: Array<{ targetView: string; promptTitle: string }> = [];
            (window as unknown as Record<string, unknown>).__searchClicks = searchClicks;
            activeMount = mount(ReadingChallengesSection, {
              target,
              props: {
                challenges: challenges as never,
                shortlistBooks: shortlistBooks as never,
                readBooks: [],
                defaultYear: "2026",
                profileId: "profile-ch-filter-1",
                activeView: "decisions",
                onSearchPrompt: (targetView: "saved" | "discover", promptTitle: string) => {
                  searchClicks.push({ targetView, promptTitle });
                },
              },
            });
            flushSync();
          }

          Object.assign(window, {
            __flush: flushSync,
            __goto: goto,
            __mountReader: mountReader,
            __mountChallengesSection: mountChallengesSection,
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          const jsonResponse = (payload: unknown) => ({
            status: 200,
            headers: { "content-type": "application/json; charset=utf-8" },
            body: JSON.stringify(payload),
          });
          if (req.url.pathname === "/api/challenges" && req.method === "GET") {
            return jsonResponse({
              challenges: makeChallenges(),
              shortlist_books: makeShortlistBooks(),
            });
          }
          if (req.url.pathname === "/api/lists" && req.method === "GET") {
            return jsonResponse({ lists: [] });
          }
          if (
            req.method === "POST" &&
            req.url.search.includes("/updateChallengePrompt")
          ) {
            const promptId = Number(readMultipartField(req.postData, "prompt_id"));
            const candidateId = Number(
              readMultipartField(req.postData, "candidate_id"),
            );
            if (promptId === 101 && candidateId === 203) {
              prompt203Assigned = true;
            }
            return jsonResponse({
              type: "success",
              status: 200,
              data: {
                message: "Prompt updated.",
                delta: {
                  readingChallenges: makeChallenges(),
                  challengeShortlistBooks: makeShortlistBooks(),
                },
              },
            });
          }
          if (req.method === "POST" && req.url.search.includes("/runSync")) {
            return jsonResponse({
              type: "success",
              status: 200,
              data: { message: "Refreshed.", reloadWorkspace: true },
            });
          }
          return null;
        },
      },
    );
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("renders prompt badges, filters shortlist by challenge, and updates badges live on prompt assignment", async () => {
    prompt203Assigned = false;

    const initialAny = await session.evaluate<{
      titles: string[];
      badge201: string;
      optionValues: string[];
    }>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      window.__mountReader("http://bookward.test/?view=saved&challenge=any");
      await waitFor(() => {
        const sel = document.querySelector('[data-shortlist-challenge-filter]');
        return Boolean(sel && sel.options.length >= 5);
      }, "challenge filter options");
      const titles = Array.from(document.querySelectorAll('article h2')).map((el) => el.textContent?.trim() ?? "");
      const badge201 = document.querySelector('[data-book-card-challenge-prompts="201"]')?.textContent?.replace(/\\s+/g, " ").trim() ?? "";
      const sel = document.querySelector('[data-shortlist-challenge-filter]');
      const optionValues = sel ? Array.from(sel.options).map((o) => o.value) : [];
      return { titles, badge201, optionValues };
    })()`);

    expect(initialAny.titles).toEqual(["The Left Hand of Darkness"]);
    expect(initialAny.badge201).toContain("Winter World");
    expect(initialAny.badge201).toContain("+1");
    // Archived challenge id 12 must NOT appear in options
    expect(initialAny.optionValues).toEqual(["", "any", "none", "10", "11"]);

    // Switch filter to "none": Book 202 (archived challenge only) and Book 203 (unassigned) appear, with no prompt badges
    const afterNone = await session.evaluate<{
      titles: string[];
      badges: number;
      href: string;
    }>(`(() => {
      const sel = document.querySelector('[data-shortlist-challenge-filter]');
      sel.value = "none";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();
      const titles = Array.from(document.querySelectorAll('article h2')).map((el) => el.textContent?.trim() ?? "");
      const badges = document.querySelectorAll('[data-book-card-challenge-prompts]').length;
      return { titles, badges, href: window.location.search };
    })()`);

    expect(afterNone.titles).toEqual(["Dune", "The Memory Police"]);
    expect(afterNone.badges).toBe(0);
    expect(afterNone.href).toContain("challenge=none");

    // Switch filter to specific active challenge "11" (Summer List): only Book 201 matches
    const afterSpecific = await session.evaluate<{
      titles: string[];
      href: string;
    }>(`(() => {
      const sel = document.querySelector('[data-shortlist-challenge-filter]');
      sel.value = "11";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();
      const titles = Array.from(document.querySelectorAll('article h2')).map((el) => el.textContent?.trim() ?? "");
      return { titles, href: window.location.search };
    })()`);

    expect(afterSpecific.titles).toEqual(["The Left Hand of Darkness"]);
    expect(afterSpecific.href).toContain("challenge=11");

    // Clear challenge filter to "" so all 3 books are visible, then assign Book 203 via Details modal
    const badge203 = await session.evaluate<string>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      const filterSel = document.querySelector('[data-shortlist-challenge-filter]');
      filterSel.value = "";
      filterSel.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();
      const btn = document.querySelector('button[aria-label="Details for The Memory Police"]');
      btn?.click();
      window.__flush();
      await waitFor(
        () =>
          Boolean(
            document.querySelector(
              'button[aria-label="Assign The Memory Police to a challenge prompt"]',
            ),
          ),
        "assign to prompt trigger",
      );
      document
        .querySelector(
          'button[aria-label="Assign The Memory Police to a challenge prompt"]',
        )
        ?.click();
      window.__flush();
      await waitFor(
        () =>
          Boolean(
            document.querySelector('[data-assign-prompt-submit="10-101"]'),
          ),
        "assign prompt submit button",
      );
      document.querySelector('[data-assign-prompt-submit="10-101"]')?.click();
      await waitFor(
        () => Boolean(document.querySelector('[data-book-card-challenge-prompts="203"]')),
        "live prompt badge for book 203",
      );
      return document.querySelector('[data-book-card-challenge-prompts="203"]')?.textContent?.replace(/\\s+/g, " ").trim() ?? "";
    })()`);
    expect(badge203).toContain("Translated Novel");
  });

  it("keeps the challenge filter when the workspace reloads", async () => {
    prompt203Assigned = false;

    const reload = await session.evaluate<{
      navigations: string[];
      search: string;
    }>(`(async () => {
      const navigations = [];
      let refreshed = 0;
      window.__mockGoto = (url) => { navigations.push(String(url)); };
      window.__mockRefreshAll = () => { refreshed += 1; };
      window.__mountReader("http://bookward.test/?view=saved&challenge=any");
      document.querySelector('button[aria-label="Refresh recommendations"]').click();
      for (let i = 0; i < 200 && !refreshed && !navigations.length; i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      delete window.__mockGoto;
      delete window.__mockRefreshAll;
      if (!refreshed && !navigations.length) throw new Error("no reload");
      return { navigations, search: window.location.search };
    })()`);

    // The reload target matches the current URL, so nothing navigates away.
    expect(reload.navigations).toEqual([]);
    expect(reload.search).toContain("challenge=any");
  });

  it("loads challenges when History opens on the Read tab", async () => {
    const loaded = await session.evaluate<boolean>(`(async () => {
      const requests = [];
      const realFetch = window.fetch;
      window.fetch = (input, init) => {
        requests.push(String(input instanceof Request ? input.url : input));
        return realFetch(input, init);
      };
      window.__mountReader("http://bookward.test/?view=decisions&filter=read", {
        hydrated: { discover: false, saved: false, decisions: false, history: false },
      });
      for (let i = 0; i < 100; i++) {
        if (requests.some((url) => url.includes("/api/challenges"))) break;
        await new Promise((r) => setTimeout(r, 20));
      }
      window.fetch = realFetch;
      return requests.some((url) => url.includes("/api/challenges"));
    })()`);

    expect(loaded).toBe(true);
  });

  it("renders open prompt Find in Shortlist and Find in Discover links on bingo squares and list prompts", async () => {
    prompt203Assigned = false;
    const challenges = makeChallenges();
    const shortlistBooks = makeShortlistBooks();

    await session.evaluate(
      `window.__mountChallengesSection(${JSON.stringify(challenges)}, ${JSON.stringify(shortlistBooks)});`,
    );

    // Expand the reading challenges section
    await session.evaluate(`(() => {
      const toggle = document.querySelector('[data-reading-challenges-toggle]');
      toggle?.click();
      window.__flush();
    })()`);

    const linkAudit = await session.evaluate<{
      shortlistIds: string[];
      discoverIds: string[];
      bingoShortlistHref: string;
      bingoDiscoverHref: string;
      listShortlistHref: string;
      listDiscoverHref: string;
    }>(`(() => {
      const shortlistEls = Array.from(document.querySelectorAll('[data-prompt-find-shortlist]'));
      const discoverEls = Array.from(document.querySelectorAll('[data-prompt-find-discover]'));
      return {
        shortlistIds: shortlistEls.map((el) => el.getAttribute("data-prompt-find-shortlist") ?? ""),
        discoverIds: discoverEls.map((el) => el.getAttribute("data-prompt-find-discover") ?? ""),
        bingoShortlistHref: document.querySelector('[data-prompt-find-shortlist="101"]')?.getAttribute("href") ?? "",
        bingoDiscoverHref: document.querySelector('[data-prompt-find-discover="101"]')?.getAttribute("href") ?? "",
        listShortlistHref: document.querySelector('[data-prompt-find-shortlist="111"]')?.getAttribute("href") ?? "",
        listDiscoverHref: document.querySelector('[data-prompt-find-discover="111"]')?.getAttribute("href") ?? "",
      };
    })()`);

    // Only open prompts (101 in bingo, 111 in list) get search links; planned (100, 110) and free space (102) do not
    expect(linkAudit.shortlistIds).toEqual(["101", "111"]);
    expect(linkAudit.discoverIds).toEqual(["101", "111"]);
    expect(linkAudit.bingoShortlistHref).toBe(
      "/?view=saved&q=Translated+Novel&search_mode=semantic",
    );
    expect(linkAudit.bingoDiscoverHref).toBe(
      "/?q=Translated+Novel&search_mode=semantic",
    );
    expect(linkAudit.listShortlistHref).toBe(
      "/?view=saved&q=Island+Mystery&search_mode=semantic",
    );
    expect(linkAudit.listDiscoverHref).toBe(
      "/?q=Island+Mystery&search_mode=semantic",
    );

    // Clicking the links invokes onSearchPrompt with the expected target view and prompt title
    const clicks = await session.evaluate<
      Array<{ targetView: string; promptTitle: string }>
    >(`(() => {
      document.querySelector('[data-prompt-find-shortlist="101"]')?.click();
      document.querySelector('[data-prompt-find-discover="111"]')?.click();
      return window.__searchClicks;
    })()`);

    expect(clicks).toEqual([
      { targetView: "saved", promptTitle: "Translated Novel" },
      { targetView: "discover", promptTitle: "Island Mystery" },
    ]);
  });
});
