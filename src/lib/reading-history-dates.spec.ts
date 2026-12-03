import { describe, expect, it } from "vitest";
import {
  applyReadingHistoryDatePatch,
  FUTURE_READ_DATE_MESSAGE,
  READ_DATE_INPUT_VALIDATION_MESSAGE,
  READ_DATE_UPDATE_VALIDATION_MESSAGE,
  compareRecentReadsOrder,
  formatHistoryDate,
  formatLocalIsoDate,
  isReadDateSaveDisabled,
  parseOptionalReadAtInput,
  parsePartialCalendarDate,
  parseReadAtUpdatePayload,
  resolveMaxIsoDate,
  toDateInputValue,
  toReadAtInputValue,
} from "./reading-history-dates";

describe("reading-history-dates", () => {
  it("rolls back date fields while preserving concurrent rating and score fields", () => {
    const item = {
      id: 7,
      read_at: "2026-08-01",
      source: "manual",
      rating: 3,
      algorithm_score: 71.4,
    };
    const optimistic = applyReadingHistoryDatePatch([item], 7, {
      read_at: null,
      source: "manual_history",
    });
    const concurrentlyUpdated = optimistic.map((entry) => ({
      ...entry,
      rating: 5,
      algorithm_score: 94.8,
    }));
    const rolledBack = applyReadingHistoryDatePatch(concurrentlyUpdated, 7, {
      read_at: item.read_at,
      source: item.source,
    });

    expect(rolledBack[0]).toEqual({
      ...item,
      rating: 5,
      algorithm_score: 94.8,
    });
  });

  it("formats bare calendar dates and partial YYYY / YYYY-MM dates identically across UTC-12 through UTC+14 while keeping timestamps local", () => {
    const timeZones = [
      "Etc/GMT+12",
      "Pacific/Honolulu",
      "America/Los_Angeles",
      "America/New_York",
      "UTC",
      "Europe/Berlin",
      "Asia/Tokyo",
      "Pacific/Auckland",
      "Pacific/Kiritimati",
    ];

    for (const timeZone of timeZones) {
      expect(
        formatHistoryDate("2026-11-26", { locale: "en-US", timeZone }),
      ).toBe("Nov 26, 2026");
      expect(
        formatHistoryDate("2026/11/26", { locale: "en-US", timeZone }),
      ).toBe("Nov 26, 2026");
      expect(toDateInputValue("2026-11-26", { timeZone })).toBe("2026-11-26");
      expect(toDateInputValue("2026/11/26", { timeZone })).toBe("2026-11-26");
      // Partial dates coordinated with #411 never shift backward west of UTC or pre-populate a fake day in <input type="date">.
      expect(formatHistoryDate("2024", { locale: "en-US", timeZone })).toBe(
        "2024",
      );
      expect(formatHistoryDate("2024-06", { locale: "en-US", timeZone })).toBe(
        "Jun 2024",
      );
      expect(formatHistoryDate("2024/06", { locale: "en-US", timeZone })).toBe(
        "Jun 2024",
      );
      expect(toDateInputValue("2024", { timeZone })).toBe("");
      expect(toDateInputValue("2024-06", { timeZone })).toBe("");
      expect(toDateInputValue("2024/06", { timeZone })).toBe("");
      expect(toReadAtInputValue("2024", { timeZone })).toBe("2024");
      expect(toReadAtInputValue("2024/06", { timeZone })).toBe("2024-06");
    }

    expect(parsePartialCalendarDate("2024")).toEqual({
      kind: "year",
      year: 2024,
      normalized: "2024",
      sortIso: "2024-01-01",
    });
    expect(parsePartialCalendarDate("2024/06")).toEqual({
      kind: "month",
      year: 2024,
      month: 6,
      normalized: "2024-06",
      sortIso: "2024-06-01",
    });
    expect(parsePartialCalendarDate("2024-13")).toBeNull();
    expect(formatHistoryDate("2024-13", { locale: "en-US" })).toBe("2024-13");

    // Full ISO timestamps continue to render in the viewer's local timezone.
    expect(
      formatHistoryDate("2026-11-27T02:30:00Z", {
        locale: "en-US",
        timeZone: "America/Los_Angeles",
      }),
    ).toBe("Nov 26, 2026");
    expect(
      formatHistoryDate("2026-11-27T02:30:00Z", {
        locale: "en-US",
        timeZone: "UTC",
      }),
    ).toBe("Nov 27, 2026");
    expect(
      toDateInputValue("2026-11-27T02:30:00Z", {
        timeZone: "America/Los_Angeles",
      }),
    ).toBe("2026-11-26");
    expect(
      toDateInputValue("2026-11-27T02:30:00Z", {
        timeZone: "UTC",
      }),
    ).toBe("2026-11-27");
    expect(formatHistoryDate(null)).toBe("Not provided");
    expect(formatHistoryDate("   ")).toBe("Not provided");
  });

  it("formats local ISO dates using local calendar fields instead of UTC", () => {
    const fakeLocalDate = {
      getFullYear: () => 2026,
      getMonth: () => 10, // November (0-indexed)
      getDate: () => 27,
    } as unknown as Date;
    expect(formatLocalIsoDate(fakeLocalDate)).toBe("2026-11-27");
  });

  it("validates optional and PUT read_at inputs against caller IANA timezone or UTC+14 fallback", () => {
    const fixedNow = new Date("2026-11-26T20:30:00Z");

    expect(resolveMaxIsoDate("Asia/Tokyo", fixedNow)).toBe("2026-11-27");
    expect(resolveMaxIsoDate("Pacific/Auckland", fixedNow)).toBe("2026-11-27");
    expect(resolveMaxIsoDate("America/Los_Angeles", fixedNow)).toBe(
      "2026-11-26",
    );
    expect(resolveMaxIsoDate(undefined, fixedNow)).toBe("2026-11-27");
    expect(resolveMaxIsoDate("Invalid/Zone", fixedNow)).toBe("2026-11-27");

    expect(
      parseOptionalReadAtInput("2026-11-27", "Asia/Tokyo", fixedNow),
    ).toEqual({ ok: true, value: "2026-11-27" });
    expect(
      parseOptionalReadAtInput("2026-11-27", "Pacific/Auckland", fixedNow),
    ).toEqual({ ok: true, value: "2026-11-27" });
    expect(
      parseOptionalReadAtInput("2026-11-27", "America/Los_Angeles", fixedNow),
    ).toEqual({ ok: false, message: FUTURE_READ_DATE_MESSAGE });
    expect(
      parseOptionalReadAtInput("2026-11-28", "Pacific/Auckland", fixedNow),
    ).toEqual({ ok: false, message: FUTURE_READ_DATE_MESSAGE });
    expect(parseOptionalReadAtInput("   ", "UTC", fixedNow)).toEqual({
      ok: true,
      value: undefined,
    });
    expect(parseOptionalReadAtInput("2026-02-30", "UTC", fixedNow)).toEqual({
      ok: false,
      message: READ_DATE_INPUT_VALIDATION_MESSAGE,
    });
    expect(parseOptionalReadAtInput("2024", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024",
    });
    expect(parseOptionalReadAtInput("2024/06", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024-06",
    });
    expect(parseOptionalReadAtInput("2026-12", "Asia/Tokyo", fixedNow)).toEqual({
      ok: false,
      message: FUTURE_READ_DATE_MESSAGE,
    });
    expect(parseOptionalReadAtInput("2027", "Asia/Tokyo", fixedNow)).toEqual({
      ok: false,
      message: FUTURE_READ_DATE_MESSAGE,
    });

    expect(
      parseReadAtUpdatePayload("2026-11-27", "Asia/Tokyo", fixedNow),
    ).toEqual({ ok: true, value: "2026-11-27" });
    expect(parseReadAtUpdatePayload(null, "Asia/Tokyo", fixedNow)).toEqual({
      ok: true,
      value: null,
    });
    expect(
      parseReadAtUpdatePayload("2026-11-27", "America/Los_Angeles", fixedNow),
    ).toEqual({ ok: false, message: FUTURE_READ_DATE_MESSAGE });
    expect(parseReadAtUpdatePayload("", "Asia/Tokyo", fixedNow)).toEqual({
      ok: false,
      message: READ_DATE_UPDATE_VALIDATION_MESSAGE,
    });
    expect(parseReadAtUpdatePayload("2024", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024",
    });
    expect(parseReadAtUpdatePayload("2024/06", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024-06",
    });
    expect(parseReadAtUpdatePayload("2026-12", "Asia/Tokyo", fixedNow)).toEqual({
      ok: false,
      message: FUTURE_READ_DATE_MESSAGE,
    });
  });

  it("disables Save date when unchanged and valid, and enables it on edits or badInput", () => {
    expect(
      isReadDateSaveDisabled({
        savedReadAt: "2026-10-01",
        draftValue: undefined,
        badInput: false,
        pending: false,
      }),
    ).toBe(true);
    expect(
      isReadDateSaveDisabled({
        savedReadAt: "2026-10-01",
        draftValue: "2026-10-01",
        badInput: false,
        pending: false,
      }),
    ).toBe(true);
    expect(
      isReadDateSaveDisabled({
        savedReadAt: null,
        draftValue: "",
        badInput: false,
        pending: false,
      }),
    ).toBe(true);
    expect(
      isReadDateSaveDisabled({
        savedReadAt: "2026-10-01",
        draftValue: "2026-10-02",
        badInput: false,
        pending: false,
      }),
    ).toBe(false);
    expect(
      isReadDateSaveDisabled({
        savedReadAt: "2026-10-01",
        draftValue: "2026-10-01",
        badInput: true,
        pending: false,
      }),
    ).toBe(false);
    expect(
      isReadDateSaveDisabled({
        savedReadAt: "2026-10-01",
        draftValue: "2026-10-02",
        badInput: true,
        pending: true,
      }),
    ).toBe(true);
    // Partial dates keep Save date disabled while <input type="date"> is untouched/empty,
    // and enable Save date once a full YYYY-MM-DD replacement is entered.
    expect(
      isReadDateSaveDisabled({
        savedReadAt: "2024-06",
        draftValue: undefined,
        badInput: false,
        pending: false,
      }),
    ).toBe(true);
    expect(
      isReadDateSaveDisabled({
        savedReadAt: "2024",
        draftValue: "2024-06-15",
        badInput: false,
        pending: false,
      }),
    ).toBe(false);
  });

  it("orders partial recent reads by period start and breaks ties by id", () => {
    expect(
      compareRecentReadsOrder(
        { id: 4, read_at: "2026-10-01", created_at: "2026-10-01 00:00:00" },
        { id: 9, read_at: "2026-10-01", created_at: "2026-10-01 00:00:00" },
      ),
    ).toBeGreaterThan(0);

    const partialOrdered = [
      { id: 1, read_at: "2024", created_at: "2026-01-01 00:00:00" },
      { id: 2, read_at: "2024/05", created_at: "2026-01-01 00:00:00" },
      { id: 3, read_at: "2024-05-15", created_at: "2026-01-01 00:00:00" },
    ].sort(compareRecentReadsOrder);
    expect(partialOrdered.map((item) => item.id)).toEqual([3, 2, 1]);
  });
});
