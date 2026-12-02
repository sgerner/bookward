import { describe, expect, it, vi } from "vitest";
import {
  createTrackedJobsPoller,
  formatSourcePreviewSummary,
  IDLE_OVERVIEW_JOBS,
  normalizeOverviewJobs,
  reconcileTrackedJobIds,
  shouldPollOverviewJobs,
  shouldPollTrackedJobs,
  type TrackedJobsSnapshot,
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

  it("polls /api/jobs/[id] when job IDs are known and avoids full-overview polling", () => {
    const withKnownJob = {
      active: true,
      source_ids: [5],
      sync: false,
      score: false,
      job_ids: ["job-5"],
    };
    expect(shouldPollTrackedJobs("sources", ["job-5"])).toBe(true);
    expect(shouldPollTrackedJobs("discover", ["job-5"])).toBe(true);
    expect(shouldPollTrackedJobs("saved", ["job-5"])).toBe(false);
    expect(shouldPollTrackedJobs("decisions", ["job-5"])).toBe(false);
    expect(shouldPollTrackedJobs("settings", ["job-5"])).toBe(false);
    expect(shouldPollTrackedJobs("sources", [])).toBe(false);

    // Full-overview polling must remain disabled whenever a job ID is known.
    expect(shouldPollOverviewJobs("sources", withKnownJob, ["job-5"])).toBe(
      false,
    );
    expect(shouldPollOverviewJobs("discover", withKnownJob, [])).toBe(false);
    expect(
      shouldPollOverviewJobs("sources", IDLE_OVERVIEW_JOBS, ["job-pending"]),
    ).toBe(false);

    // Fallback overview polling runs only when active state has no known job IDs.
    const activeWithoutJobIds = {
      active: true,
      source_ids: [5],
      sync: false,
      score: false,
      job_ids: [],
    };
    expect(shouldPollOverviewJobs("sources", activeWithoutJobIds)).toBe(true);
    expect(shouldPollOverviewJobs("discover", activeWithoutJobIds)).toBe(true);
    expect(shouldPollOverviewJobs("settings", activeWithoutJobIds)).toBe(false);
    expect(
      shouldPollOverviewJobs("discover", IDLE_OVERVIEW_JOBS, [], {
        discoverPreparing: true,
      }),
    ).toBe(true);
  });

  it("polls GET /api/jobs/[id] without refreshing overview until tracked jobs complete", async () => {
    const states: TrackedJobsSnapshot[] = [];
    const onSettled = vi.fn();
    const onInvalidate = vi.fn();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: "job-14",
            kind: "source:14",
            status: "running",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: "job-14",
            kind: "source:14",
            status: "complete",
            result: { collected: 5, scored: 5 },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );

    const poller = createTrackedJobsPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({ "x-bookward-profile": "p1" }),
      onStateChange: (state) => states.push(state),
      onSettled,
      onInvalidate,
    });

    poller.trackJob("job-14", { sourceId: 14 });
    expect(poller.getSnapshot()).toEqual({
      active: true,
      jobIds: ["job-14"],
      scanningSourceIds: [14],
      sync: false,
      score: false,
    });

    await poller.pollOnce();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "/api/jobs/job-14",
      expect.objectContaining({
        headers: { "x-bookward-profile": "p1" },
      }),
    );
    expect(onSettled).not.toHaveBeenCalled();
    expect(poller.getSnapshot().scanningSourceIds).toEqual([14]);

    await poller.pollOnce();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(onInvalidate).not.toHaveBeenCalled();
    expect(poller.getSnapshot()).toEqual({
      active: false,
      jobIds: [],
      scanningSourceIds: [],
      sync: false,
      score: false,
    });

    // Stale overviewJobs still carrying job-14 before refreshAll resolves must not re-add it.
    poller.syncOverviewJobs({
      active: true,
      source_ids: [14],
      sync: false,
      score: false,
      job_ids: ["job-14"],
    });
    expect(poller.getSnapshot().active).toBe(false);
    expect(states.at(-1)?.active).toBe(false);
  });

  it("stops and invalidates on 401/409 profile mismatch and fences reset()", async () => {
    const onSettled = vi.fn();
    const onInvalidate = vi.fn();
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ message: "Profile changed" }), {
        status: 409,
        headers: { "content-type": "application/json" },
      }),
    );

    const poller = createTrackedJobsPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({ "x-bookward-profile": "stale" }),
      onSettled,
      onInvalidate,
    });

    poller.trackJob("job-99", { sourceId: 9 });
    await poller.pollOnce();

    expect(onInvalidate).toHaveBeenCalledTimes(1);
    expect(onSettled).not.toHaveBeenCalled();
    expect(poller.getSnapshot().active).toBe(false);

    poller.reset();
    poller.trackJob("job-100", { kind: "score" });
    expect(poller.getSnapshot()).toEqual({
      active: true,
      jobIds: ["job-100"],
      scanningSourceIds: [],
      sync: false,
      score: true,
    });
  });

  it("formats source preview summaries separating confirmed matches from untagged books", () => {
    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 4,
        untaggedCount: 4,
        includeGenres: "Science fiction",
      }),
    ).toBe(
      "Preview matched 0 of 4 books directly; 4 untagged books will be verified in catalog audits.",
    );

    expect(
      formatSourcePreviewSummary({
        count: 1,
        rawCount: 2,
        untaggedCount: 1,
        includeGenres: "Science fiction",
      }),
    ).toBe(
      "Preview matched 1 of 2 books (1 untagged queued for catalog verification).",
    );

    expect(
      formatSourcePreviewSummary({
        count: 0,
        rawCount: 6,
        untaggedCount: 3,
        includeGenres: " ",
      }),
    ).toBe(
      "Preview matched 0 of 6 books. Saving zero-match filters will keep existing candidates.",
    );

    expect(
      formatSourcePreviewSummary({
        count: 3,
        rawCount: 5,
        untaggedCount: 0,
        includeGenres: "",
      }),
    ).toBe("Preview matched 3 of 5 books.");
  });
});
