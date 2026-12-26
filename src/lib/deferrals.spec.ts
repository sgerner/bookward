import { describe, expect, it } from "vitest";
import {
  addMonthsIso,
  deferReasonSummary,
  deferralPresets,
  formatDeferUntilLabel,
  isBookDeferred,
  isOnActiveShortlist,
  localDayIso,
  normalizeDeferReason,
  normalizeDeferReturnStatus,
  normalizeDeferUntil,
} from "./deferrals.js";

describe("deferrals helpers", () => {
  it("validates ISO calendar dates strictly", () => {
    expect(normalizeDeferUntil("2026-10-15")).toBe("2026-10-15");
    expect(normalizeDeferUntil(" 2026-02-28 ")).toBe("2026-02-28");
    expect(normalizeDeferUntil("2026-02-30")).toBeNull();
    expect(normalizeDeferUntil("2026/10/15")).toBeNull();
    expect(normalizeDeferUntil("")).toBeNull();
    expect(normalizeDeferUntil(null)).toBeNull();
  });

  it("normalizes defer reasons and return statuses", () => {
    expect(normalizeDeferReason("date")).toBe("date");
    expect(normalizeDeferReason("RELEASE_DATE")).toBe("release_date");
    expect(normalizeDeferReason("series_complete")).toBe("series_complete");
    expect(normalizeDeferReason("invalid")).toBeNull();

    expect(normalizeDeferReturnStatus("recommended")).toBe("recommended");
    expect(normalizeDeferReturnStatus("saved")).toBe("saved");
    expect(normalizeDeferReturnStatus("imported")).toBe("imported");
    expect(normalizeDeferReturnStatus("rejected")).toBeNull();
  });

  it("computes month presets and includes upcoming release dates", () => {
    const base = new Date(2026, 0, 31, 23, 30); // late evening, local time
    expect(addMonthsIso(1, base)).toBe("2026-02-28");
    expect(addMonthsIso(3, base)).toBe("2026-04-30");

    const withFutureRelease = deferralPresets("2026-08-15", base);
    expect(withFutureRelease[0]).toEqual({
      key: "release",
      label: "Release date",
      deferUntil: "2026-08-15",
      deferReason: "release_date",
    });

    const withPastRelease = deferralPresets("2025-12-01", base);
    expect(withPastRelease.some((p) => p.key === "release")).toBe(false);
  });

  it("counts days on the reader's calendar, not in UTC", () => {
    const evening = new Date(2026, 11, 31, 23, 30);
    expect(localDayIso(0, evening)).toBe("2026-12-31");
    expect(localDayIso(1, evening)).toBe("2027-01-01");
  });

  it("keeps series-held books off the shortlist", () => {
    expect(isOnActiveShortlist({ status: "saved" })).toBe(true);
    expect(isOnActiveShortlist({ status: "saved", series_held: true })).toBe(false);
    expect(isOnActiveShortlist({ status: "maybe_later" })).toBe(false);
  });

  it("identifies active deferrals and formats summaries", () => {
    expect(isBookDeferred({ status: "maybe_later" })).toBe(true);
    expect(isBookDeferred({ status: "recommended" })).toBe(false);
    expect(isBookDeferred({ status: "saved", series_held: true })).toBe(true);
    expect(formatDeferUntilLabel("2026-10-15")).toBe("Oct 15, 2026");
    expect(deferReasonSummary("2026-10-15", "release_date")).toBe(
      "Waiting for release (Oct 15, 2026)",
    );
    expect(deferReasonSummary(null, "series_complete", true)).toBe(
      "Waiting for series to complete",
    );
  });
});
