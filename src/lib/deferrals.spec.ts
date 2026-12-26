import { describe, expect, it } from "vitest";
import {
  addMonthsIso,
  deferReasonSummary,
  deferralPresets,
  formatDeferUntilLabel,
  isBookDeferred,
  normalizeDeferReason,
  normalizeDeferReturnStatus,
  normalizeDeferUntil,
} from "./deferrals.js";
import { countStaleShortlistBooks } from "./shortlist-age.js";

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
    const base = new Date(Date.UTC(2026, 0, 31)); // 2026-01-31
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

  it("identifies active deferrals and formats summaries", () => {
    expect(isBookDeferred({ defer_until: "2026-06-01" }, "2026-05-01")).toBe(true);
    expect(isBookDeferred({ defer_until: "2026-05-01" }, "2026-05-01")).toBe(false);
    expect(isBookDeferred({ series_held: true }, "2026-05-01")).toBe(true);
    expect(formatDeferUntilLabel("2026-10-15")).toBe("Oct 15, 2026");
    expect(deferReasonSummary("2026-10-15", "release_date")).toBe(
      "Waiting for release (Oct 15, 2026)",
    );
    expect(deferReasonSummary(null, "series_complete", true)).toBe(
      "Waiting for series to complete",
    );
  });

  it("excludes deferred and series-held books from stale shortlist counts", () => {
    const nowMs = Date.UTC(2026, 6, 1); // 2026-07-01
    const books = [
      // Active stale (> 6 months) -> counted
      { saved_at: "2025-01-01T00:00:00Z" },
      // Active fresh (< 6 months) -> not stale
      { saved_at: "2026-05-15T00:00:00Z" },
      // Snoozed stale book -> excluded
      { saved_at: "2025-01-01T00:00:00Z", defer_until: "2026-10-01" },
      // Series-held stale book -> excluded
      { saved_at: "2025-01-01T00:00:00Z", series_held: true },
      // Expired deferral on stale book -> counted again
      { saved_at: "2025-01-01T00:00:00Z", defer_until: "2026-06-01" },
    ];
    expect(countStaleShortlistBooks(books, nowMs)).toBe(2);
  });
});
