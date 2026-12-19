import { describe, expect, it } from "vitest";
import {
  formatLoanBadgeText,
  formatLoanDueText,
  getLoanUrgency,
  isValidIsoDate,
  normalizeBookLoan,
  parseBookLoanPayload,
  parseOnLoanFlagQuery,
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
});
