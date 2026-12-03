import { describe, expect, it, vi } from "vitest";
import {
  FUTURE_READ_DATE_MESSAGE,
  READ_DATE_INPUT_VALIDATION_MESSAGE,
  READ_DATE_UPDATE_VALIDATION_MESSAGE,
  applyDateOverrides,
  applyReadingHistoryDatePatch,
  compareRecentReadsOrder,
  createReadingHistoryDateController,
  deriveRecentReads,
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

  it("orders recent reads identically to READS_RECENT_ORDER_SQL and merges loaded history overrides", () => {
    const serverHistory = [
      {
        id: 10,
        title: "Older Dated",
        author: "Author A",
        rating: 4,
        read_at: "2026-05-10",
        source: "manual",
        created_at: "2026-05-10 12:00:00",
      },
      {
        id: 11,
        title: "Undated Newer Created",
        author: "Author B",
        rating: 5,
        read_at: null,
        source: "manual_history",
        created_at: "2026-09-02 08:00:00",
      },
      {
        id: 12,
        title: "Undated Older Created",
        author: "Author C",
        rating: null,
        read_at: null,
        source: "goodreads_csv",
        created_at: "2026-09-01 23:00:00",
      },
    ];
    const loadedHistory = [
      ...serverHistory,
      {
        id: 25,
        title: "Promoted From Full History",
        author: "Author D",
        rating: 3,
        read_at: null,
        source: "manual_history",
        created_at: "2026-01-01 00:00:00",
      },
    ];

    const derived = deriveRecentReads(
      serverHistory,
      loadedHistory,
      {
        25: { read_at: "2026-11-20", source: "manual" },
      },
      { 10: 5 },
      12,
    );

    expect(derived.map((item) => item.id)).toEqual([25, 10, 11, 12]);
    expect(derived.find((item) => item.id === 10)?.rating).toBe(5);
    expect(derived.find((item) => item.id === 25)?.read_at).toBe("2026-11-20");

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

  it("rolls back only read_at and source on failed saves while preserving concurrent score and rating fields", async () => {
    let rejectSave!: (err: Error) => void;
    const saveDate = vi.fn(
      () =>
        new Promise<{ read_at: string | null; source?: string }>(
          (_resolve, reject) => {
            rejectSave = reject;
          },
        ),
    );

    let historyItems = [
      {
        id: 7,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 3 as number | null,
        read_at: "2026-08-01" as string | null,
        source: "manual",
        created_at: "2026-08-01 10:00:00",
        algorithm_score: 71.4 as number | null,
        algorithm_explanation: ["Initial score"],
      },
    ];

    const rollbacks: Array<{ id: number; read_at: string | null; source?: string }> = [];
    const controller = createReadingHistoryDateController({
      saveDate,
      onItemDateChange: (id, patch) => {
        historyItems = historyItems.map((entry) =>
          entry.id === id
            ? {
                ...entry,
                read_at: patch.read_at,
                ...(patch.source !== undefined ? { source: patch.source } : {}),
              }
            : entry,
        );
      },
      onRollbackError: ({ id, revertedPatch }) => {
        rollbacks.push({ id, ...revertedPatch });
      },
    });

    const pendingPromise = controller.update(historyItems[0], null);
    expect(historyItems[0].read_at).toBeNull();
    expect(historyItems[0].source).toBe("manual_history");

    historyItems = historyItems.map((entry) =>
      entry.id === 7
        ? {
            ...entry,
            rating: 5,
            algorithm_score: 94.8,
            algorithm_explanation: ["Updated background score"],
          }
        : entry,
    );

    rejectSave(new Error("Upstream 500"));
    await pendingPromise;

    expect(rollbacks).toEqual([
      { id: 7, read_at: "2026-08-01", source: "manual" },
    ]);
    const synced = applyDateOverrides(
      historyItems,
      controller.getState().overrides,
    );
    expect(synced[0]).toEqual({
      id: 7,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 5,
      read_at: "2026-08-01",
      source: "manual",
      created_at: "2026-08-01 10:00:00",
      algorithm_score: 94.8,
      algorithm_explanation: ["Updated background score"],
    });
  });
});
