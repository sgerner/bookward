import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  OPEN_BOOK_DETAILS,
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("overdue loan badge synchronization across modal, shortlist, book details, and reading history", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_overdue_loan_badge_entry.svelte.ts",
      files: {
        "src/routes/__virtual_overdue_loan_badge_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { goto } from "$app/navigation";
          import ReaderPage from "./+page.svelte";
          import SettingsView from "../lib/components/reader/SettingsView.svelte";

          type LoanRecord = {
            id: number;
            candidate_id: number | null;
            read_id: number | null;
            direction: "lent" | "borrowed" | "hold";
            counterparty: string;
            loaned_at: string;
            due_at: string | null;
            returned_at: string | null;
            note: string;
            hold_status?: "waiting" | "ready" | "suspended" | null;
            queue_position?: number | null;
            estimated_wait_days?: number | null;
            pickup_expires_at?: string | null;
          };

          let nextLoanId = 500;

          const makeBook = (
            id: number,
            title: string,
            author: string,
            status: string,
            score: number,
            active_loan: LoanRecord | null = null,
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
            score,
            metadata_confidence: 0.95,
            explanation: ["Matches your speculative fiction shelf."],
            reason: "Matches your speculative fiction shelf.",
            status,
            note: "",
            active_loan,
            recommendation_run_id: status === "recommended" ? "run-loan-sync-1" : "",
          });

          const overdueShortlistLoan: LoanRecord = {
            id: 101,
            candidate_id: 201,
            read_id: null,
            direction: "lent",
            counterparty: "Maya Chen",
            loaned_at: "2020-01-01",
            due_at: "2020-01-10",
            returned_at: null,
            note: "Hardcover copy",
          };

          const expiredShortlistHold: LoanRecord = {
            id: 102,
            candidate_id: 202,
            read_id: null,
            direction: "hold",
            counterparty: "Seattle Public Library",
            loaned_at: "2020-01-02",
            due_at: null,
            returned_at: null,
            note: "",
            hold_status: "ready",
            pickup_expires_at: "2020-01-12",
          };

          const unhydratedOverdueLoan = {
            id: 999,
            candidate_id: 999,
            read_id: null,
            direction: "lent" as const,
            counterparty: "Alex Rivera",
            loaned_at: "2020-01-01",
            due_at: "2020-01-05",
            returned_at: null,
            note: "Unhydrated candidate loan",
            book_title: "Unhydrated Overdue Book",
            book_author: "Test Author",
            book_scope: "candidate" as const,
            target_view: "discover" as const,
            candidate_status: "recommended",
            urgency: "overdue" as const,
            is_active: true,
          };

          let ledgerLoans = [
            {
              ...overdueShortlistLoan,
              book_title: "The Left Hand of Darkness",
              book_author: "Ursula K. Le Guin",
              book_scope: "shortlist" as const,
              target_view: "saved" as const,
              candidate_status: "saved",
              urgency: "overdue" as const,
              is_active: true,
            },
            {
              ...expiredShortlistHold,
              book_title: "A Psalm for the Wild-Built",
              book_author: "Becky Chambers",
              book_scope: "shortlist" as const,
              target_view: "saved" as const,
              candidate_status: "saved",
              urgency: "overdue" as const,
              is_active: true,
            },
            unhydratedOverdueLoan,
          ];

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-loan-sync-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-loan-sync-1",
            books: [
              makeBook(
                201,
                "The Left Hand of Darkness",
                "Ursula K. Le Guin",
                "saved",
                94,
                overdueShortlistLoan,
              ),
              makeBook(
                202,
                "A Psalm for the Wild-Built",
                "Becky Chambers",
                "saved",
                91,
                expiredShortlistHold,
              ),
              makeBook(203, "Piranesi", "Susanna Clarke", "saved", 90, null),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Sci-Fi"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: ["Sci-Fi"],
            history: [
              {
                id: 401,
                title: "Dune",
                author: "Frank Herbert",
                additional_authors: "",
                rating: 5,
                read_at: "2026-01-15",
                source: "manual",
                created_at: "2026-01-15T12:00:00Z",
                review: "",
                exclude_from_recommendations: false,
                rank_score: null,
                algorithm_score: 88.0,
                algorithm_explanation: [],
                metadata_confidence: 1,
                tags: [],
                active_loan: null,
              },
            ],
            readCount: 1,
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
              total: 3,
              accepted: 3,
              pending: 0,
              rejected: 0,
              high_confidence: 3,
              low_confidence: 0,
            },
            muted_authors: [],
            api_tokens: [],
            initialView: "saved",
            activeView: "saved",
            initialSettingsView: SettingsView,
          };

          let holdNextLedgerFetch = false;
          const deferredLedgerResolvers: Array<() => void> = [];

          const buildLedgerResponse = () => {
            const activeItems = ledgerLoans.filter((item) => item.is_active);
            const overdueCount = activeItems.filter((item) => item.urgency === "overdue").length;
            return {
              items: activeItems,
              summary: {
                active_lent: activeItems.filter((item) => item.direction === "lent").length,
                active_borrowed: activeItems.filter((item) => item.direction === "borrowed").length,
                active_holds: activeItems.filter((item) => item.direction === "hold").length,
                active_total: activeItems.length,
                overdue: overdueCount,
                due_soon: 0,
                returned: ledgerLoans.length - activeItems.length,
              },
              counterparties: [],
              total: activeItems.length,
            };
          };

          const realFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.href
                  : input.url;
            const parsedUrl = new URL(url, window.location.origin);
            const path = parsedUrl.pathname;
            const method = (init?.method ?? "GET").toUpperCase();

            if (path === "/api/loans" && method === "GET") {
              if (holdNextLedgerFetch) {
                holdNextLedgerFetch = false;
                await new Promise<void>((resolve) => {
                  deferredLedgerResolvers.push(resolve);
                });
              }
              return new Response(JSON.stringify(buildLedgerResponse()), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const recLoanMatch = /^\\/api\\/recommendations\\/(\\d+)\\/loan$/.exec(path);
            if (recLoanMatch && method === "PUT") {
              const candidateId = Number(recLoanMatch[1]);
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              const activeLoan: LoanRecord = {
                id: nextLoanId++,
                candidate_id: candidateId,
                read_id: null,
                direction: (body.direction as "lent" | "borrowed" | "hold") ?? "lent",
                counterparty: String(body.counterparty ?? "Friend"),
                loaned_at: String(body.loaned_at ?? "2026-01-01"),
                due_at: typeof body.due_at === "string" ? body.due_at : null,
                returned_at: null,
                note: typeof body.note === "string" ? body.note : "",
                hold_status:
                  body.direction === "hold"
                    ? ((body.hold_status as "waiting" | "ready" | "suspended") ?? "waiting")
                    : null,
                pickup_expires_at:
                  body.direction === "hold" && typeof body.pickup_expires_at === "string"
                    ? body.pickup_expires_at
                    : null,
              };
              return new Response(JSON.stringify({ active_loan: activeLoan }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const recReturnMatch = /^\\/api\\/recommendations\\/(\\d+)\\/loan\\/return$/.exec(path);
            if (recReturnMatch && method === "POST") {
              const candidateId = Number(recReturnMatch[1]);
              ledgerLoans = ledgerLoans.map((item) =>
                item.candidate_id === candidateId
                  ? { ...item, is_active: false, returned_at: "2026-12-31" }
                  : item,
              );
              return new Response(JSON.stringify({ active_loan: null }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const recCheckoutMatch = /^\\/api\\/recommendations\\/(\\d+)\\/loan\\/checkout$/.exec(path);
            if (recCheckoutMatch && method === "POST") {
              const candidateId = Number(recCheckoutMatch[1]);
              const activeLoan: LoanRecord = {
                id: nextLoanId++,
                candidate_id: candidateId,
                read_id: null,
                direction: "borrowed",
                counterparty: "Seattle Public Library",
                loaned_at: "2026-12-31",
                due_at: "2099-02-01",
                returned_at: null,
                note: "",
              };
              ledgerLoans = ledgerLoans.map((item) =>
                item.candidate_id === candidateId
                  ? {
                      ...item,
                      ...activeLoan,
                      urgency: "normal" as const,
                      is_active: true,
                    }
                  : item,
              );
              return new Response(JSON.stringify({ active_loan: activeLoan }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const readLoanMatch = /^\\/api\\/reading-history\\/(\\d+)\\/loan$/.exec(path);
            if (readLoanMatch && method === "PUT") {
              const readId = Number(readLoanMatch[1]);
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              const activeLoan: LoanRecord = {
                id: nextLoanId++,
                candidate_id: null,
                read_id: readId,
                direction: (body.direction as "lent" | "borrowed" | "hold") ?? "lent",
                counterparty: String(body.counterparty ?? "Library"),
                loaned_at: String(body.loaned_at ?? "2026-01-01"),
                due_at: typeof body.due_at === "string" ? body.due_at : null,
                returned_at: null,
                note: typeof body.note === "string" ? body.note : "",
                hold_status:
                  body.direction === "hold"
                    ? ((body.hold_status as "waiting" | "ready" | "suspended") ?? "waiting")
                    : null,
                pickup_expires_at:
                  body.direction === "hold" && typeof body.pickup_expires_at === "string"
                    ? body.pickup_expires_at
                    : null,
              };
              return new Response(JSON.stringify({ active_loan: activeLoan }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const readReturnMatch = /^\\/api\\/reading-history\\/(\\d+)\\/loan\\/return$/.exec(path);
            if (readReturnMatch && method === "POST") {
              return new Response(JSON.stringify({ active_loan: null }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const readCheckoutMatch = /^\\/api\\/reading-history\\/(\\d+)\\/loan\\/checkout$/.exec(path);
            if (readCheckoutMatch && method === "POST") {
              const readId = Number(readCheckoutMatch[1]);
              const activeLoan: LoanRecord = {
                id: nextLoanId++,
                candidate_id: null,
                read_id: readId,
                direction: "borrowed",
                counterparty: "Seattle Public Library",
                loaned_at: "2026-12-31",
                due_at: "2099-03-01",
                returned_at: null,
                note: "",
              };
              return new Response(JSON.stringify({ active_loan: activeLoan }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (path === "/api/reading-history/scores" && method === "GET") {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (path === "/api/reading-history" && method === "GET") {
              return new Response(
                JSON.stringify({
                  items: pageProps.data.history,
                  total: pageProps.data.history.length,
                  has_more: false,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (path === "/api/lists" || path === "/api/relationships" || path === "/api/challenges") {
              return new Response(JSON.stringify({ items: [], lists: [], relationships: [], challenges: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            return realFetch(input, init);
          };

          const pageProps = $state({
            data: initialData,
            form: null as Record<string, unknown> | null,
          });

          (window as unknown as Record<string, unknown>).__loanBadgeHarness = {
            goToView: async (view: string, extra = "") => {
              await goto("/?view=" + view + extra);
              flushSync();
            },
            setHoldNextLedgerFetch: (hold: boolean) => {
              holdNextLedgerFetch = hold;
            },
            resolveDeferredLedgerFetches: () => {
              while (deferredLedgerResolvers.length > 0) {
                deferredLedgerResolvers.shift()?.();
              }
            },
          };

          mount(ReaderPage, {
            target: document.getElementById("app")!,
            props: pageProps as never,
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 90_000);

  afterAll(async () => {
    await session?.close();
  });

  it("keeps the header Loans overdue badge synchronized after latching LendingLedgerModal summary", async () => {
    const result = await session.evaluate<{
      initial: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterLedgerOpen: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterShortlistSaveOverdue: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterShortlistExtendDue: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterShortlistReturnOverdue: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterShortlistHoldCheckout: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterHistorySaveOverdue: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterHistoryReturnOverdue: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterHistorySaveExpiredHold: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterHistoryHoldCheckout: { badge: string | null; ariaLabel: string | null; title: string | null };
      afterModalReturnEarlyClose: { badge: string | null; ariaLabel: string | null; title: string | null };
    }>(`(async () => {
      const wait = (ms = 40) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (selector, timeoutMs = 4000) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          const el = document.querySelector(selector);
          if (el) return el;
          await wait(25);
        }
        throw new Error("Timed out waiting for selector: " + selector);
      };

      const readHeaderBadge = () => {
        const trigger = document.querySelector("[data-lending-ledger-trigger]");
        const badge = document.querySelector("[data-lending-ledger-overdue-badge]");
        return {
          badge: badge ? badge.textContent?.trim() ?? null : null,
          ariaLabel: trigger ? trigger.getAttribute("aria-label") : null,
          title: trigger ? trigger.getAttribute("title") : null,
        };
      };

      const setInputValue = (el, value) => {
        el.value = value;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      };

      const openBookDetails = async (id) => {
        ${OPEN_BOOK_DETAILS}
        await openDetails(id);
        await wait(40);
        const copyDetails = Array.from(document.querySelectorAll("[data-details-group]")).find((el) =>
          el.textContent?.includes("Your copy"),
        );
        if (copyDetails && !copyDetails.hasAttribute("open")) {
          copyDetails.setAttribute("open", "");
          await wait(20);
        }
      };

      const closeBookDetails = async () => {
        const closeBtn = document.querySelector("[data-book-details-close]");
        if (closeBtn) {
          closeBtn.click();
          await wait(40);
        }
      };

      await window.__loanBadgeHarness.goToView("saved");
      await wait(60);
      const initial = readHeaderBadge();

      // 1. Open LendingLedgerModal -> latches lendingLedgerOverdueOverride to server summary.overdue (3)
      document.querySelector("[data-lending-ledger-trigger]").click();
      await waitFor('[data-lending-ledger-row="999"]');
      await wait(40);
      const afterLedgerOpen = readHeaderBadge();

      // Close LendingLedgerModal
      (await waitFor('button[aria-label="Close Lending Ledger"]')).click();
      await wait(60);

      // 2. Shortlist / Book Details: save new overdue loan on book 203 -> 3 -> 4
      await openBookDetails(203);
      const openLoan203 = await waitFor('[data-book-loan-open="shortlist-203"]');
      openLoan203.click();
      await wait(30);
      setInputValue(await waitFor('[data-book-loan-counterparty="shortlist-203"]'), "Jordan");
      setInputValue(await waitFor('[data-book-loan-due="shortlist-203"]'), "2020-02-01");
      document.querySelector('[data-book-loan-save="shortlist-203"]').click();
      await wait(80);
      const afterShortlistSaveOverdue = readHeaderBadge();

      // 3. Book Details: extend book 203 due date to future -> 4 -> 3
      const editLoan203 = await waitFor('[data-book-loan-edit="shortlist-203"]');
      editLoan203.click();
      await wait(30);
      setInputValue(await waitFor('[data-book-loan-due="shortlist-203"]'), "2099-01-01");
      document.querySelector('[data-book-loan-save="shortlist-203"]').click();
      await wait(80);
      const afterShortlistExtendDue = readHeaderBadge();
      await closeBookDetails();

      // 4. Shortlist / Book Details: return overdue loan on book 201 -> 3 -> 2
      await openBookDetails(201);
      const returnLoan201 = await waitFor('[data-book-loan-return="shortlist-201"]');
      returnLoan201.click();
      await wait(80);
      const afterShortlistReturnOverdue = readHeaderBadge();
      await closeBookDetails();

      // 5. Shortlist / Book Details: checkout expired ready hold on book 202 -> 2 -> 1
      await openBookDetails(202);
      const checkoutHold202 = await waitFor('[data-book-loan-checkout="shortlist-202"]');
      checkoutHold202.click();
      await wait(80);
      const afterShortlistHoldCheckout = readHeaderBadge();
      await closeBookDetails();

      // 6. Reading History: navigate to History -> Read
      const historyNavBtn = Array.from(document.querySelectorAll("nav button")).find((btn) =>
        btn.textContent?.includes("History"),
      );
      if (!historyNavBtn) throw new Error("History nav button not found");
      historyNavBtn.click();
      const filterGroup = await waitFor('[aria-label="Filter history"]');
      const readTabBtn = Array.from(filterGroup.querySelectorAll("button")).find((btn) =>
        btn.textContent?.includes("Read"),
      );
      if (!readTabBtn) throw new Error("Read filter button not found");
      readTabBtn.click();
      await waitFor('[data-read-card="401"]');
      const openRead401 = await waitFor('[data-read-card="401"] [data-card-action="details"]');
      openRead401.click();
      await wait(60);

      // Save overdue loan on reading history item 401 -> 1 -> 2
      const openLoan401 = await waitFor('[data-book-loan-open="history-401"]');
      openLoan401.click();
      await wait(30);
      setInputValue(await waitFor('[data-book-loan-counterparty="history-401"]'), "Taylor");
      setInputValue(await waitFor('[data-book-loan-due="history-401"]'), "2020-03-01");
      document.querySelector('[data-book-loan-save="history-401"]').click();
      await wait(80);
      const afterHistorySaveOverdue = readHeaderBadge();

      // Return overdue loan on reading history item 401 -> 2 -> 1
      const returnLoan401 = await waitFor('[data-book-loan-return="history-401"]');
      returnLoan401.click();
      await wait(80);
      const afterHistoryReturnOverdue = readHeaderBadge();

      // Save expired ready hold on reading history item 401 -> 1 -> 2
      const openHold401 = await waitFor('[data-book-loan-open="history-401"]');
      openHold401.click();
      await wait(30);
      setInputValue(await waitFor('[data-book-loan-direction="history-401"]'), "hold");
      await wait(20);
      setInputValue(await waitFor('[data-book-loan-counterparty="history-401"]'), "Seattle Public Library");
      setInputValue(await waitFor('[data-book-hold-status="history-401"]'), "ready");
      setInputValue(await waitFor('[data-book-hold-pickup="history-401"]'), "2020-03-05");
      document.querySelector('[data-book-loan-save="history-401"]').click();
      await wait(80);
      const afterHistorySaveExpiredHold = readHeaderBadge();

      // Checkout expired ready hold on reading history item 401 -> 2 -> 1
      const checkoutHold401 = await waitFor('[data-book-loan-checkout="history-401"]');
      checkoutHold401.click();
      await wait(80);
      const afterHistoryHoldCheckout = readHeaderBadge();

      // 7. LendingLedgerModal: return unhydrated overdue loan (id 999) and close modal
      // before its background /api/loans refresh completes -> 1 -> 0
      document.querySelector("[data-lending-ledger-trigger]").click();
      const returnRow999 = await waitFor('[data-ledger-return="999"]');
      window.__loanBadgeHarness.setHoldNextLedgerFetch(true);
      returnRow999.click();
      await wait(60);
      (await waitFor('button[aria-label="Close Lending Ledger"]')).click();
      await wait(60);
      const afterModalReturnEarlyClose = readHeaderBadge();
      window.__loanBadgeHarness.resolveDeferredLedgerFetches();

      return {
        initial,
        afterLedgerOpen,
        afterShortlistSaveOverdue,
        afterShortlistExtendDue,
        afterShortlistReturnOverdue,
        afterShortlistHoldCheckout,
        afterHistorySaveOverdue,
        afterHistoryReturnOverdue,
        afterHistorySaveExpiredHold,
        afterHistoryHoldCheckout,
        afterModalReturnEarlyClose,
      };
    })()`);

    expect(result.initial).toEqual({
      badge: "2",
      ariaLabel: "Loans (2 overdue)",
      title: "Lending ledger (2 overdue)",
    });
    expect(result.afterLedgerOpen).toEqual({
      badge: "3",
      ariaLabel: "Loans (3 overdue)",
      title: "Lending ledger (3 overdue)",
    });
    expect(result.afterShortlistSaveOverdue).toEqual({
      badge: "4",
      ariaLabel: "Loans (4 overdue)",
      title: "Lending ledger (4 overdue)",
    });
    expect(result.afterShortlistExtendDue).toEqual({
      badge: "3",
      ariaLabel: "Loans (3 overdue)",
      title: "Lending ledger (3 overdue)",
    });
    expect(result.afterShortlistReturnOverdue).toEqual({
      badge: "2",
      ariaLabel: "Loans (2 overdue)",
      title: "Lending ledger (2 overdue)",
    });
    expect(result.afterShortlistHoldCheckout).toEqual({
      badge: "1",
      ariaLabel: "Loans (1 overdue)",
      title: "Lending ledger (1 overdue)",
    });
    expect(result.afterHistorySaveOverdue).toEqual({
      badge: "2",
      ariaLabel: "Loans (2 overdue)",
      title: "Lending ledger (2 overdue)",
    });
    expect(result.afterHistoryReturnOverdue).toEqual({
      badge: "1",
      ariaLabel: "Loans (1 overdue)",
      title: "Lending ledger (1 overdue)",
    });
    expect(result.afterHistorySaveExpiredHold).toEqual({
      badge: "2",
      ariaLabel: "Loans (2 overdue)",
      title: "Lending ledger (2 overdue)",
    });
    expect(result.afterHistoryHoldCheckout).toEqual({
      badge: "1",
      ariaLabel: "Loans (1 overdue)",
      title: "Lending ledger (1 overdue)",
    });
    expect(result.afterModalReturnEarlyClose).toEqual({
      badge: null,
      ariaLabel: "Loans",
      title: "Open lending ledger",
    });
  }, 60_000);
});
