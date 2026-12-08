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
  formatDateRollbackError,
  formatHistoryDate,
  formatLocalIsoDate,
  isReadDateSaveDisabled,
  parseCalendarDateParts,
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
    expect(parseOptionalReadAtInput("null", "UTC", fixedNow)).toEqual({
      ok: false,
      message: READ_DATE_INPUT_VALIDATION_MESSAGE,
    });
    expect(parseOptionalReadAtInput("10/2024", "UTC", fixedNow)).toEqual({
      ok: false,
      message: READ_DATE_INPUT_VALIDATION_MESSAGE,
    });
    expect(READ_DATE_INPUT_VALIDATION_MESSAGE.toLowerCase()).not.toContain("null");
    expect(parseOptionalReadAtInput("2024", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024",
    });
    expect(parseOptionalReadAtInput("2024-06", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024-06",
    });
    expect(parseOptionalReadAtInput("2024/06", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024-06",
    });
    expect(parseOptionalReadAtInput("2024/06/15", "UTC", fixedNow)).toEqual({
      ok: true,
      value: "2024-06-15",
    });
    expect(parseOptionalReadAtInput("202406", "UTC", fixedNow)).toEqual({
      ok: false,
      message: READ_DATE_INPUT_VALIDATION_MESSAGE,
    });
    expect(parseOptionalReadAtInput("20240615", "UTC", fixedNow)).toEqual({
      ok: false,
      message: READ_DATE_INPUT_VALIDATION_MESSAGE,
    });
    expect(parseOptionalReadAtInput("2024-13", "UTC", fixedNow)).toEqual({
      ok: false,
      message: READ_DATE_INPUT_VALIDATION_MESSAGE,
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

  it("updates Recent Reads from full loaded history across optimistic edits, server reconciliation, and rollbacks without resetting concurrent rating or score updates", async () => {
    let resolveCommit!: (saved: { read_at: string | null; source?: string }) => void;
    let rejectFail!: (err: Error) => void;
    let mode: "commit" | "fail" = "commit";

    const saveDate = vi.fn(
      () =>
        new Promise<{ read_at: string | null; source?: string }>(
          (resolve, reject) => {
            if (mode === "commit") {
              resolveCommit = resolve;
            } else {
              rejectFail = reject;
            }
          },
        ),
    );

    let serverHistory = [
      {
        id: 10,
        title: "Older Dated",
        author: "Author A",
        rating: 4 as number | null,
        read_at: "2026-05-10" as string | null,
      },
      {
        id: 11,
        title: "Undated Newer Created",
        author: "Author B",
        rating: 5 as number | null,
        read_at: null as string | null,
      },
      {
        id: 12,
        title: "Undated Older Created",
        author: "Author C",
        rating: null as number | null,
        read_at: null as string | null,
      },
    ];
    let loadedHistory = [
      {
        id: 10,
        title: "Older Dated",
        author: "Author A",
        rating: 4 as number | null,
        read_at: "2026-05-10" as string | null,
        source: "manual",
        created_at: "2026-10-01 12:00:00",
        algorithm_score: 78.2 as number | null,
        algorithm_explanation: ["Initial A"],
      },
      {
        id: 11,
        title: "Undated Newer Created",
        author: "Author B",
        rating: 5 as number | null,
        read_at: null as string | null,
        source: "manual_history",
        created_at: "2026-09-02 08:00:00",
        algorithm_score: 81.0 as number | null,
        algorithm_explanation: ["Initial B"],
      },
      {
        id: 12,
        title: "Undated Older Created",
        author: "Author C",
        rating: null as number | null,
        read_at: null as string | null,
        source: "goodreads_csv",
        created_at: "2026-09-01 23:00:00",
        algorithm_score: 74.5 as number | null,
        algorithm_explanation: ["Initial C"],
      },
      {
        id: 25,
        title: "Promoted From Full History",
        author: "Author D",
        rating: 3 as number | null,
        read_at: null as string | null,
        source: "manual_history",
        created_at: "2026-01-01 00:00:00",
        algorithm_score: 71.4 as number | null,
        algorithm_explanation: ["Initial D"],
      },
    ];

    const controller = createReadingHistoryDateController({
      saveDate,
      onItemDateChange: (id, patch) => {
        loadedHistory = applyReadingHistoryDatePatch(loadedHistory, id, patch);
        serverHistory = serverHistory.map((entry) =>
          entry.id === id ? { ...entry, read_at: patch.read_at } : entry,
        );
      },
    });

    // 1. Start date edit on item 25 (outside serverHistory) and concurrently update its rating & score.
    const commitPromise = controller.update(loadedHistory[3], "2026-11-20");
    loadedHistory = loadedHistory.map((entry) =>
      entry.id === 25
        ? {
            ...entry,
            rating: 4.75,
            algorithm_score: 94.8,
            algorithm_explanation: ["Refreshed score"],
          }
        : entry,
    );

    const optimisticRecent = deriveRecentReads(
      serverHistory,
      loadedHistory,
      controller.getState().overrides,
      { 25: 4.75 },
      3,
    );
    expect(optimisticRecent.map((item) => item.id)).toEqual([25, 10, 11]);
    expect(optimisticRecent[0]).toMatchObject({
      id: 25,
      read_at: "2026-11-20",
      rating: 4.75,
    });

    resolveCommit({ read_at: "2026-11-20", source: "manual" });
    await commitPromise;

    // Even after serverHistory reconciliation clears dateOverrides/ratingOverrides,
    // item 25 stays promoted in Recent Reads and keeps concurrent rating & score updates.
    controller.reconcileServerHistory();
    expect(controller.getState().overrides).toEqual({});

    const reconciledRecent = deriveRecentReads(
      serverHistory,
      loadedHistory,
      controller.getState().overrides,
      {},
      3,
    );
    expect(reconciledRecent.map((item) => item.id)).toEqual([25, 10, 11]);
    expect(reconciledRecent[0]).toMatchObject({
      id: 25,
      read_at: "2026-11-20",
      rating: 4.75,
    });
    expect(loadedHistory.find((entry) => entry.id === 25)).toMatchObject({
      id: 25,
      rating: 4.75,
      read_at: "2026-11-20",
      source: "manual",
      algorithm_score: 94.8,
      algorithm_explanation: ["Refreshed score"],
    });

    // 2. Failed date clear on item 10 rolls back Recent Reads order while preserving concurrent rating & score updates.
    mode = "fail";
    const failPromise = controller.update(loadedHistory[0], null);
    loadedHistory = loadedHistory.map((entry) =>
      entry.id === 10
        ? {
            ...entry,
            rating: 4.25,
            algorithm_score: 91.3,
            algorithm_explanation: ["Concurrent score A"],
          }
        : entry,
    );
    serverHistory = serverHistory.map((entry) =>
      entry.id === 10 ? { ...entry, rating: 4.25 } : entry,
    );

    // While pending clear, undated item 10 (created_at 2026-10-01) orders after dated 25 and ahead of undated 11 (2026-09-02).
    const pendingClearRecent = deriveRecentReads(
      serverHistory,
      loadedHistory,
      controller.getState().overrides,
      {},
      3,
    );
    expect(pendingClearRecent.map((item) => item.id)).toEqual([25, 10, 11]);
    expect(pendingClearRecent[1]?.read_at).toBeNull();

    rejectFail(new Error("Upstream 500"));
    await failPromise;

    const syncedAfterRollback = applyDateOverrides(
      loadedHistory,
      controller.getState().overrides,
    );
    expect(syncedAfterRollback.find((entry) => entry.id === 10)).toMatchObject({
      id: 10,
      rating: 4.25,
      read_at: "2026-05-10",
      source: "manual",
      algorithm_score: 91.3,
      algorithm_explanation: ["Concurrent score A"],
    });
  });

  it("includes the book title in date rollback error messages", () => {
    expect(
      formatDateRollbackError(
        "Station Eleven",
        new Error("Completion date could not be saved."),
      ),
    ).toBe(
      'Completion date for "Station Eleven" could not be saved. Your change was reverted.',
    );
    expect(
      formatDateRollbackError(
        "Station Eleven",
        new Error("Database busy, try again."),
      ),
    ).toBe(
      'Completion date for "Station Eleven" could not be saved: Database busy, try again.',
    );
    expect(formatDateRollbackError("Station Eleven", "unknown")).toBe(
      'Completion date for "Station Eleven" could not be saved. Your change was reverted.',
    );
  });

  it("preserves additional_authors and isbn in deriveRecentReads across serverHistory merges and loadedHistory promotions", () => {
    const serverHistory = [
      {
        id: 1,
        title: "Good Omens",
        author: "Terry Pratchett",
        additional_authors: "Neil Gaiman",
        isbn: "9780060853983" as string | null,
        rating: 4 as number | null,
        read_at: "2026-08-01" as string | null,
      },
    ];
    const loadedHistory = [
      {
        id: 1,
        title: "Good Omens",
        author: "Terry Pratchett",
        additional_authors: "Neil Gaiman",
        isbn: "9780060853983",
        rating: 4.5 as number | null,
        read_at: "2026-08-01" as string | null,
        source: "goodreads_csv",
        created_at: "2026-08-01 12:00:00",
      },
      {
        id: 2,
        title: "This Is How You Lose the Time War",
        author: "Amal El-Mohtar",
        additional_authors: "Max Gladstone",
        isbn: "9781534431003",
        rating: 5 as number | null,
        read_at: "2026-09-15" as string | null,
        source: "manual",
        created_at: "2026-09-15 12:00:00",
      },
    ];

    const merged = deriveRecentReads(
      serverHistory,
      loadedHistory,
      { 1: { read_at: "2026-10-02", source: "goodreads_csv" } },
      { 2: 4.75 },
      5,
    );
    expect(merged).toEqual([
      expect.objectContaining({
        id: 1,
        author: "Terry Pratchett",
        additional_authors: "Neil Gaiman",
        isbn: "9780060853983",
        rating: 4.5,
        read_at: "2026-10-02",
      }),
      expect.objectContaining({
        id: 2,
        author: "Amal El-Mohtar",
        additional_authors: "Max Gladstone",
        isbn: "9781534431003",
        rating: 4.75,
        read_at: "2026-09-15",
      }),
    ]);
  });

  it("validates calendar date bounds, leap years, and sub-100 years in parseCalendarDateParts", () => {
    expect(parseCalendarDateParts("2024-02-29")).toEqual({
      year: 2024,
      month: 2,
      day: 29,
      iso: "2024-02-29",
    });
    expect(parseCalendarDateParts("2000-02-29")).toEqual({
      year: 2000,
      month: 2,
      day: 29,
      iso: "2000-02-29",
    });
    expect(parseCalendarDateParts("0100-01-01")).toEqual({
      year: 100,
      month: 1,
      day: 1,
      iso: "0100-01-01",
    });
    for (const invalid of [
      "0099-12-31",
      "0000-01-01",
      "1900-02-29",
      "2025-02-29",
      "2024-04-31",
      "2024-00-10",
      "2024-13-01",
      "2024-05-00",
      "2024/05/01",
      "2024-5-01",
      "abcd-01-01",
      "2024-01-01T00:00:00Z",
    ]) {
      expect(parseCalendarDateParts(invalid)).toBeNull();
    }
  });

  it("matches compareRecentReadsOrder in deriveRecentReads across partial dates, timestamps, undated rows, overrides, and limit bounds", () => {
    type ServerItem = {
      id: number;
      title: string;
      author: string;
      rating: number | null;
      read_at: string | null;
      source?: string;
      created_at?: string;
      extra_tag?: string;
    };
    const serverHistory: ServerItem[] = [
      {
        id: 101,
        title: "Server Only Dated",
        author: "A",
        rating: 4,
        read_at: "2025-06-01",
        source: "manual",
        created_at: "2025-06-01 00:00:00",
        extra_tag: "keep-server-only",
      },
      {
        id: 102,
        title: "Merged With Loaded",
        author: "B",
        rating: 3,
        read_at: "2024-01-01",
        source: "goodreads_csv",
        created_at: "2024-01-01 00:00:00",
        extra_tag: "keep-merged",
      },
    ];
    const loadedHistory = [
      {
        id: 102,
        title: "Merged With Loaded",
        author: "B",
        rating: 4.5 as number | null,
        read_at: "2025/06/01" as string | null,
        source: "manual",
        created_at: "2025-06-02 00:00:00",
      },
      {
        id: 103,
        title: "Partial Month Slash",
        author: "C",
        rating: null as number | null,
        read_at: "2025/06" as string | null,
        source: "manual",
        created_at: "2025-05-01 00:00:00",
      },
      {
        id: 104,
        title: "Partial Year",
        author: "D",
        rating: 5 as number | null,
        read_at: "2025" as string | null,
        source: "manual",
        created_at: "2025-01-01 00:00:00",
      },
      {
        id: 105,
        title: "Exact Timestamp Tie",
        author: "E",
        rating: 2 as number | null,
        read_at: "2025-06-01T00:00:00Z" as string | null,
        source: "manual",
        created_at: "2025-06-01 00:00:00",
      },
      {
        id: 106,
        title: "Naive Timestamp",
        author: "F",
        rating: 4 as number | null,
        read_at: "2025-06-01 00:00:00" as string | null,
        source: "manual",
        created_at: "2025-06-01 00:00:00",
      },
      {
        id: 107,
        title: "Undated Newer",
        author: "G",
        rating: 3 as number | null,
        read_at: null as string | null,
        source: "manual_history",
        created_at: "2026-02-01 10:00:00",
      },
      {
        id: 108,
        title: "Undated Same Created Higher Id",
        author: "H",
        rating: 3 as number | null,
        read_at: "   " as string | null,
        source: "manual_history",
        created_at: "2026-02-01 10:00:00",
      },
      {
        id: 109,
        title: "Promoted By Override",
        author: "I",
        rating: 1 as number | null,
        read_at: "2020-01-01" as string | null,
        source: "goodreads_csv",
        created_at: "2020-01-01 00:00:00",
      },
      {
        id: 110,
        title: "Cleared By Override",
        author: "J",
        rating: 5 as number | null,
        read_at: "2026-10-01" as string | null,
        source: "manual",
        created_at: "2026-01-01 00:00:00",
      },
    ];

    const dateOverrides = {
      109: { read_at: "2026-09-15", source: "manual" },
      110: { read_at: null, source: "manual_history" },
    };
    const ratingOverrides = {
      102: 5,
      109: 4.25,
    };

    // Build expected full reference order using compareRecentReadsOrder.
    const expectedAll = deriveRecentReads(
      serverHistory,
      loadedHistory,
      dateOverrides,
      ratingOverrides,
      100,
    );
    const sortedExpected = [...expectedAll].sort(compareRecentReadsOrder);
    expect(expectedAll.map((item) => item.id)).toEqual(
      sortedExpected.map((item) => item.id),
    );
    expect(expectedAll.find((item) => item.id === 101)?.extra_tag).toBe(
      "keep-server-only",
    );
    expect(expectedAll.find((item) => item.id === 102)).toMatchObject({
      extra_tag: "keep-merged",
      rating: 5,
      read_at: "2025/06/01",
    });
    expect(expectedAll[0]).toMatchObject({
      id: 109,
      read_at: "2026-09-15",
      rating: 4.25,
      source: "manual",
    });

    for (const limit of [1, 3, 5, 8, 12]) {
      const top = deriveRecentReads(
        serverHistory,
        loadedHistory,
        dateOverrides,
        ratingOverrides,
        limit,
      );
      expect(top).toEqual(sortedExpected.slice(0, limit));
    }

    expect(
      deriveRecentReads(serverHistory, loadedHistory, dateOverrides, ratingOverrides, 0),
    ).toEqual([]);
    expect(
      deriveRecentReads(serverHistory, loadedHistory, dateOverrides, ratingOverrides, -4),
    ).toEqual([]);
    expect(
      deriveRecentReads(serverHistory, loadedHistory, dateOverrides, ratingOverrides, Number.NaN),
    ).toEqual([]);
    expect(
      deriveRecentReads(serverHistory, [], {}, {}, 0),
    ).toEqual([]);
    expect(
      deriveRecentReads(serverHistory, [], {}, {}, -1),
    ).toEqual([]);
    expect(
      deriveRecentReads(serverHistory, loadedHistory, dateOverrides, ratingOverrides, Number.POSITIVE_INFINITY),
    ).toEqual(sortedExpected);
  });

  it("skips state emissions in date controller reconcileServerHistory when no entries are removed", async () => {
    let resolveFirst!: (saved: { read_at: string | null; source?: string }) => void;
    let resolveSecond!: (saved: { read_at: string | null; source?: string }) => void;
    let call = 0;
    const onStateChange = vi.fn();

    const controller = createReadingHistoryDateController({
      saveDate: vi.fn(
        () =>
          new Promise<{ read_at: string | null; source?: string }>((resolve) => {
            call += 1;
            if (call === 1) resolveFirst = resolve;
            else resolveSecond = resolve;
          }),
      ),
      onStateChange,
      doc: null,
    });

    // Empty reconcile is a no-op and preserves state object identity.
    const initialState = controller.getState();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();
    expect(controller.getState().overrides).toBe(initialState.overrides);
    expect(controller.getState().committed).toBe(initialState.committed);

    const p1 = controller.update(
      { id: 10, title: "Book 10", read_at: "2026-01-01", source: "manual" },
      "2026-02-01",
    );
    const p2 = controller.update(
      { id: 20, title: "Book 20", read_at: "2026-01-02", source: "manual" },
      "2026-02-02",
    );

    // Both entries are pending, so reconcileServerHistory removes nothing and does not emit.
    onStateChange.mockClear();
    const pendingState = controller.getState();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();
    expect(controller.getState().overrides).toBe(pendingState.overrides);

    // Settle item 10 while item 20 remains pending -> reconcile prunes only item 10 and emits once.
    resolveFirst({ read_at: "2026-02-01", source: "manual" });
    await p1;
    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).toHaveBeenCalledTimes(1);
    expect(controller.getState().overrides).toEqual({
      20: { read_at: "2026-02-02", source: "manual" },
    });

    // Reconciling again while only item 20 is pending emits nothing.
    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();

    // Settle item 20 -> reconcile clears remaining entries and emits once, then stays silent.
    resolveSecond({ read_at: "2026-02-02", source: "manual" });
    await p2;
    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).toHaveBeenCalledTimes(1);
    expect(controller.getState().overrides).toEqual({});
    expect(controller.getState().committed).toEqual({});

    onStateChange.mockClear();
    controller.reconcileServerHistory();
    expect(onStateChange).not.toHaveBeenCalled();
  });
});
