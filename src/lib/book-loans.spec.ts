import { describe, expect, it } from "vitest";
import {
  applyOverdueCountDelta,
  formatLoanBadgeText,
  formatLoanDueText,
  getLoanUrgency,
  isOverdueActiveLoan,
  isValidIsoDate,
  normalizeBookLoan,
  normalizeLoanLedgerResponse,
  parseBookHoldCheckoutPayload,
  parseBookLoanPayload,
  parseLoanDirectionFilter,
  parseLoanStatusFilter,
  parseOnHoldFlagQuery,
  parseOnLoanFlagQuery,
  parseOverdueOnlyQuery,
} from "./book-loans.js";
import { buildViewUrl, readUrlViewState } from "./page-state.js";

describe("book-loans helpers", () => {
  it("validates strict ISO YYYY-MM-DD dates", () => {
    expect(isValidIsoDate("2026-12-18")).toBe(true);
    expect(isValidIsoDate("2024-02-29")).toBe(true);
    expect(isValidIsoDate("2026-02-29")).toBe(false);
    expect(isValidIsoDate("2026-13-01")).toBe(false);
    expect(isValidIsoDate("12/18/2026")).toBe(false);
    expect(isValidIsoDate("20261218")).toBe(false);
  });

  it("validates and normalizes loan payloads", () => {
    const valid = parseBookLoanPayload({
      direction: "Borrowed",
      counterparty: "  Seattle Public Library  ",
      loaned_at: "2026-12-10",
      due_at: "2026-12-24",
      note: "  Libby checkout  ",
    });
    expect(valid).toEqual({
      ok: true,
      value: {
        direction: "borrowed",
        counterparty: "Seattle Public Library",
        loaned_at: "2026-12-10",
        due_at: "2026-12-24",
        note: "Libby checkout",
      },
    });

    expect(
      parseBookLoanPayload({ direction: "other", counterparty: "Sam" }).ok,
    ).toBe(false);
    expect(
      parseBookLoanPayload({ direction: "lent", counterparty: "   " }).ok,
    ).toBe(false);
    expect(
      parseBookLoanPayload({
        direction: "lent",
        counterparty: "Sam",
        loaned_at: "not-a-date",
      }).ok,
    ).toBe(false);
    expect(
      parseBookLoanPayload({
        direction: "lent",
        counterparty: "Sam",
        loaned_at: "2026-12-10",
        due_at: "2026-02-30",
      }).ok,
    ).toBe(false);
  });

  it("classifies overdue, due soon (<= 7 days), and normal loans", () => {
    const today = "2026-12-18";
    expect(getLoanUrgency({ due_at: "2026-12-16" }, today)).toBe("overdue");
    expect(getLoanUrgency({ due_at: "2026-12-18" }, today)).toBe("due_soon");
    expect(getLoanUrgency({ due_at: "2026-12-25" }, today)).toBe("due_soon");
    expect(getLoanUrgency({ due_at: "2026-12-26" }, today)).toBe("normal");
    expect(getLoanUrgency({ due_at: null }, today)).toBe("normal");

    expect(formatLoanDueText({ due_at: "2026-12-16" }, today)).toBe(
      "Overdue 2d (2026-12-16)",
    );
    expect(formatLoanDueText({ due_at: "2026-12-18" }, today)).toBe(
      "Due today (2026-12-18)",
    );
    expect(formatLoanDueText({ due_at: "2026-12-21" }, today)).toBe(
      "Due in 3d (2026-12-21)",
    );
    expect(formatLoanDueText({ due_at: "2027-01-05" }, today)).toBe(
      "Due 2027-01-05",
    );
  });

  it("formats badge labels and normalizes stored loans", () => {
    expect(
      formatLoanBadgeText({ direction: "borrowed", counterparty: "Libby" }),
    ).toBe("Borrowed · Libby");
    expect(
      formatLoanBadgeText({ direction: "lent", counterparty: "Maya" }),
    ).toBe("Lent · Maya");

    expect(
      normalizeBookLoan({
        id: 7,
        candidate_id: 14,
        read_id: null,
        direction: "lent",
        counterparty: "Maya",
        loaned_at: "2026-12-10",
        due_at: "2026-12-20",
        returned_at: null,
        note: "Hardcover",
      }),
    ).toEqual({
      id: 7,
      candidate_id: 14,
      read_id: null,
      direction: "lent",
      counterparty: "Maya",
      loaned_at: "2026-12-10",
      due_at: "2026-12-20",
      returned_at: null,
      note: "Hardcover",
    });
    expect(normalizeBookLoan(null)).toBeNull();
  });

  it("parses on_loan_only query strings and round-trips shortlist URL state", () => {
    expect(parseOnLoanFlagQuery("1")).toBe(true);
    expect(parseOnLoanFlagQuery("true")).toBe(true);
    expect(parseOnLoanFlagQuery("0")).toBe(false);
    expect(parseOnLoanFlagQuery(null)).toBe(false);

    const base = new URL("https://bookward.test/");
    const built = buildViewUrl(base, {
      view: "saved",
      onLoanOnly: true,
    });
    expect(built.searchParams.get("on_loan_only")).toBe("1");
    const parsed = readUrlViewState(built);
    expect(parsed.view).toBe("saved");
    expect(parsed.onLoanOnly).toBe(true);

    const discoverUrl = buildViewUrl(base, {
      view: "discover",
      onLoanOnly: true,
    });
    expect(discoverUrl.searchParams.has("on_loan_only")).toBe(false);
  });

  it("validates and normalizes library hold payloads and rejects invalid hold inputs", () => {
    const parsed = parseBookLoanPayload({
      direction: "hold",
      counterparty: "  Seattle Public Library  ",
      loaned_at: "2026-12-10",
      hold_status: "ready",
      queue_position: 1,
      estimated_wait_days: 0,
      pickup_expires_at: "2026-12-21",
      note: "  Libby pickup  ",
    });
    expect(parsed).toEqual({
      ok: true,
      value: {
        direction: "hold",
        counterparty: "Seattle Public Library",
        loaned_at: "2026-12-10",
        due_at: null,
        note: "Libby pickup",
        hold_status: "ready",
        queue_position: 1,
        estimated_wait_days: 0,
        pickup_expires_at: "2026-12-21",
      },
    });

    const normalized = normalizeBookLoan({
      id: 21,
      candidate_id: 14,
      read_id: null,
      direction: "hold",
      counterparty: "Seattle Public Library",
      loaned_at: "2026-12-10",
      due_at: null,
      returned_at: null,
      note: "Libby pickup",
      hold_status: "ready",
      queue_position: 1,
      estimated_wait_days: 0,
      pickup_expires_at: "2026-12-21",
    });
    expect(normalized).toMatchObject({
      direction: "hold",
      hold_status: "ready",
      queue_position: 1,
      estimated_wait_days: 0,
      pickup_expires_at: "2026-12-21",
    });

    expect(
      parseBookLoanPayload({
        direction: "hold",
        counterparty: "Seattle Public Library",
        hold_status: "invalid_status",
      }).ok,
    ).toBe(false);

    expect(
      parseBookLoanPayload({
        direction: "hold",
        counterparty: "Seattle Public Library",
        queue_position: 0,
      }).ok,
    ).toBe(false);

    expect(
      parseBookLoanPayload({
        direction: "hold",
        counterparty: "Seattle Public Library",
        pickup_expires_at: "12/21/2026",
      }).ok,
    ).toBe(false);

    const borrowedIgnoresHold = parseBookLoanPayload({
      direction: "borrowed",
      counterparty: "Seattle Public Library",
      loaned_at: "2026-12-10",
      hold_status: "waiting",
      queue_position: 3,
    });
    expect(borrowedIgnoresHold).toEqual({
      ok: true,
      value: {
        direction: "borrowed",
        counterparty: "Seattle Public Library",
        loaned_at: "2026-12-10",
        due_at: null,
        note: "",
      },
    });
  });

  it("computes hold pickup urgency and suppresses alerts for suspended holds", () => {
    const today = "2026-12-18";
    const baseHold = {
      id: 30,
      candidate_id: 14,
      read_id: null,
      direction: "hold" as const,
      counterparty: "Central Library",
      loaned_at: "2026-12-10",
      due_at: null,
      returned_at: null,
      note: "",
      hold_status: "ready" as const,
      queue_position: null,
      estimated_wait_days: null,
      pickup_expires_at: "2026-12-21",
    };

    expect(getLoanUrgency(baseHold, today)).toBe("due_soon");
    expect(formatLoanBadgeText(baseHold)).toBe("Hold · Central Library · Ready");
    expect(formatLoanDueText(baseHold, today)).toBe("Pickup in 3d (2026-12-21)");

    expect(
      getLoanUrgency({ ...baseHold, pickup_expires_at: "2026-12-22" }, today),
    ).toBe("normal");

    expect(
      getLoanUrgency({ ...baseHold, pickup_expires_at: "2026-12-16" }, today),
    ).toBe("overdue");
    expect(
      formatLoanDueText({ ...baseHold, pickup_expires_at: "2026-12-16" }, today),
    ).toBe("Pickup overdue 2d (2026-12-16)");

    expect(
      getLoanUrgency(
        {
          ...baseHold,
          hold_status: "suspended",
          pickup_expires_at: "2026-12-16",
        },
        today,
      ),
    ).toBe("normal");
    expect(
      formatLoanBadgeText({ ...baseHold, hold_status: "suspended" }),
    ).toBe("Hold · Central Library · Suspended");

    const waitingHold = {
      ...baseHold,
      hold_status: "waiting" as const,
      queue_position: 4,
      estimated_wait_days: 14,
      pickup_expires_at: null,
    };
    expect(getLoanUrgency(waitingHold, today)).toBe("normal");
    expect(formatLoanBadgeText(waitingHold)).toBe(
      "Hold · Central Library · Waiting · #4",
    );
    expect(formatLoanDueText(waitingHold, today)).toBe("Est. wait 14d");

    // A deadline left over from "ready" no longer alerts.
    for (const hold_status of ["waiting", "suspended"] as const) {
      const stale = { ...waitingHold, hold_status, pickup_expires_at: "2026-12-16" };
      expect(getLoanUrgency(stale, today)).toBe("normal");
      expect(formatLoanDueText(stale, today)).toBe("Est. wait 14d");
    }
  });

  it("validates hold checkout payloads and round-trips on_hold_only URL state", () => {
    expect(parseBookHoldCheckoutPayload(null)).toEqual({ ok: true, value: {} });
    expect(
      parseBookHoldCheckoutPayload({
        loaned_at: "2026-12-19",
        due_at: "2027-01-02",
        note: "  Picked up  ",
      }),
    ).toEqual({
      ok: true,
      value: {
        loaned_at: "2026-12-19",
        due_at: "2027-01-02",
        note: "Picked up",
      },
    });
    expect(parseBookHoldCheckoutPayload({ due_at: "not-a-date" }).ok).toBe(
      false,
    );

    expect(parseOnHoldFlagQuery("1")).toBe(true);
    expect(parseOnHoldFlagQuery("false")).toBe(false);

    const base = new URL("https://bookward.test/");
    const savedUrl = buildViewUrl(base, {
      view: "saved",
      onHoldOnly: true,
    });
    expect(savedUrl.searchParams.get("on_hold_only")).toBe("1");

    const parsed = readUrlViewState(savedUrl);
    expect(parsed.view).toBe("saved");
    expect(parsed.onHoldOnly).toBe(true);
    expect(parsed.onLoanOnly).toBeUndefined();

    const discoverUrl = buildViewUrl(base, {
      view: "discover",
      onHoldOnly: true,
    });
    expect(discoverUrl.searchParams.has("on_hold_only")).toBe(false);
  });

  it("parses lending ledger query filters and normalizes ledger responses", () => {
    expect(parseLoanStatusFilter(null)).toEqual({ ok: true, value: "active" });
    expect(parseLoanStatusFilter("RETURNED")).toEqual({
      ok: true,
      value: "returned",
    });
    expect(parseLoanStatusFilter("all")).toEqual({ ok: true, value: "all" });
    expect(parseLoanStatusFilter("bogus").ok).toBe(false);

    expect(parseLoanDirectionFilter("")).toEqual({ ok: true, value: null });
    expect(parseLoanDirectionFilter("Hold")).toEqual({
      ok: true,
      value: "hold",
    });
    expect(parseLoanDirectionFilter("other").ok).toBe(false);

    expect(parseOverdueOnlyQuery(undefined)).toEqual({ ok: true, value: false });
    expect(parseOverdueOnlyQuery("true")).toEqual({ ok: true, value: true });
    expect(parseOverdueOnlyQuery("0")).toEqual({ ok: true, value: false });
    expect(parseOverdueOnlyQuery("maybe").ok).toBe(false);

    const normalized = normalizeLoanLedgerResponse({
      items: [
        {
          id: 9,
          candidate_id: null,
          read_id: null,
          direction: "lent",
          counterparty: "Maya Chen",
          loaned_at: "2026-10-01",
          due_at: null,
          returned_at: "2026-10-15",
          note: "Returned intact",
          book_title: "",
          book_author: "",
          book_scope: "orphaned",
          target_view: null,
        },
      ],
      summary: {
        active_lent: 1,
        active_borrowed: 2,
        active_holds: 1,
        overdue: 1,
        due_soon: 1,
        returned: 4,
      },
      counterparties: [
        { counterparty: "Maya Chen", active_count: 1, total_count: 2 },
        { counterparty: "   ", active_count: 0, total_count: 1 },
      ],
    });
    expect(normalized.total).toBe(1);
    expect(normalized.summary.active_total).toBe(4);
    expect(normalized.counterparties).toEqual([
      { counterparty: "Maya Chen", active_count: 1, total_count: 2 },
    ]);
    expect(normalized.items[0]).toMatchObject({
      id: 9,
      book_title: "Deleted book",
      book_scope: "orphaned",
      target_view: null,
      is_active: false,
      urgency: "normal",
    });
  });

  it("identifies active overdue loans and ready holds with expired pickup dates", () => {
    const today = "2026-12-18";

    expect(isOverdueActiveLoan(null, today)).toBe(false);
    expect(isOverdueActiveLoan(undefined, today)).toBe(false);
    expect(
      isOverdueActiveLoan({ due_at: "2026-12-17", returned_at: null }, today),
    ).toBe(true);
    expect(
      isOverdueActiveLoan(
        { due_at: "2026-12-17", returned_at: "2026-12-17" },
        today,
      ),
    ).toBe(false);
    expect(
      isOverdueActiveLoan({ due_at: "2026-12-18", returned_at: null }, today),
    ).toBe(false);
    expect(
      isOverdueActiveLoan(
        {
          direction: "hold",
          hold_status: "ready",
          due_at: null,
          pickup_expires_at: "2026-12-17",
          returned_at: null,
        },
        today,
      ),
    ).toBe(true);
    expect(
      isOverdueActiveLoan(
        {
          direction: "hold",
          hold_status: "ready",
          due_at: null,
          pickup_expires_at: "2026-12-17",
          returned_at: "2026-12-18",
        },
        today,
      ),
    ).toBe(false);
    expect(
      isOverdueActiveLoan(
        {
          direction: "hold",
          hold_status: "suspended",
          due_at: null,
          pickup_expires_at: "2026-12-17",
          returned_at: null,
        },
        today,
      ),
    ).toBe(false);
  });

  it("applies overdue count deltas across loan lifecycle transitions and clamps at zero", () => {
    const today = "2026-12-18";
    const overdueLoan = {
      direction: "lent" as const,
      due_at: "2026-12-10",
      returned_at: null,
    };
    const currentLoan = {
      direction: "lent" as const,
      due_at: "2026-12-28",
      returned_at: null,
    };
    const expiredReadyHold = {
      direction: "hold" as const,
      hold_status: "ready" as const,
      due_at: null,
      pickup_expires_at: "2026-12-16",
      returned_at: null,
    };
    const checkedOutBorrowedLoan = {
      direction: "borrowed" as const,
      due_at: "2027-01-05",
      returned_at: null,
    };

    // Preserves null override when modal summary was never latched.
    expect(applyOverdueCountDelta(null, null, overdueLoan, today)).toBeNull();
    expect(applyOverdueCountDelta(null, overdueLoan, null, today)).toBeNull();

    // Creating an overdue loan increments the count.
    expect(applyOverdueCountDelta(2, null, overdueLoan, today)).toBe(3);

    // Returning an overdue loan decrements the count.
    expect(applyOverdueCountDelta(3, overdueLoan, null, today)).toBe(2);

    // Extending an overdue loan's due date into the future decrements the count.
    expect(applyOverdueCountDelta(2, overdueLoan, currentLoan, today)).toBe(1);

    // Backdating a current loan to overdue increments the count.
    expect(applyOverdueCountDelta(1, currentLoan, overdueLoan, today)).toBe(2);

    // Checking out an expired ready hold into a non-overdue borrowed loan decrements the count.
    expect(
      applyOverdueCountDelta(2, expiredReadyHold, checkedOutBorrowedLoan, today),
    ).toBe(1);

    // Updating an already-overdue loan to another overdue loan leaves the count unchanged.
    expect(
      applyOverdueCountDelta(
        2,
        expiredReadyHold,
        { direction: "borrowed", due_at: "2026-12-15", returned_at: null },
        today,
      ),
    ).toBe(2);

    // Non-overdue transitions leave the count unchanged.
    expect(applyOverdueCountDelta(2, null, currentLoan, today)).toBe(2);
    expect(applyOverdueCountDelta(2, currentLoan, null, today)).toBe(2);

    // Clamps at zero if server state drifted below local delta.
    expect(applyOverdueCountDelta(0, overdueLoan, null, today)).toBe(0);
    expect(
      applyOverdueCountDelta(0, expiredReadyHold, checkedOutBorrowedLoan, today),
    ).toBe(0);
  });
});
