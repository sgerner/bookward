import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("LendingLedgerModal in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_lending_ledger_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_LendingLedgerHost.svelte": `
          <script lang="ts">
            import { flushSync } from "svelte";
            import LendingLedgerModal, {
              type LendingLedgerMutationEvent,
            } from "./LendingLedgerModal.svelte";
            import type {
              LoanLedgerItem,
              LoanLedgerSummary,
            } from "#lib/book-loans.js";

            let open = $state(false);
            let opener = $state.raw<Element | null>(null);
            let overdueCount = $state(2);
            const selectedBooks: LoanLedgerItem[] = [];
            const mutations: LendingLedgerMutationEvent[] = [];

            function openLedger(trigger?: Element | null) {
              opener = trigger ?? document.activeElement;
              open = true;
            }

            function handleSelectBook(item: LoanLedgerItem) {
              selectedBooks.push(item);
              flushSync(() => {
                open = false;
              });
            }

            function handleLoanMutated(event: LendingLedgerMutationEvent) {
              mutations.push(event);
            }

            function handleSummaryLoaded(summary: LoanLedgerSummary) {
              overdueCount = summary.overdue;
            }

            (window as unknown as Record<string, unknown>).__ledgerHost = {
              isOpen: () => open,
              getOverdueCount: () => overdueCount,
              getSelectedBooks: () => [...selectedBooks],
              getMutations: () => [...mutations],
              clearTracking: () => {
                selectedBooks.length = 0;
                mutations.length = 0;
              },
            };
          </script>

          <main class="p-6">
            <button
              type="button"
              id="header-loans-btn"
              data-lending-ledger-trigger
              onclick={(e) => openLedger(e.currentTarget)}
            >
              Loans
              {#if overdueCount > 0}
                <span data-lending-ledger-overdue-badge>{overdueCount}</span>
              {/if}
            </button>
            <LendingLedgerModal
              {open}
              {opener}
              profileHeaders={{ "x-bookward-profile": "default" }}
              onClose={() => (open = false)}
              onSelectBook={handleSelectBook}
              onLoanMutated={handleLoanMutated}
              onSummaryLoaded={handleSummaryLoaded}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_lending_ledger_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_LendingLedgerHost.svelte";

          document.documentElement.dataset.theme = "cerberus";

          type MockLoan = {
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
            pickup_expires_at?: string | null;
            book_title: string;
            book_author: string;
            book_scope: "shortlist" | "candidate" | "history" | "orphaned";
            target_view: "saved" | "discover" | "decisions" | null;
            candidate_status: string | null;
            urgency: "overdue" | "due_soon" | "normal";
            is_active: boolean;
          };

          const initialLoans: MockLoan[] = [
            {
              id: 1,
              candidate_id: 101,
              read_id: null,
              direction: "lent",
              counterparty: "Maya Chen",
              loaned_at: "2026-11-28",
              due_at: "2026-12-26",
              returned_at: null,
              note: "Paperback copy",
              book_title: "Piranesi",
              book_author: "Susanna Clarke",
              book_scope: "shortlist",
              target_view: "saved",
              candidate_status: "saved",
              urgency: "overdue",
              is_active: true,
            },
            {
              id: 2,
              candidate_id: null,
              read_id: 202,
              direction: "borrowed",
              counterparty: "Seattle Public Library",
              loaned_at: "2026-12-08",
              due_at: "2026-12-29",
              returned_at: null,
              note: "",
              book_title: "The Left Hand of Darkness",
              book_author: "Ursula K. Le Guin",
              book_scope: "history",
              target_view: "decisions",
              candidate_status: null,
              urgency: "overdue",
              is_active: true,
            },
            {
              id: 3,
              candidate_id: null,
              read_id: 203,
              direction: "lent",
              counterparty: "David Park",
              loaned_at: "2026-12-12",
              due_at: "2027-01-03",
              returned_at: null,
              note: "",
              book_title: "Orbital",
              book_author: "Samantha Harvey",
              book_scope: "history",
              target_view: "decisions",
              candidate_status: null,
              urgency: "due_soon",
              is_active: true,
            },
            {
              id: 4,
              candidate_id: 104,
              read_id: null,
              direction: "hold",
              counterparty: "Seattle Public Library",
              loaned_at: "2026-12-10",
              due_at: null,
              returned_at: null,
              note: "",
              hold_status: "ready",
              pickup_expires_at: "2027-01-02",
              book_title: "Drive Your Plow Over the Bones of the Dead",
              book_author: "Olga Tokarczuk",
              book_scope: "shortlist",
              target_view: "saved",
              candidate_status: "saved",
              urgency: "normal",
              is_active: true,
            },
            {
              id: 5,
              candidate_id: null,
              read_id: null,
              direction: "lent",
              counterparty: "Maya Chen",
              loaned_at: "2026-09-01",
              due_at: "2026-09-20",
              returned_at: "2026-09-18",
              note: "Returned in great shape",
              book_title: "Deleted book",
              book_author: "",
              book_scope: "orphaned",
              target_view: null,
              candidate_status: null,
              urgency: "normal",
              is_active: false,
            },
          ];

          let loans: MockLoan[] = structuredClone(initialLoans);
          let failLoansQueue: string[] = [];
          let pendingLoansResolver: (() => void) | null = null;
          let holdNextLoans = false;
          const fetchCalls: string[] = [];

          (window as unknown as Record<string, unknown>).__fetchCalls = fetchCalls;
          (window as unknown as Record<string, unknown>).__ledgerControl = {
            resetData: () => {
              loans = structuredClone(initialLoans);
              failLoansQueue = [];
              holdNextLoans = false;
              pendingLoansResolver?.();
              pendingLoansResolver = null;
              fetchCalls.length = 0;
            },
            setLoans: (nextLoans: MockLoan[]) => {
              loans = structuredClone(nextLoans);
            },
            failNextLoans: (msg: string) => {
              failLoansQueue.push(msg);
            },
            holdNextLoansResponse: () => {
              holdNextLoans = true;
            },
            releaseLoansResponse: () => {
              const resolve = pendingLoansResolver;
              pendingLoansResolver = null;
              resolve?.();
            },
          };

          function buildLedgerResponse(urlObj: URL) {
            const status = urlObj.searchParams.get("status") || "active";
            const direction = urlObj.searchParams.get("direction") || "";
            const counterparty = (urlObj.searchParams.get("counterparty") || "").trim().toLowerCase();
            const overdueOnly = urlObj.searchParams.get("overdue_only") === "true";

            const summary = {
              active_lent: loans.filter((l) => l.is_active && l.direction === "lent").length,
              active_borrowed: loans.filter((l) => l.is_active && l.direction === "borrowed").length,
              active_holds: loans.filter((l) => l.is_active && l.direction === "hold").length,
              active_total: loans.filter((l) => l.is_active).length,
              overdue: loans.filter((l) => l.is_active && l.urgency === "overdue").length,
              due_soon: loans.filter((l) => l.is_active && l.urgency === "due_soon").length,
              returned: loans.filter((l) => !l.is_active).length,
            };

            const cpMap = new Map<string, { counterparty: string; active_count: number; total_count: number }>();
            for (const l of loans) {
              const key = l.counterparty.toLowerCase();
              const existing = cpMap.get(key) ?? { counterparty: l.counterparty, active_count: 0, total_count: 0 };
              existing.total_count += 1;
              if (l.is_active) existing.active_count += 1;
              cpMap.set(key, existing);
            }
            const counterparties = [...cpMap.values()].sort(
              (a, b) => b.active_count - a.active_count || a.counterparty.localeCompare(b.counterparty),
            );

            const items = loans.filter((l) => {
              if (status === "active" && !l.is_active) return false;
              if (status === "returned" && l.is_active) return false;
              if (direction && l.direction !== direction) return false;
              if (counterparty && l.counterparty.toLowerCase() !== counterparty) return false;
              if (overdueOnly && !(l.is_active && l.urgency === "overdue")) return false;
              return true;
            });

            return { items, summary, counterparties, total: items.length };
          }

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input.toString();
            const method = init?.method ?? "GET";
            fetchCalls.push(method + " " + url);

            if (url.startsWith("/api/loans")) {
              if (holdNextLoans) {
                holdNextLoans = false;
                await new Promise<void>((resolve) => {
                  pendingLoansResolver = resolve;
                });
                if (init?.signal?.aborted) {
                  throw new DOMException("Aborted", "AbortError");
                }
              }
              if (failLoansQueue.length > 0) {
                const message = failLoansQueue.shift()!;
                return new Response(JSON.stringify({ message }), {
                  status: 503,
                  headers: { "content-type": "application/json" },
                });
              }
              const parsed = new URL(url, "http://bookward.test");
              return new Response(JSON.stringify(buildLedgerResponse(parsed)), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const returnMatch = url.match(/^\\/api\\/(recommendations|reading-history)\\/(\\d+)\\/loan\\/return$/);
            if (returnMatch && method === "POST") {
              const scope = returnMatch[1];
              const id = Number(returnMatch[2]);
              const target = loans.find((l) =>
                l.is_active && (scope === "recommendations" ? l.candidate_id === id : l.read_id === id),
              );
              if (target) {
                target.is_active = false;
                target.returned_at = "2026-12-30";
                target.urgency = "normal";
              }
              return new Response(JSON.stringify({ id, active_loan: null, returned_loan: target ?? null }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            const checkoutMatch = url.match(/^\\/api\\/(recommendations|reading-history)\\/(\\d+)\\/loan\\/checkout$/);
            if (checkoutMatch && method === "POST") {
              const scope = checkoutMatch[1];
              const id = Number(checkoutMatch[2]);
              const target = loans.find((l) =>
                l.is_active && l.direction === "hold" && (scope === "recommendations" ? l.candidate_id === id : l.read_id === id),
              );
              if (target) {
                target.direction = "borrowed";
                target.hold_status = null;
                target.pickup_expires_at = null;
                target.loaned_at = "2026-12-30";
                target.due_at = "2027-01-13";
                target.urgency = "normal";
              }
              return new Response(JSON.stringify({ id, active_loan: target ?? null }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            return new Response(JSON.stringify({ message: "Not found" }), { status: 404 });
          };

          const root = document.createElement("div");
          document.body.appendChild(root);
          mount(Host, { target: root });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 800 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForSelector(selector: string, timeoutMs = 4000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const found = await session.evaluate(
        `Boolean(document.querySelector(${JSON.stringify(selector)}))`,
      );
      if (found) return;
      await new Promise((r) => setTimeout(r, 30));
    }
    throw new Error(`Timed out waiting for selector: ${selector}`);
  }

  it("opens from header trigger, displays summary counts, and filters by borrower, direction, overdue, and status", async () => {
    await session.evaluate(`
      window.__ledgerControl.resetData();
      window.__ledgerHost.clearTracking();
      document.querySelector("#header-loans-btn").click();
    `);
    await waitForSelector('[data-lending-ledger-row="1"]');

    const summary = await session.evaluate(`({
      overdue: document.querySelector("[data-ledger-summary-overdue]")?.textContent?.trim(),
      dueSoon: document.querySelector("[data-ledger-summary-due-soon]")?.textContent?.trim(),
      active: document.querySelector("[data-ledger-summary-active]")?.textContent?.trim(),
      returned: document.querySelector("[data-ledger-summary-returned]")?.textContent?.trim(),
      rowCount: document.querySelectorAll("[data-lending-ledger-row]").length,
    })`);
    expect(summary).toEqual({
      overdue: "2 Overdue",
      dueSoon: "1 Due soon",
      active: "4 Active",
      returned: "1 Returned",
      rowCount: 4,
    });

    // Filter by borrower Maya Chen
    await session.evaluate(`(() => {
      const select = document.querySelector("[data-ledger-counterparty-select]");
      select.value = "Maya Chen";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await new Promise((r) => setTimeout(r, 120));
    const mayaRows = await session.evaluate(
      `[...document.querySelectorAll("[data-lending-ledger-row]")].map(el => el.getAttribute("data-lending-ledger-row"))`,
    );
    expect(mayaRows).toEqual(["1"]);

    // Switch to Returned tab -> shows orphaned row gracefully without Open or Mark returned buttons
    await session.evaluate(`
      document.querySelector('[data-ledger-status="returned"]').click();
    `);
    await waitForSelector('[data-lending-ledger-row="5"]');
    const orphanState = await session.evaluate(`({
      title: document.querySelector('[data-ledger-orphaned-title="5"]')?.textContent?.trim(),
      hasOpenBtn: Boolean(document.querySelector('[data-ledger-open="5"]')),
      hasReturnBtn: Boolean(document.querySelector('[data-ledger-return="5"]')),
    })`);
    expect(orphanState).toEqual({
      title: "Deleted book",
      hasOpenBtn: false,
      hasReturnBtn: false,
    });

    // Reset borrower filter and test Overdue only toggle (auto-switches back to active)
    await session.evaluate(`(() => {
      const select = document.querySelector("[data-ledger-counterparty-select]");
      select.value = "";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      document.querySelector("[data-ledger-overdue-toggle]").click();
    })()`);
    await new Promise((r) => setTimeout(r, 120));
    const overdueRows = await session.evaluate(
      `[...document.querySelectorAll("[data-lending-ledger-row]")].map(el => el.getAttribute("data-lending-ledger-row"))`,
    );
    expect(overdueRows).toEqual(["1", "2"]);
  });

  it("supports inline Mark returned, Check out hold, book navigation, and error retry", async () => {
    // Reset overdue filter so all 4 active loans are visible
    await session.evaluate(`
      document.querySelector("[data-ledger-overdue-toggle]").click();
    `);
    await waitForSelector('[data-lending-ledger-row="4"]');

    // Mark Piranesi (id=1) returned while focused
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-ledger-return="1"]');
      btn.focus();
      btn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 150));

    const afterReturn = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        hasRow1: Boolean(document.querySelector('[data-lending-ledger-row="1"]')),
        overdueBadge: document.querySelector("[data-lending-ledger-overdue-badge]")?.textContent?.trim(),
        summaryReturned: document.querySelector("[data-ledger-summary-returned]")?.textContent?.trim(),
        mutations: window.__ledgerHost.getMutations().map(m => ({ action: m.action, candidateId: m.candidateId, activeLoan: m.activeLoan })),
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        activeReturnId: active?.getAttribute?.("data-ledger-return") ?? null,
      };
    })()`);
    expect(afterReturn).toEqual({
      hasRow1: false,
      overdueBadge: "1",
      summaryReturned: "2 Returned",
      mutations: [{ action: "return", candidateId: 101, activeLoan: null }],
      focusInsideDialog: true,
      activeReturnId: "2",
    });

    // Check out hold for Drive Your Plow Over the Bones of the Dead (id=4) while focused
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-ledger-checkout="4"]');
      btn.focus();
      btn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 150));
    const afterCheckout = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        hasCheckoutBtn: Boolean(document.querySelector('[data-ledger-checkout="4"]')),
        hasReturnBtn: Boolean(document.querySelector('[data-ledger-return="4"]')),
        lastAction: window.__ledgerHost.getMutations().at(-1)?.action,
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        activeReturnId: active?.getAttribute?.("data-ledger-return") ?? null,
      };
    })()`);
    expect(afterCheckout).toEqual({
      hasCheckoutBtn: false,
      hasReturnBtn: true,
      lastAction: "checkout",
      focusInsideDialog: true,
      activeReturnId: "4",
    });

    // Clicking a book title closes the modal and emits onSelectBook
    await session.evaluate(`
      document.querySelector('[data-ledger-book-title="2"]').click();
    `);
    await new Promise((r) => setTimeout(r, 80));
    const navState = await session.evaluate(`({
      isOpen: window.__ledgerHost.isOpen(),
      selectedTitles: window.__ledgerHost.getSelectedBooks().map(b => b.book_title),
    })`);
    expect(navState).toEqual({
      isOpen: false,
      selectedTitles: ["The Left Hand of Darkness"],
    });

    // Error state and Retry recovery (verify focus parked during loading and restored on ready)
    await session.evaluate(`
      window.__ledgerControl.failNextLoans("Engine temporarily unavailable");
      document.querySelector("#header-loans-btn").click();
    `);
    await waitForSelector('[data-ledger-retry]');
    const errText = await session.evaluate(
      `document.querySelector('[data-lending-ledger-modal] p[role="alert"]')?.textContent?.trim()`,
    );
    expect(errText).toBe("Engine temporarily unavailable");

    await session.evaluate(`(() => {
      window.__ledgerControl.holdNextLoansResponse();
      const retryBtn = document.querySelector('[data-ledger-retry]');
      retryBtn.focus();
      retryBtn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 60));

    const duringRetryLoad = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        isBody: active === document.body,
      };
    })()`);
    expect(duringRetryLoad).toEqual({
      focusInsideDialog: true,
      isBody: false,
    });

    await session.evaluate(`window.__ledgerControl.releaseLoansResponse()`);
    await waitForSelector('[data-lending-ledger-row="2"]');
    await new Promise((r) => setTimeout(r, 60));

    const afterRetryReady = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        activeReturnId: active?.getAttribute?.("data-ledger-return") ?? null,
      };
    })()`);
    expect(afterRetryReady).toEqual({
      focusInsideDialog: true,
      activeReturnId: "2",
    });
  });

  it("preserves keyboard focus across hold-filtered checkout, Reset filters, status=all return, last-loan return, and repeated retry errors", async () => {
    // Close modal if still open and reset data
    await session.evaluate(`(() => {
      const closeBtn = document.querySelector('button[aria-label="Close Lending Ledger"]');
      if (closeBtn) closeBtn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 120));

    await session.evaluate(`
      window.__ledgerControl.resetData();
      window.__ledgerHost.clearTracking();
      document.querySelector("#header-loans-btn").click();
    `);
    await waitForSelector('[data-lending-ledger-row="1"]');

    // 1. Hold-filtered checkout unmounts the only hold row -> focus moves to Reset filters inside dialog
    await session.evaluate(`(() => {
      const select = document.querySelector("[data-ledger-direction-select]");
      select.value = "hold";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForSelector('[data-ledger-checkout="4"]');

    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-ledger-checkout="4"]');
      btn.focus();
      btn.click();
    })()`);
    await waitForSelector('[data-ledger-reset-filters]');
    await new Promise((r) => setTimeout(r, 60));

    const afterHoldFilteredCheckout = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        isResetFilters: active?.hasAttribute?.("data-ledger-reset-filters") ?? false,
      };
    })()`);
    expect(afterHoldFilteredCheckout).toEqual({
      focusInsideDialog: true,
      isResetFilters: true,
    });

    // 2. Clicking Reset filters while focused moves focus to [data-ledger-status="active"] inside dialog
    await session.evaluate(`(() => {
      const resetBtn = document.querySelector('[data-ledger-reset-filters]');
      resetBtn.focus();
      resetBtn.click();
    })()`);
    await waitForSelector('[data-lending-ledger-row="1"]');
    await new Promise((r) => setTimeout(r, 60));

    const afterResetFilters = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        activeStatus: active?.getAttribute?.("data-ledger-status") ?? null,
      };
    })()`);
    expect(afterResetFilters).toEqual({
      focusInsideDialog: true,
      activeStatus: "active",
    });

    // 3. Returning a loan under status="all" keeps the row visible -> focus moves to [data-ledger-open]
    await session.evaluate(`
      document.querySelector('[data-ledger-status="all"]').click();
    `);
    await waitForSelector('[data-lending-ledger-row="5"]');

    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-ledger-return="1"]');
      btn.focus();
      btn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 150));

    const afterAllStatusReturn = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        hasReturnBtn1: Boolean(document.querySelector('[data-ledger-return="1"]')),
        activeOpenId: active?.getAttribute?.("data-ledger-open") ?? null,
      };
    })()`);
    expect(afterAllStatusReturn).toEqual({
      focusInsideDialog: true,
      hasReturnBtn1: false,
      activeOpenId: "1",
    });

    // 4. Returning the last active loan with no active filters -> focus stays inside dialog
    await session.evaluate(`(() => {
      window.__ledgerControl.setLoans([{
        id: 10,
        candidate_id: 110,
        read_id: null,
        direction: "lent",
        counterparty: "Maya Chen",
        loaned_at: "2026-12-01",
        due_at: "2026-12-28",
        returned_at: null,
        note: "",
        book_title: "Only Loan",
        book_author: "Test Author",
        book_scope: "shortlist",
        target_view: "saved",
        candidate_status: "saved",
        urgency: "overdue",
        is_active: true,
      }]);
      document.querySelector('[data-ledger-status="active"]').click();
    })()`);
    await waitForSelector('[data-ledger-return="10"]');

    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-ledger-return="10"]');
      btn.focus();
      btn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 150));

    const afterLastLoanReturn = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        rowCount: document.querySelectorAll("[data-lending-ledger-row]").length,
        hasResetFilters: Boolean(document.querySelector("[data-ledger-reset-filters]")),
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        isBody: active === document.body,
      };
    })()`);
    expect(afterLastLoanReturn).toEqual({
      rowCount: 0,
      hasResetFilters: false,
      focusInsideDialog: true,
      isBody: false,
    });

    // 5. Repeated Retry error reconciles focus back to [data-ledger-retry]
    await session.evaluate(`(() => {
      const closeBtn = document.querySelector('button[aria-label="Close Lending Ledger"]');
      closeBtn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 120));

    await session.evaluate(`
      window.__ledgerControl.failNextLoans("First failure");
      window.__ledgerControl.failNextLoans("Second failure");
      document.querySelector("#header-loans-btn").click();
    `);
    await waitForSelector('[data-ledger-retry]');

    await session.evaluate(`(() => {
      const retryBtn = document.querySelector('[data-ledger-retry]');
      retryBtn.focus();
      retryBtn.click();
    })()`);
    await new Promise((r) => setTimeout(r, 150));

    const afterSecondRetryError = await session.evaluate(`(() => {
      const dialog = document.querySelector("dialog[open]");
      const active = document.activeElement;
      return {
        errText: document.querySelector('[data-lending-ledger-modal] p[role="alert"]')?.textContent?.trim(),
        focusInsideDialog: Boolean(dialog && active && dialog.contains(active) && active !== dialog),
        isRetryBtn: active?.hasAttribute?.("data-ledger-retry") ?? false,
      };
    })()`);
    expect(afterSecondRetryError).toEqual({
      errText: "Second failure",
      focusInsideDialog: true,
      isRetryBtn: true,
    });
  });
});
