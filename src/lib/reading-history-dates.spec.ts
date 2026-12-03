import { describe, expect, it } from "vitest";
import {
  COMPLETION_DATE_FUTURE_MESSAGE,
  COMPLETION_DATE_OR_NULL_VALIDATION_MESSAGE,
  COMPLETION_DATE_VALIDATION_MESSAGE,
  formatHistoryDate,
  parseCompletionDateInput,
  parseHistoryTimestamp,
  toDateInputValue,
} from "./reading-history-dates";

describe("reading-history-dates", () => {
  it("parses year-only, month-only, and full completion dates while rejecting future and malformed values", () => {
    const opts = { allowNull: true, nowUtcIsoDate: "2026-10-15" };
    expect(parseCompletionDateInput(null, opts)).toEqual({ ok: true, value: null });
    expect(parseCompletionDateInput("2024", opts)).toEqual({ ok: true, value: "2024" });
    expect(parseCompletionDateInput("2026", opts)).toEqual({ ok: true, value: "2026" });
    expect(parseCompletionDateInput("2026-10", opts)).toEqual({ ok: true, value: "2026-10" });
    expect(parseCompletionDateInput("2025/04", opts)).toEqual({ ok: true, value: "2025-04" });
    expect(parseCompletionDateInput("2026/10/15", opts)).toEqual({
      ok: true,
      value: "2026-10-15",
    });

    expect(parseCompletionDateInput("2027", opts)).toEqual({
      ok: false,
      message: COMPLETION_DATE_FUTURE_MESSAGE,
    });
    expect(parseCompletionDateInput("2026-11", opts)).toEqual({
      ok: false,
      message: COMPLETION_DATE_FUTURE_MESSAGE,
    });
    expect(parseCompletionDateInput("2026-10-16", opts)).toEqual({
      ok: false,
      message: COMPLETION_DATE_FUTURE_MESSAGE,
    });
    expect(parseCompletionDateInput("2025-13", opts)).toEqual({
      ok: false,
      message: COMPLETION_DATE_OR_NULL_VALIDATION_MESSAGE,
    });
    expect(parseCompletionDateInput("2025-02-30", opts)).toEqual({
      ok: false,
      message: COMPLETION_DATE_OR_NULL_VALIDATION_MESSAGE,
    });
    expect(parseCompletionDateInput("0999", opts)).toEqual({
      ok: false,
      message: COMPLETION_DATE_OR_NULL_VALIDATION_MESSAGE,
    });
    expect(parseCompletionDateInput("", { allowEmpty: false, nowUtcIsoDate: "2026-10-15" })).toEqual({
      ok: false,
      message: COMPLETION_DATE_VALIDATION_MESSAGE,
    });
    expect(parseCompletionDateInput("   ", { allowEmpty: true, nowUtcIsoDate: "2026-10-15" })).toEqual({
      ok: true,
      value: null,
    });
  });

  it("supports caller timezone date boundaries and renders partial/full dates without UTC day shifts", () => {
    const fixedNow = new Date("2026-11-26T20:30:00Z");
    expect(
      parseCompletionDateInput("2026-11-27", {
        timeZone: "Pacific/Auckland",
        now: fixedNow,
      }),
    ).toEqual({ ok: true, value: "2026-11-27" });
    expect(
      parseCompletionDateInput("2026-11-27", {
        timeZone: "America/Los_Angeles",
        now: fixedNow,
      }),
    ).toEqual({ ok: false, message: COMPLETION_DATE_FUTURE_MESSAGE });

    for (const timeZone of ["America/Los_Angeles", "UTC", "Asia/Tokyo", "Pacific/Auckland"]) {
      expect(formatHistoryDate("2024", { locale: "en-US", timeZone })).toBe("2024");
      expect(formatHistoryDate("2024-05", { locale: "en-US", timeZone })).toBe("May 2024");
      expect(formatHistoryDate("2024/05", { locale: "en-US", timeZone })).toBe("May 2024");
      expect(formatHistoryDate("2024-05-15", { locale: "en-US", timeZone })).toBe("May 15, 2024");
      expect(formatHistoryDate("2024/05/15", { locale: "en-US", timeZone })).toBe("May 15, 2024");
    }

    expect(toDateInputValue("2024")).toBe("2024");
    expect(toDateInputValue("2024/05")).toBe("2024-05");
    expect(toDateInputValue("2024/05/15")).toBe("2024-05-15");
    expect(toDateInputValue(null)).toBe("");

    expect(parseHistoryTimestamp("2024-05-15")).toBeGreaterThan(
      parseHistoryTimestamp("2024/05"),
    );
    expect(parseHistoryTimestamp("2024/05")).toBeGreaterThan(
      parseHistoryTimestamp("2024"),
    );
  });
});
