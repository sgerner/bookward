import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "./components/svelte-dom-test-harness";

function readMultipartField(raw: string | undefined, name: string): string {
  if (!raw) return "";
  const match = raw.match(new RegExp(`name="${name}"\\r?\\n\\r?\\n([^\\r\\n]+)`));
  if (match) return match[1];
  const params = new URLSearchParams(raw);
  return params.get(name) ?? "";
}

const SAVED_AT_201 = new Date(Date.now() - 155 * 86_400_000).toISOString();
const SAVED_AT_202 = new Date(Date.now() - 65 * 86_400_000).toISOString();

describe("Shortlist saved_at stability across remove and undo in +page.svelte", () => {
  let session: CdpBrowserSession;

  // Simulated server state served by /api/overview and /api/recommendations.
  const serverBooks = [
    {
      id: 201,
      title: "The Left Hand of Darkness",
      author: "Ursula K. Le Guin",
      synopsis:
        "A lone human emissary is sent to Winter, an icy alien world where the inhabitants have no fixed gender, to persuade its nations to join a growing intergalactic collective.",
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
      saved_at: SAVED_AT_201,
      recommendation_run_id: "",
    },
    {
      id: 202,
      title: "A Memory Called Empire",
      author: "Arkady Martine",
      synopsis:
        "Ambassador Mahit Dzmare arrives in the center of the multi-system Teixcalaanli Empire only to discover her predecessor has died.",
      cover_url: "",
      source_url: "",
      source_id: 7,
      source_name: "Speculative Review",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2019-03-26",
      published_kind: "published",
      genres: ["Sci-Fi"],
      series_label: null,
      score: 92,
      metadata_confidence: 0.95,
      explanation: ["Political space opera"],
      reason: "Political space opera",
      status: "saved",
      saved_at: SAVED_AT_202,
      recommendation_run_id: "",
    },
  ];

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/__virtual_shortlist_saved_at_undo_entry.svelte.ts",
      files: {
        "src/lib/components/__virtual_shortlist_saved_at_undo_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "../../routes/+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const SAVED_AT_201 = ${JSON.stringify(SAVED_AT_201)};
          const SAVED_AT_202 = ${JSON.stringify(SAVED_AT_202)};

          const makeBook = (id: number, title: string, author: string, score: number, savedAt: string) => ({
            id,
            title,
            author,
            synopsis: "Synopsis for " + title,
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
            score,
            metadata_confidence: 0.95,
            explanation: ["High reader affinity"],
            reason: "High reader affinity",
            status: "saved",
            saved_at: savedAt,
            recommendation_run_id: "",
          });

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-saved-at-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-saved-at-1",
            books: [
              makeBook(201, "The Left Hand of Darkness", "Ursula K. Le Guin", 94, SAVED_AT_201),
              makeBook(202, "A Memory Called Empire", "Arkady Martine", 92, SAVED_AT_202),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 0,
            shortlistCount: 2,
            candidateCount: 2,
            acceptedCandidateCount: 2,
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
              librar_url: "https://librarr.example",
              librar_connected: 1,
              librarr_url: "https://librarr.example",
              librarr_api_key_set: true,
              librarr_media_type: "ebook",
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              nyt_api_key_set: false,
              google_books_api_key_set: false,
              source_sync_interval_hours: 24,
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
                enabled: false,
                mode: "",
                provider: "",
                api_url: "",
                api_key_set: false,
                model: "",
                last_status: "",
                last_error: "",
                last_attempt_at: "",
                last_success_at: "",
                cooldown_until: "",
              },
              api_tokens: [],
              unreadable_secrets: [],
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
            __page: page,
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
          const serializeActionSuccess = (data: Record<string, unknown>) => ({
            status: 200,
            headers: { "content-type": "application/json; charset=utf-8" },
            body: JSON.stringify({
              type: "success",
              status: 200,
              data,
            }),
          });

          if (req.url.pathname === "/api/overview") {
            const view = req.url.searchParams.get("view");
            if (view === "saved") {
              return {
                status: 200,
                headers: { "content-type": "application/json; charset=utf-8" },
                body: JSON.stringify({
                  books: serverBooks.filter(
                    (book) => book.status === "saved" || book.status === "imported",
                  ),
                  shortlistCount: serverBooks.filter(
                    (book) => book.status === "saved" || book.status === "imported",
                  ).length,
                }),
              };
            }
            return {
              status: 200,
              headers: { "content-type": "application/json; charset=utf-8" },
              body: JSON.stringify({
                books: serverBooks.filter((book) => book.status === "recommended"),
                shortlistCount: serverBooks.filter(
                  (book) => book.status === "saved" || book.status === "imported",
                ).length,
              }),
            };
          }

          if (req.url.pathname === "/api/recommendations" && req.method === "GET") {
            const status = req.url.searchParams.get("status") ?? "recommended";
            const items = serverBooks.filter((book) =>
              status === "saved"
                ? book.status === "saved" || book.status === "imported"
                : status === "all"
                  ? true
                  : book.status === status,
            );
            return {
              status: 200,
              headers: { "content-type": "application/json; charset=utf-8" },
              body: JSON.stringify({ items, has_more: false }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/undoDecision")) {
            const id = Number(readMultipartField(req.postData, "id"));
            const target = serverBooks.find((book) => book.id === id);
            if (target) target.status = "saved";
            return serializeActionSuccess({
              message: "Decision undone.",
              delta: { books: [{ id, status: "saved" }] },
              undone_items: [{ id, status: "saved" }],
            });
          }

          if (req.method === "POST" && req.url.search.includes("/decide")) {
            const id = Number(readMultipartField(req.postData, "id"));
            const requestedStatus = readMultipartField(req.postData, "status");
            const effectiveStatus =
              requestedStatus === "recommended" ? "recommended" : requestedStatus;
            const target = serverBooks.find((book) => book.id === id);
            if (target) target.status = effectiveStatus;
            return serializeActionSuccess({
              message:
                effectiveStatus === "recommended"
                  ? "Removed from your shortlist."
                  : "Decision recorded.",
              undo_id: 501,
              id,
              undo_label:
                effectiveStatus === "recommended"
                  ? "removing this book from your shortlist"
                  : "recording this decision",
              delta: { books: [{ id, status: effectiveStatus }] },
            });
          }

          return null;
        },
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("shows the original saved wait label again after a saved book is removed from the shortlist and the decision is undone (server delta)", async () => {
    await session.evaluate(
      `window.__mountReader("http://bookward.test/?view=saved")`,
    );

    const result = await session.evaluate<{
      initialLabel: string;
      initialTitle: string | null;
      cardPresentAfterRemove: boolean;
      afterUndoLabel: string;
      afterUndoTitle: string | null;
    }>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 120; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label + "; body=" + document.body.innerText.slice(0, 600));
      };
      const card201 = () => document.querySelector('[data-book-card="201"]');
      const savedAge201 = () => card201()?.querySelector("[data-saved-age]") ?? null;
      const undoButton = () =>
        Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.trim() === "Undo") ?? null;

      await waitFor(() => Boolean(savedAge201()?.textContent?.trim()), "initial saved-age label for 201");
      const initialLabel = savedAge201()?.textContent?.trim() ?? "";
      const initialTitle = savedAge201()?.getAttribute("title");

      const removeBtn = card201()?.querySelector('[data-card-action="restore"]');
      if (!removeBtn) throw new Error("Remove button missing on saved card 201");
      removeBtn.click();

      await waitFor(() => Boolean(undoButton()), "Undo toast after remove");
      const cardPresentAfterRemove = Boolean(card201());

      undoButton().click();

      await waitFor(
        () => Boolean(card201()) && !undoButton(),
        "card 201 restored after undo",
      );
      // Let any synchronous commit work triggered by the undo response settle.
      await new Promise((r) => setTimeout(r, 60));
      window.__flush();

      return {
        initialLabel,
        initialTitle,
        cardPresentAfterRemove,
        afterUndoLabel: savedAge201()?.textContent?.trim() ?? "",
        afterUndoTitle: savedAge201()?.getAttribute("title"),
      };
    })()`);

    expect(result.initialLabel).toBe("Saved 5 months ago");
    expect(result.initialTitle).toBe(SAVED_AT_201);
    expect(result.cardPresentAfterRemove).toBe(false);
    expect(result.afterUndoLabel).toBe(result.initialLabel);
    expect(result.afterUndoTitle).toBe(SAVED_AT_201);
  });
});
