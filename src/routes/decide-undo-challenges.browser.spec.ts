import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  OPEN_BOOK_DETAILS,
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

describe("Single-item decide and undo force-refresh reading challenges in +page.svelte", () => {
  let session: CdpBrowserSession;

  let bookStatus = "saved";
  let promptCandidateId: number | null = 201;
  let restorePromptOnUndo = true;
  let challengesFetchCount = 0;

  const makeBook = () => ({
    id: 201,
    title: "The Left Hand of Darkness",
    author: "Ursula K. Le Guin",
    synopsis: "A lone human emissary is sent to Winter.",
    cover_url: "",
    source_url: "",
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "1969-03-01",
    published_kind: "published",
    genres: ["Sci-Fi"],
    series_label: null,
    score: 94,
    metadata_confidence: 0.95,
    explanation: ["Classic speculative anthropology"],
    reason: "Classic speculative anthropology",
    status: bookStatus,
    recommendation_run_id: "",
  });

  const makeChallengesPayload = () => ({
    challenges: [
      {
        id: 10,
        title: "2026 Speculative Bingo",
        year: "2026",
        description: "",
        archived: false,
        total_prompts: 1,
        completed_prompts: 0,
        planned_prompts: promptCandidateId === 201 ? 1 : 0,
        prompts: [
          {
            id: 100,
            challenge_id: 10,
            title: "Winter World",
            position: 0,
            candidate_id: promptCandidateId,
            read_id: null,
            status: promptCandidateId === 201 ? "planned" : "open",
            completed: false,
            planned_book:
              promptCandidateId === 201
                ? {
                    id: 201,
                    title: "The Left Hand of Darkness",
                    author: "Ursula K. Le Guin",
                    status: "saved",
                  }
                : null,
            completed_book: null,
          },
        ],
      },
    ],
    shortlist_books:
      bookStatus === "saved"
        ? [
            {
              id: 201,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              status: "saved",
            },
          ]
        : [],
  });

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_decide_undo_challenges_entry.svelte.ts",
      files: {
        "src/routes/__virtual_decide_undo_challenges_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-ch-undo-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "",
            books: [
              {
                id: 201,
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                synopsis: "A lone human emissary is sent to Winter.",
                cover_url: "",
                source_url: "",
                source_id: 7,
                source_name: "Speculative Review",
                source_enabled: true,
                quality_status: "accepted",
                published_on: "1969-03-01",
                published_kind: "published",
                genres: ["Sci-Fi"],
                series_label: null,
                score: 94,
                metadata_confidence: 0.95,
                explanation: ["Classic speculative anthropology"],
                reason: "Classic speculative anthropology",
                status: "saved",
                recommendation_run_id: "",
              },
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 0,
            shortlistCount: 1,
            candidateCount: 1,
            acceptedCandidateCount: 1,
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

          function mountReader(initialHref: string) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildReaderData();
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

          Object.assign(window, {
            __flush: flushSync,
            __goto: goto,
            __mountReader: mountReader,
          });

          mountReader("http://bookward.test/?view=saved");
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
          const serializeActionSuccess = (data: Record<string, unknown>) =>
            jsonResponse({ type: "success", status: 200, data });

          if (req.url.pathname === "/api/challenges" && req.method === "GET") {
            challengesFetchCount += 1;
            return jsonResponse(makeChallengesPayload());
          }

          if (req.url.pathname === "/api/lists" && req.method === "GET") {
            return jsonResponse({ lists: [] });
          }

          if (req.url.pathname === "/api/overview") {
            const book = makeBook();
            const isShortlist = book.status === "saved" || book.status === "imported";
            const view = req.url.searchParams.get("view");
            return jsonResponse({
              books: view === "saved" ? (isShortlist ? [book] : []) : !isShortlist ? [book] : [],
              shortlistCount: isShortlist ? 1 : 0,
            });
          }

          if (req.url.pathname === "/api/recommendations" && req.method === "GET") {
            const book = makeBook();
            const status = req.url.searchParams.get("status") ?? "recommended";
            const matches =
              status === "saved"
                ? book.status === "saved" || book.status === "imported"
                : status === "all"
                  ? true
                  : book.status === status;
            return jsonResponse({ items: matches ? [book] : [], has_more: false });
          }

          if (req.method === "POST" && req.url.search.includes("/decide")) {
            const id = Number(readMultipartField(req.postData, "id"));
            const requestedStatus = readMultipartField(req.postData, "status");
            bookStatus = requestedStatus === "recommended" ? "recommended" : requestedStatus;
            if (bookStatus !== "saved" && bookStatus !== "imported") {
              promptCandidateId = null;
            }
            return serializeActionSuccess({
              message: "Removed from your shortlist.",
              undo_id: 901,
              id,
              undo_label: "removing this book from your shortlist",
              delta: { books: [{ id, status: bookStatus }] },
            });
          }

          if (req.method === "POST" && req.url.search.includes("/undoDecision")) {
            const id = Number(readMultipartField(req.postData, "id"));
            bookStatus = "saved";
            promptCandidateId = restorePromptOnUndo ? 201 : null;
            return serializeActionSuccess({
              message: "Decision undone.",
              delta: { books: [{ id, status: "saved" }] },
              undone_items: [{ id, status: "saved" }],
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

  it("refreshes /api/challenges on single-item shortlist removal and again on undo without reloading", async () => {
    bookStatus = "saved";
    promptCandidateId = 201;
    restorePromptOnUndo = true;
    challengesFetchCount = 0;

    await session.evaluate(`window.__mountReader("http://bookward.test/?view=saved")`);

    const beforeRemoveCount = await session.evaluate<number>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      await waitFor(
        () => Boolean(document.querySelector('[data-book-card="201"] [data-card-action="restore"]')),
        "shortlist card 201 remove button",
      );
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
      await waitFor(
        () => (document.querySelector('[data-book-card="201"]')?.textContent ?? "").includes("Prompt (1)"),
        "initial challenge badge on card 201",
      );
      document.querySelector('[data-book-details-close]').click();
      return 1;
    })()`);

    expect(beforeRemoveCount).toBe(1);
    const fetchesInitial = challengesFetchCount;
    expect(fetchesInitial).toBeGreaterThanOrEqual(1);

    // Click Remove on card 201 -> triggers ?/decide -> setPending -> force-refreshes /api/challenges
    await session.evaluate(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      document.querySelector('[data-book-card="201"] [data-card-action="restore"]').click();
      await waitFor(
        () =>
          Array.from(document.querySelectorAll("button")).some(
            (b) => b.textContent?.trim() === "Undo",
          ),
        "Undo toast after remove",
      );
      await new Promise((r) => setTimeout(r, 80));
    })()`);

    const fetchesAfterRemove = challengesFetchCount;
    expect(fetchesAfterRemove).toBeGreaterThan(fetchesInitial);

    // Click Undo -> triggers ?/undoDecision -> submitUndoDecision -> force-refreshes /api/challenges
    const cardTextAfterUndo = await session.evaluate<string>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      const undoBtn = Array.from(document.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === "Undo",
      );
      undoBtn.click();
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
      await waitFor(
        () =>
          (document.querySelector('[data-book-card="201"]')?.textContent ?? "").includes(
            "Prompt (1)",
          ),
        "restored challenge badge on card 201 after undo",
      );
      await new Promise((r) => setTimeout(r, 60));
      window.__flush();
      return (document.querySelector('[data-book-card="201"]')?.textContent ?? "")
        .replace(/\\s+/g, " ")
        .trim();
    })()`);

    expect(challengesFetchCount).toBeGreaterThan(fetchesAfterRemove);
    expect(cardTextAfterUndo).toContain("Prompt (1)");
  }, 45_000);

  it("clears stale challenge badge when prompt was reassigned before undo", async () => {
    bookStatus = "saved";
    promptCandidateId = 201;
    restorePromptOnUndo = false;
    challengesFetchCount = 0;

    await session.evaluate(`window.__mountReader("http://bookward.test/?view=saved")`);

    await session.evaluate(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
      await waitFor(
        () => (document.querySelector('[data-book-card="201"]')?.textContent ?? "").includes("Prompt (1)"),
        "initial Prompt (1) badge",
      );
      document.querySelector('[data-book-details-close]').click();
      document.querySelector('[data-book-card="201"] [data-card-action="restore"]').click();
      await waitFor(
        () =>
          Array.from(document.querySelectorAll("button")).some(
            (b) => b.textContent?.trim() === "Undo",
          ),
        "Undo toast after remove",
      );
      await new Promise((r) => setTimeout(r, 60));
    })()`);

    const fetchesBeforeUndo = challengesFetchCount;

    const cardTextAfterUndo = await session.evaluate<string>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      const undoBtn = Array.from(document.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === "Undo",
      );
      undoBtn.click();
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
      await waitFor(
        () =>
          !Array.from(document.querySelectorAll("button")).some(
            (b) => b.textContent?.trim() === "Undo",
          ) &&
          (document.querySelector('[data-book-card="201"]')?.textContent ?? "").includes(
            "Assign to prompt",
          ),
        "cleared challenge badge after undo completes",
      );
      await new Promise((r) => setTimeout(r, 80));
      window.__flush();
      return (document.querySelector('[data-book-card="201"]')?.textContent ?? "")
        .replace(/\\s+/g, " ")
        .trim();
    })()`);

    expect(challengesFetchCount).toBeGreaterThan(fetchesBeforeUndo);
    expect(cardTextAfterUndo).toContain("Assign to prompt");
    expect(cardTextAfterUndo).not.toContain("Prompt (1)");
  }, 45_000);
});
