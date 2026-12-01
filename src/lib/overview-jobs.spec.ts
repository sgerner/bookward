import { describe, expect, it } from "vitest";
import {
  formatSourcePreviewSummary,
  IDLE_OVERVIEW_JOBS,
  normalizeOverviewJobs,
  reconcileTrackedJobIds,
  shouldPollOverviewJobs,
} from "./overview-jobs";

describe("overview-jobs helpers", () => {
  it("normalizes missing or malformed overview.jobs payloads to idle state", () => {
    expect(normalizeOverviewJobs(undefined)).toEqual(IDLE_OVERVIEW_JOBS);
    expect(normalizeOverviewJobs(null)).toEqual(IDLE_OVERVIEW_JOBS);
    expect(normalizeOverviewJobs("invalid")).toEqual(IDLE_OVERVIEW_JOBS);
  });

  it("deduplicates source IDs and job IDs and derives active state", () => {
    expect(
      normalizeOverviewJobs({
        active: false,
        source_ids: [14, 3, 14, -1, 0, "7", 8.5],
        sync: false,
        score: true,
        job_ids: [" job-b ", "job-a", "job-b", "", 42],
      }),
    ).toEqual({
      active: true,
      source_ids: [3, 14],
      sync: false,
      score: true,
      job_ids: ["job-b", "job-a"],
    });
  });

  it("reconciles client-tracked job IDs against active overview job IDs", () => {
    expect(reconcileTrackedJobIds([], IDLE_OVERVIEW_JOBS)).toEqual([]);
    expect(
      reconcileTrackedJobIds(["job-1", "job-2"], IDLE_OVERVIEW_JOBS),
    ).toEqual([]);
    expect(
      reconcileTrackedJobIds(["job-1", "job-2"], {
        active: true,
        source_ids: [7],
        sync: false,
        score: false,
        job_ids: ["job-2", "job-3"],
      }),
    ).toEqual(["job-2"]);
    expect(
      reconcileTrackedJobIds(["job-1"], {
        active: true,
        source_ids: [],
        sync: false,
        score: true,
        job_ids: [],
      }),
    ).toEqual(["job-1"]);
  });

  it("polls only on sources and discover while overview or tracked jobs remain active", () => {
    const activeOverview = {
      active: true,
      source_ids: [5],
      sync: false,
      score: false,
      job_ids: ["job-5"],
    };
    expect(shouldPollOverviewJobs("sources", activeOverview)).toBe(true);
    expect(shouldPollOverviewJobs("discover", activeOverview)).toBe(true);
    expect(shouldPollOverviewJobs("saved", activeOverview)).toBe(false);
    expect(shouldPollOverviewJobs("decisions", activeOverview)).toBe(false);
    expect(shouldPollOverviewJobs("settings", activeOverview)).toBe(false);

    expect(shouldPollOverviewJobs("sources", IDLE_OVERVIEW_JOBS)).toBe(false);
    expect(shouldPollOverviewJobs("discover", IDLE_OVERVIEW_JOBS)).toBe(false);
    expect(
      shouldPollOverviewJobs("sources", IDLE_OVERVIEW_JOBS, ["job-pending"]),
    ).toBe(true);
    expect(
      shouldPollOverviewJobs("discover", IDLE_OVERVIEW_JOBS, ["job-pending"]),
    ).toBe(true);
    expect(
      shouldPollOverviewJobs("settings", IDLE_OVERVIEW_JOBS, ["job-pending"]),
    ).toBe(false);
    expect(
      shouldPollOverviewJobs("discover", IDLE_OVERVIEW_JOBS, [], {
        discoverPreparing: true,
      }),
    ).toBe(true);
    expect(
      shouldPollOverviewJobs("sources", IDLE_OVERVIEW_JOBS, [], {
        discoverPreparing: true,
      }),
    ).toBe(false);
    expect(
      shouldPollOverviewJobs("sources", IDLE_OVERVIEW_JOBS, [], {
        localScanningQueued: true,
      }),
    ).toBe(true);
  });

  it("formats source preview summaries separating confirmed matches from untagged books", () => {
    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 0,
        pendingCatalogCount: 0,
      }),
    ).toBe("Preview found 0 recognizable books at that URL.");

    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 4,
        pendingCatalogCount: 4,
      }),
    ).toBe(
      "Preview matched 0 confirmed genres across 4 books; 4 untagged books pending catalog verification during scanning.",
    );

    expect(
      formatSourcePreviewSummary({
        count: 1,
        rawCount: 2,
        pendingCatalogCount: 1,
      }),
    ).toBe(
      "Preview matched 1 of 2 books (1 untagged book pending catalog verification during scanning).",
    );

    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 6,
        pendingCatalogCount: 0,
      }),
    ).toBe(
      "Preview matched 0 of 6 books. Saving zero-match filters will keep existing candidates.",
    );

    expect(
      formatSourcePreviewSummary({
        count: 3,
        rawCount: 5,
        pendingCatalogCount: 0,
      }),
    ).toBe("Preview matched 3 of 5 books.");
  });
});
