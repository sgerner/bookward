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

describe("Check a book delta reconciliation, override clearing, catalog badge sync, and History links", () => {
  let session: CdpBrowserSession;
  let overviewSavedRequests = 0;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_checked_book_reconciliation_entry.svelte.ts",
      files: {
        "src/routes/__virtual_checked_book_reconciliation_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const makeBook = (id: number, title: string, score: number, status = "saved") => ({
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
            series_label: null,
            score,
            metadata_confidence: 0.95,
            explanation: ["High reader affinity"],
            reason: "High reader affinity",
            status,
            recommendation_run_id: "",
          });

          const buildReaderData = (opts: { hydratedSaved: boolean }) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-check-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-check-1",
            books: opts.hydratedSaved
              ? [makeBook(101, "Existing Shortlist Book", 82, "saved")]
              : [],
            recommendations_has_more: false,
            recommendation_genres: ["Science Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: opts.hydratedSaved ? 1 : 11,
            candidateCount: 12,
            acceptedCandidateCount: 12,
            priorDecisionCount: 0,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: opts.hydratedSaved,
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
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "https://librarr.example",
              librarr_api_key_set: true,
              librarr_media_type: "ebook",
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

          const liveData = $state({ value: buildReaderData({ hydratedSaved: true }) });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(initialHref: string, opts: { hydratedSaved: boolean }) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildReaderData(opts);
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

          mountReader("http://bookward.test/?view=sources", { hydratedSaved: true });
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

          if (req.url.pathname === "/api/overview" && req.url.searchParams.get("view") === "saved") {
            overviewSavedRequests += 1;
            const existingEleven = Array.from({ length: 11 }, (_, idx) => ({
              id: 200 + idx,
              title: `Saved Book ${idx + 1}`,
              author: `Author ${idx + 1}`,
              synopsis: "Previously shortlisted book.",
              cover_url: "",
              source_url: "",
              source_id: 7,
              source_name: "Speculative Review",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-01-01",
              published_kind: "published",
              genres: ["Science Fiction"],
              series_label: null,
              score: 75 + idx,
              metadata_confidence: 0.9,
              explanation: ["Matches your reading profile."],
              reason: "Matches your reading profile.",
              status: "saved",
              recommendation_run_id: "",
            }));
            return {
              status: 200,
              headers: { "content-type": "application/json; charset=utf-8" },
              body: JSON.stringify({
                books: [
                  {
                    id: 909,
                    title: "Dune Messiah",
                    author: "Frank Herbert",
                    synopsis: "Twelve years after Paul Atreides became Emperor.",
                    cover_url: "",
                    source_url: "",
                    source_id: null,
                    source_name: "Check a book",
                    source_enabled: true,
                    quality_status: "accepted",
                    published_on: "1969-01-01",
                    published_kind: "year",
                    genres: ["Science Fiction", "Classic"],
                    series_label: null,
                    score: 84,
                    metadata_confidence: 0.9,
                    explanation: ["Continues the political intrigue of Dune."],
                    reason: "Continues the political intrigue of Dune.",
                    status: "saved",
                    recommendation_run_id: "",
                  },
                  ...existingEleven,
                ],
                shortlistCount: 12,
              }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/searchBook")) {
            const query = readMultipartField(req.postData, "q");
            if (query === "Infinite Jest") {
              return serializeActionSuccess({
                message: "Found 2 catalog matches.",
                bookSearch: {
                  query: "Infinite Jest",
                  results: [
                    {
                      title: "Infinite Jest",
                      author: "David Foster Wallace",
                      description: "A sprawling novel set in a near-future North America.",
                      cover_url: "",
                      genres: ["Literary Fiction"],
                      release_date: "1996-01-01",
                      date_kind: "year",
                      publish_year: 1996,
                      isbn13: "9780316921176",
                      isbn10: "",
                      provider: "openlibrary",
                      provider_id: "/works/OL151411W",
                      library_status: "did-not-finish",
                      library_rating: null,
                      candidate_id: 910,
                    },
                    {
                      title: "The Lathe of Heaven",
                      author: "Ursula K. Le Guin",
                      description: "A man whose dreams alter reality.",
                      cover_url: "",
                      genres: ["Science Fiction"],
                      release_date: "1971-01-01",
                      date_kind: "year",
                      publish_year: 1971,
                      isbn13: "9781416556961",
                      isbn10: "",
                      provider: "openlibrary",
                      provider_id: "/works/OL59863W",
                      library_status: "maybe_later",
                      library_rating: null,
                      candidate_id: 911,
                    },
                  ],
                },
              });
            }
            return serializeActionSuccess({
              message: "Found 2 catalog matches.",
              bookSearch: {
                query: "Dune Messiah",
                results: [
                  {
                    title: "Dune Messiah",
                    author: "Frank Herbert",
                    description: "Twelve years after Paul Atreides became Emperor.",
                    cover_url: "",
                    genres: ["Science Fiction", "Classic"],
                    release_date: "1969-01-01",
                    date_kind: "year",
                    publish_year: 1969,
                    isbn13: "9780593098233",
                    isbn10: "",
                    provider: "openlibrary",
                    provider_id: "/works/OL893416W",
                    library_status: null,
                    library_rating: null,
                    candidate_id: null,
                  },
                  {
                    title: "Children of Dune",
                    author: "Frank Herbert",
                    description: "Third novel in the Dune series.",
                    cover_url: "",
                    genres: ["Science Fiction"],
                    release_date: "1976-01-01",
                    date_kind: "year",
                    publish_year: 1976,
                    isbn13: "9780441104024",
                    isbn10: "",
                    provider: "openlibrary",
                    provider_id: "/works/OL893417W",
                    library_status: null,
                    library_rating: null,
                    candidate_id: null,
                  },
                ],
              },
            });
          }

          if (req.method === "POST" && req.url.search.includes("/checkBook")) {
            const title = readMultipartField(req.postData, "title");
            if (title === "Infinite Jest") {
              return serializeActionSuccess({
                message: "Infinite Jest: Good fit (72%).",
                bookCheck: {
                  candidate_id: 910,
                  matched_candidate_id: 910,
                  candidate_status: "dnf",
                  title: "Infinite Jest",
                  author: "David Foster Wallace",
                  description: "A sprawling novel set in a near-future North America.",
                  cover_url: "",
                  genres: ["Literary Fiction"],
                  release_date: "1996-01-01",
                  date_kind: "year",
                  isbn13: "9780316921176",
                  isbn10: "",
                  score: 72,
                  verdict: "Good fit",
                  explanation: ["Matches your literary fiction tastes."],
                  has_reads: true,
                  library_status: "did-not-finish",
                  library_rating: null,
                },
              });
            }
            if (title === "The Lathe of Heaven") {
              return serializeActionSuccess({
                message: "The Lathe of Heaven: Strong match (88%).",
                bookCheck: {
                  candidate_id: 911,
                  matched_candidate_id: 911,
                  candidate_status: "maybe_later",
                  title: "The Lathe of Heaven",
                  author: "Ursula K. Le Guin",
                  description: "A man whose dreams alter reality.",
                  cover_url: "",
                  genres: ["Science Fiction"],
                  release_date: "1971-01-01",
                  date_kind: "year",
                  isbn13: "9781416556961",
                  isbn10: "",
                  score: 88,
                  verdict: "Strong match",
                  explanation: ["Matches your classic sci-fi reads."],
                  has_reads: true,
                  library_status: "maybe_later",
                  library_rating: null,
                },
              });
            }
            return serializeActionSuccess({
              message: "Dune Messiah: Strong match (84%).",
              bookCheck: {
                candidate_id: 909,
                matched_candidate_id: null,
                candidate_status: "checked",
                title: "Dune Messiah",
                author: "Frank Herbert",
                description: "Twelve years after Paul Atreides became Emperor.",
                cover_url: "",
                genres: ["Science Fiction", "Classic"],
                release_date: "1969-01-01",
                date_kind: "year",
                isbn13: "9780593098233",
                isbn10: "",
                score: 84,
                verdict: "Strong match",
                explanation: ["Continues the political intrigue of Dune."],
                has_reads: true,
                library_status: null,
                library_rating: null,
              },
            });
          }

          if (req.method === "POST" && req.url.search.includes("/decide")) {
            const id = Number(readMultipartField(req.postData, "id"));
            const requestedStatus = readMultipartField(req.postData, "status");
            if (requestedStatus === "saved") {
              return serializeActionSuccess({
                message: "Saved to your shortlist.",
                undo_id: 501,
                id,
                undo_label: "shortlisting this book",
                delta: {
                  books: [{ id, status: "saved" }],
                },
              });
            }
            return serializeActionSuccess({
              message: "Removed from your shortlist.",
              status: "new",
              undo_id: 502,
              id,
              undo_label: "removing this book from your shortlist",
              delta: {
                books: [{ id, status: "new" }],
              },
            });
          }

          if (req.method === "POST" && req.url.search.includes("/undoDecision")) {
            const id = Number(readMultipartField(req.postData, "id"));
            return serializeActionSuccess({
              message: "Decision undone.",
              delta: {
                books: [{ id, status: "checked" }],
              },
              undone_items: [{ id, status: "checked" }],
            });
          }

          if (req.method === "POST" && req.url.search.includes("/markRead")) {
            const id = Number(readMultipartField(req.postData, "id"));
            return serializeActionSuccess({
              message: "Marked as read.",
              delta: {
                books: [{ id, status: "read" }],
                read: {
                  id: 777,
                  candidate_id: id,
                  title: "Dune Messiah",
                  author: "Frank Herbert",
                  rating: 5,
                  read_at: "2026-06-01",
                },
              },
            });
          }

          if (req.method === "POST" && req.url.search.includes("/importLibrar")) {
            const id = Number(readMultipartField(req.postData, "id"));
            return serializeActionSuccess({
              message: "Requested in Librarr.",
              delta: {
                books: [{ id, status: "imported" }],
              },
            });
          }

          if (req.url.pathname === "/api/librarr/search/stream") {
            return {
              status: 200,
              headers: { "content-type": "text/event-stream; charset=utf-8" },
              body: `event: complete\ndata: ${JSON.stringify({ results: [], error: "" })}\n\n`,
            };
          }

          if (req.url.pathname === "/api/shelves") {
            return {
              status: 200,
              headers: { "content-type": "application/json; charset=utf-8" },
              body: JSON.stringify({
                items: [
                  {
                    id: 1,
                    shelf: "did-not-finish",
                    source: "storygraph_csv",
                    source_label: "The StoryGraph",
                    title: "Infinite Jest",
                    author: "David Foster Wallace",
                  },
                ],
              }),
            };
          }

          if (req.url.pathname === "/api/recommendations") {
            return {
              status: 200,
              headers: { "content-type": "application/json; charset=utf-8" },
              body: JSON.stringify({ items: [], has_more: false }),
            };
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

  const openCheckBookAndSelectFirstMatch = async () => {
    await session.evaluate(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 80; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label + "; body=" + document.body.innerText.slice(0, 400));
      };
      await waitFor(() => Array.from(document.querySelectorAll("button[role='tab']")).some((b) => /add|import/i.test(b.textContent ?? "")), "import tab");
      Array.from(document.querySelectorAll("button[role='tab']")).find((b) => /add|import/i.test(b.textContent ?? "")).click();
      window.__flush();
      await waitFor(() => Array.from(document.querySelectorAll("button")).some((b) => /check a book/i.test(b.textContent ?? "")), "check a book mode");
      Array.from(document.querySelectorAll("button")).find((b) => /check a book/i.test(b.textContent ?? "")).click();
      window.__flush();
      await waitFor(() => Boolean(document.querySelector('input[name="q"]')), "search input");
      const input = document.querySelector('input[name="q"]');
      input.value = "Dune Messiah";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.closest("form").requestSubmit();
      await waitFor(() => Boolean(document.querySelector('[data-catalog-match="openlibrary:/works/OL893416W"]')), "catalog match");
      document.querySelector('[data-catalog-match="openlibrary:/works/OL893416W"]').click();
      await waitFor(() => Boolean(document.querySelector('[data-book-check-detail="909"]')), "book check detail");
    })()`);
  };

  it("reconciles newly checked book shortlist, catalog match badge sync, removal, Undo, Mark Read, and View in History href when hydratedSlices.saved is true", async () => {
    await session.evaluate(
      `window.__mountReader("http://bookward.test/?view=sources", { hydratedSaved: true })`,
    );

    await openCheckBookAndSelectFirstMatch();

    const readShortlistBadge = () =>
      session.evaluate<string>(`(() => {
        const navButtons = Array.from(document.querySelectorAll("nav button, nav a"));
        const shortlistTab = navButtons.find((el) => /shortlist/i.test(el.textContent ?? ""));
        return shortlistTab?.querySelector(".badge")?.textContent?.trim() ?? "";
      })()`);

    expect(await readShortlistBadge()).toBe("1");

    // 1. Shortlist the newly checked book (candidate_id 909, initially null on the catalog match row).
    await session.evaluate(`(async () => {
      document.querySelector('[data-book-check-detail="909"] [data-check-action="shortlist"]').click();
      for (let i = 0; i < 80; i++) {
        const detailBadge = document.querySelector('[data-book-check-detail="909"] [data-library-status="saved"]');
        const matchBadge = document.querySelector('[data-catalog-match="openlibrary:/works/OL893416W"] [data-library-status="saved"]');
        const undoBtn = Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.trim() === "Undo");
        if (detailBadge && matchBadge && undoBtn) return;
        await new Promise((r) => setTimeout(r, 20));
      }
      throw new Error("Shortlist badges or Undo toast did not appear");
    })()`);

    // Shortlist badge count incremented from 1 -> 2 immediately.
    expect(await readShortlistBadge()).toBe("2");

    // 2. Click Undo in the toast right away: because localCandidateStatusOverrides was cleared on commit,
    // Undo immediately clears both detail and catalog match row badges and decrements Shortlist count back to 1.
    await session.evaluate(`(async () => {
      const undoBtn = Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.trim() === "Undo");
      if (!undoBtn) throw new Error("Undo button missing");
      undoBtn.click();
      for (let i = 0; i < 80; i++) {
        const detailBadge = document.querySelector('[data-book-check-detail="909"] [data-library-status]');
        const matchBadge = document.querySelector('[data-catalog-match="openlibrary:/works/OL893416W"] [data-library-status]');
        const shortlistBtn = document.querySelector('[data-book-check-detail="909"] [data-check-action="shortlist"]');
        if (!detailBadge && !matchBadge && shortlistBtn?.textContent?.trim() === "Shortlist") return;
        await new Promise((r) => setTimeout(r, 20));
      }
      throw new Error("Undo did not clear detail/match badges");
    })()`);
    expect(await readShortlistBadge()).toBe("1");

    // 3. Shortlist again, navigate to Shortlist view, and verify the newly checked book appears immediately.
    await session.evaluate(`(async () => {
      const btn = () => document.querySelector('[data-book-check-detail="909"] [data-check-action="shortlist"]');
      btn().click();
      for (let i = 0; i < 80 && btn()?.textContent?.trim() !== "In Shortlist"; i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      if (btn()?.textContent?.trim() !== "In Shortlist") throw new Error("Failed to shortlist");
    })()`);
    expect(await readShortlistBadge()).toBe("2");

    const shortlistCardText = await session.evaluate<string>(`(async () => {
      document.querySelector('[data-book-check-detail="909"] [data-check-action="view-shortlist"]').click();
      window.__flush();
      for (let i = 0; i < 80; i++) {
        const card = document.querySelector('[data-book-card="909"]');
        if (card) return card.textContent ?? "";
        await new Promise((r) => setTimeout(r, 20));
      }
      throw new Error("Shortlist card 909 did not render");
    })()`);
    expect(shortlistCardText).toContain("Dune Messiah");
    expect(shortlistCardText).toContain("Frank Herbert");

    // 4. Return to Sources, re-open Check a book (still synced as In Shortlist via checkedBookStatusOverrides),
    // and remove via In Shortlist button, verifying decrement and removal.
    await session.evaluate(`(async () => {
      Array.from(document.querySelectorAll("nav button")).find((b) => /sources/i.test(b.textContent ?? "")).click();
      window.__flush();
    })()`);
    await openCheckBookAndSelectFirstMatch();
    await session.evaluate(`(async () => {
      const btn = () => document.querySelector('[data-book-check-detail="909"] [data-check-action="shortlist"]');
      if (btn()?.textContent?.trim() !== "In Shortlist") {
        throw new Error("Expected In Shortlist after returning to Sources, got: " + btn()?.textContent);
      }
      btn().click();
      for (let i = 0; i < 80 && btn()?.textContent?.trim() !== "Shortlist"; i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      if (btn()?.textContent?.trim() !== "Shortlist") throw new Error("Failed to remove from shortlist");
    })()`);
    expect(await readShortlistBadge()).toBe("1");

    // 5. Shortlist again, then Mark Read and verify both detail & catalog match badges update to "read" + View in History uses filter=read.
    const historyHref = await session.evaluate<string>(`(async () => {
      const shortlistBtn = () => document.querySelector('[data-book-check-detail="909"] [data-check-action="shortlist"]');
      shortlistBtn().click();
      for (let i = 0; i < 80 && shortlistBtn()?.textContent?.trim() !== "In Shortlist"; i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      document.querySelector('[data-book-check-detail="909"] [data-check-action="mark-read"]').click();
      for (let i = 0; i < 80 && !document.querySelector('form[action="?/markRead"]'); i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      document.querySelector('form[action="?/markRead"]').requestSubmit();
      for (let i = 0; i < 80; i++) {
        const detailRead = document.querySelector('[data-book-check-detail="909"] [data-library-status="read"]');
        const matchRead = document.querySelector('[data-catalog-match="openlibrary:/works/OL893416W"] [data-library-status="read"]');
        const historyLink = document.querySelector('[data-book-check-detail="909"] [data-check-action="view-history"]');
        if (detailRead && matchRead && historyLink) return historyLink.getAttribute("href") ?? "";
        await new Promise((r) => setTimeout(r, 20));
      }
      throw new Error("Mark Read did not update detail/match badges and View in History link");
    })()`);

    expect(historyHref).toBe("/?view=decisions&filter=read");
    expect(await readShortlistBadge()).toBe("1");
  });

  it("increments Shortlist badge count from 11 to 12 and shows the book when hydratedSlices.saved starts false", async () => {
    overviewSavedRequests = 0;
    await session.evaluate(
      `window.__mountReader("http://bookward.test/?view=sources", { hydratedSaved: false })`,
    );

    await openCheckBookAndSelectFirstMatch();

    const readShortlistBadge = () =>
      session.evaluate<string>(`(() => {
        const navButtons = Array.from(document.querySelectorAll("nav button, nav a"));
        const shortlistTab = navButtons.find((el) => /shortlist/i.test(el.textContent ?? ""));
        return shortlistTab?.querySelector(".badge")?.textContent?.trim() ?? "";
      })()`);

    expect(await readShortlistBadge()).toBe("11");

    await session.evaluate(`(async () => {
      document.querySelector('[data-book-check-detail="909"] [data-check-action="shortlist"]').click();
      for (let i = 0; i < 80; i++) {
        const detailBadge = document.querySelector('[data-book-check-detail="909"] [data-library-status="saved"]');
        const matchBadge = document.querySelector('[data-catalog-match="openlibrary:/works/OL893416W"] [data-library-status="saved"]');
        if (detailBadge && matchBadge) return;
        await new Promise((r) => setTimeout(r, 20));
      }
      throw new Error("Shortlist badges did not sync");
    })()`);

    expect(await readShortlistBadge()).toBe("12");

    // Navigating to Shortlist hydrates the saved slice and displays the book with badge still 12.
    await session.evaluate(`(async () => {
      document.querySelector('[data-book-check-detail="909"] [data-check-action="view-shortlist"]').click();
      window.__flush();
      for (let i = 0; i < 80; i++) {
        if (document.querySelector('[data-book-card="909"]')) return;
        await new Promise((r) => setTimeout(r, 20));
      }
      throw new Error("Shortlist card 909 did not render after saved hydration");
    })()`);
    expect(overviewSavedRequests).toBeGreaterThanOrEqual(1);
    expect(await readShortlistBadge()).toBe("12");
  });

  it("renders View in History links for did-not-finish and maybe_later books and navigates to the matching History filter", async () => {
    await session.evaluate(
      `window.__mountReader("http://bookward.test/?view=sources", { hydratedSaved: true })`,
    );

    const dnfHistoryNav = await session.evaluate<{ href: string; locationSearch: string }>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 80; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      await waitFor(() => Array.from(document.querySelectorAll("button[role='tab']")).some((b) => /add|import/i.test(b.textContent ?? "")), "import tab");
      Array.from(document.querySelectorAll("button[role='tab']")).find((b) => /add|import/i.test(b.textContent ?? "")).click();
      window.__flush();
      await waitFor(() => Array.from(document.querySelectorAll("button")).some((b) => /check a book/i.test(b.textContent ?? "")), "check a book mode");
      Array.from(document.querySelectorAll("button")).find((b) => /check a book/i.test(b.textContent ?? "")).click();
      window.__flush();
      await waitFor(() => Boolean(document.querySelector('input[name="q"]')), "search input");
      const input = document.querySelector('input[name="q"]');
      input.value = "Infinite Jest";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.closest("form").requestSubmit();
      await waitFor(() => Boolean(document.querySelector('[data-catalog-match="openlibrary:/works/OL151411W"]')), "DNF catalog match");
      document.querySelector('[data-catalog-match="openlibrary:/works/OL151411W"]').click();
      await waitFor(() => Boolean(document.querySelector('[data-book-check-detail="910"] [data-check-action="view-history"]')), "DNF view-history link");
      const link = document.querySelector('[data-book-check-detail="910"] [data-check-action="view-history"]');
      const href = link.getAttribute("href") ?? "";
      link.click();
      window.__flush();
      await waitFor(() => window.location.search.includes("view=decisions") && window.location.search.includes("filter=dnf"), "DNF history navigation");
      return { href, locationSearch: window.location.search };
    })()`);

    expect(dnfHistoryNav.href).toBe("/?view=decisions&filter=dnf");
    expect(dnfHistoryNav.locationSearch).toContain("view=decisions");
    expect(dnfHistoryNav.locationSearch).toContain("filter=dnf");

    // Return to Sources, check the maybe_later match, and verify View in History navigates to filter=maybe_later.
    const maybeLaterHistoryNav = await session.evaluate<{ href: string; locationSearch: string }>(`(async () => {
      const waitFor = async (predicate, label) => {
        for (let i = 0; i < 80; i++) {
          if (predicate()) return;
          await new Promise((r) => setTimeout(r, 20));
        }
        throw new Error("Timed out waiting for " + label);
      };
      Array.from(document.querySelectorAll("nav button")).find((b) => /sources/i.test(b.textContent ?? "")).click();
      window.__flush();
      await waitFor(() => Array.from(document.querySelectorAll("button[role='tab']")).some((b) => /add|import/i.test(b.textContent ?? "")), "import tab");
      Array.from(document.querySelectorAll("button[role='tab']")).find((b) => /add|import/i.test(b.textContent ?? "")).click();
      window.__flush();
      await waitFor(() => Array.from(document.querySelectorAll("button")).some((b) => /check a book/i.test(b.textContent ?? "")), "check a book mode");
      Array.from(document.querySelectorAll("button")).find((b) => /check a book/i.test(b.textContent ?? "")).click();
      window.__flush();
      await waitFor(() => Boolean(document.querySelector('input[name="q"]')), "search input");
      const input = document.querySelector('input[name="q"]');
      input.value = "Infinite Jest";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.closest("form").requestSubmit();
      await waitFor(() => Boolean(document.querySelector('[data-catalog-match="openlibrary:/works/OL59863W"]')), "maybe_later catalog match");
      document.querySelector('[data-catalog-match="openlibrary:/works/OL59863W"]').click();
      await waitFor(() => Boolean(document.querySelector('[data-book-check-detail="911"] [data-check-action="view-history"]')), "maybe_later view-history link");
      const link = document.querySelector('[data-book-check-detail="911"] [data-check-action="view-history"]');
      const href = link.getAttribute("href") ?? "";
      link.click();
      window.__flush();
      await waitFor(() => window.location.search.includes("view=decisions") && window.location.search.includes("filter=maybe_later"), "maybe_later history navigation");
      return { href, locationSearch: window.location.search };
    })()`);

    expect(maybeLaterHistoryNav.href).toBe("/?view=decisions&filter=maybe_later");
    expect(maybeLaterHistoryNav.locationSearch).toContain("view=decisions");
    expect(maybeLaterHistoryNav.locationSearch).toContain("filter=maybe_later");
  });
});
