import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createTrackedJobsPoller,
  IDLE_OVERVIEW_JOBS,
  JOB_MAX_CONSECUTIVE_POLL_ERRORS,
  normalizeJobPayload,
  normalizeOverviewJobs,
  normalizePolledJobStatus,
  reconcileTrackedJobIds,
  resolveEffectiveOverviewJobs,
  shouldPollOverviewJobs,
  shouldPollTrackedJobs,
  TRACKED_JOB_POLL_INTERVAL_MS,
  type SettledTrackedJobsBatch,
  type TrackedJobsSnapshot,
} from "./overview-jobs";

afterEach(() => {
  vi.useRealTimers();
});

describe("overview-jobs helpers and bounded poller", () => {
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

  it("normalizes all terminal status variants and embedded result failures", () => {
    expect(normalizePolledJobStatus({ status: "done" })).toBe("complete");
    expect(normalizePolledJobStatus({ status: "completed" })).toBe("complete");
    expect(normalizePolledJobStatus({ status: "error" })).toBe("failed");
    expect(normalizePolledJobStatus({ status: "cancelled" })).toBe("failed");
    expect(normalizePolledJobStatus({ status: "canceled" })).toBe("failed");
    expect(normalizePolledJobStatus({ status: "aborted" })).toBe("failed");
    expect(
      normalizePolledJobStatus({ status: "unknown", error: "Feed timed out" }),
    ).toBe("failed");
    expect(
      normalizePolledJobStatus({
        status: "unknown",
        finished_at: "2026-12-02T00:00:00Z",
      }),
    ).toBe("complete");
    expect(normalizePolledJobStatus({ status: "unknown" })).toBe("queued");

    const embedded = normalizeJobPayload(
      {
        id: "job-digest",
        kind: "digest:manual",
        status: "complete",
        result: {
          status: "failed",
          channels: [
            { channel: "discord", status: "failed", error: "Webhook 404" },
          ],
        },
      },
      "job-digest",
    );
    expect(embedded?.status).toBe("failed");
    expect(embedded?.error).toBe("Discord: Webhook 404");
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

    expect(shouldPollOverviewJobs("sources", withKnownJob, ["job-5"])).toBe(
      false,
    );
    expect(shouldPollOverviewJobs("discover", withKnownJob, [])).toBe(false);
    expect(
      shouldPollOverviewJobs("sources", IDLE_OVERVIEW_JOBS, ["job-pending"]),
    ).toBe(false);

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
    const onSettled = vi.fn<(batch: SettledTrackedJobsBatch) => void>();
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
    expect(poller.getSnapshot()).toMatchObject({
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
    expect(onSettled.mock.calls[0][0].shouldRefreshWorkspace).toBe(true);
    expect(onInvalidate).not.toHaveBeenCalled();
    expect(poller.getSnapshot()).toMatchObject({
      active: false,
      jobIds: [],
      scanningSourceIds: [],
      sync: false,
      score: false,
    });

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

  it("stops polling after 5 consecutive 5xx or network errors, clears pending indicators, and permits manual retry without poll storms", async () => {
    vi.useFakeTimers();
    const states: TrackedJobsSnapshot[] = [];
    const notices: string[] = [];
    const settledBatches: SettledTrackedJobsBatch[] = [];
    let mode: "5xx" | "network" | "recover" = "5xx";

    const fetchMock = vi.fn().mockImplementation(async () => {
      if (mode === "network") {
        throw new TypeError("Failed to fetch");
      }
      if (mode === "5xx") {
        return new Response(
          JSON.stringify({ message: "Service temporarily unavailable." }),
          { status: 503, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          id: "job-src-5",
          kind: "source:5",
          status: "complete",
          result: { collected: 3, scored: 3 },
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    });

    const initialOverviewJobs = {
      active: true,
      source_ids: [5],
      sync: false,
      score: false,
      job_ids: ["job-src-5"],
    };

    const poller = createTrackedJobsPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({ "x-bookward-profile": "p1" }),
      onStateChange: (next) => states.push(next),
      onFailureNotice: (msg) => notices.push(msg),
      onSettled: (batch) => {
        settledBatches.push(batch);
      },
      onInvalidate: vi.fn(),
    });

    poller.syncOverviewJobs(initialOverviewJobs);
    poller.start();
    expect(poller.getSnapshot().scanningSourceIds).toEqual([5]);

    // First 4 consecutive 503 responses keep the pending scan state active.
    for (let i = 1; i < JOB_MAX_CONSECUTIVE_POLL_ERRORS; i += 1) {
      await vi.advanceTimersByTimeAsync(TRACKED_JOB_POLL_INTERVAL_MS);
      expect(fetchMock).toHaveBeenCalledTimes(i);
      expect(poller.getSnapshot().active).toBe(true);
      expect(poller.getSnapshot().scanningSourceIds).toEqual([5]);
    }

    // 5th consecutive 503 transitions to terminal failure and stops the timer.
    await vi.advanceTimersByTimeAsync(TRACKED_JOB_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONSECUTIVE_POLL_ERRORS);
    expect(poller.getSnapshot().active).toBe(false);
    expect(poller.getSnapshot().scanningSourceIds).toEqual([]);
    expect(
      resolveEffectiveOverviewJobs(initialOverviewJobs, poller.getSnapshot()),
    ).toEqual(IDLE_OVERVIEW_JOBS);
    expect(notices).toEqual(["Service temporarily unavailable."]);
    expect(settledBatches).toHaveLength(1);
    expect(settledBatches[0].shouldRefreshWorkspace).toBe(false);

    // Advancing 60 seconds produces ZERO further requests (no infinite polling).
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONSECUTIVE_POLL_ERRORS);

    // Manual retry with the same coalesced job ID experiencing prolonged network errors:
    mode = "network";
    poller.trackJob("job-src-5", {
      sourceId: 5,
      kind: "source:5",
      actionKey: "refresh-source-5",
    });
    // Repeated start()/trackJob() calls must not register duplicate timers or storm.
    poller.start();
    poller.trackJob("job-src-5", {
      sourceId: 5,
      kind: "source:5",
      actionKey: "refresh-source-5",
    });
    expect(poller.getSnapshot().scanningSourceIds).toEqual([5]);

    await vi.advanceTimersByTimeAsync(
      TRACKED_JOB_POLL_INTERVAL_MS * JOB_MAX_CONSECUTIVE_POLL_ERRORS,
    );
    expect(fetchMock).toHaveBeenCalledTimes(
      JOB_MAX_CONSECUTIVE_POLL_ERRORS * 2,
    );
    expect(poller.getSnapshot().active).toBe(false);
    expect(notices.at(-1)).toBe(
      "Bookward's recommendation engine is unavailable.",
    );

    // Idle again: zero poll storm while waiting before manual retry.
    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchMock).toHaveBeenCalledTimes(
      JOB_MAX_CONSECUTIVE_POLL_ERRORS * 2,
    );

    // Second manual retry once the engine recovers: polls once per tick and settles cleanly.
    mode = "recover";
    poller.trackJob("job-src-5-retry", {
      sourceId: 5,
      kind: "source:5",
      actionKey: "refresh-source-5",
    });
    expect(poller.getSnapshot().scanningSourceIds).toEqual([5]);

    await vi.advanceTimersByTimeAsync(TRACKED_JOB_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(
      JOB_MAX_CONSECUTIVE_POLL_ERRORS * 2 + 1,
    );
    expect(poller.getSnapshot().active).toBe(false);
    expect(settledBatches.at(-1)?.shouldRefreshWorkspace).toBe(true);

    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchMock).toHaveBeenCalledTimes(
      JOB_MAX_CONSECUTIVE_POLL_ERRORS * 2 + 1,
    );
    expect(states.at(-1)?.active).toBe(false);
  });

  it("resets consecutive error counter on an intermediate 200 OK and drops 400/404 jobs cleanly", async () => {
    const onSettled = vi.fn();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response("{}", { status: 502 }))
      .mockResolvedValueOnce(new Response("{}", { status: 502 }))
      .mockResolvedValueOnce(new Response("{}", { status: 502 }))
      .mockResolvedValueOnce(new Response("{}", { status: 502 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ id: "job-a", kind: "sync", status: "running" }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(new Response("{}", { status: 502 }))
      .mockResolvedValueOnce(new Response("{}", { status: 404 }));

    const poller = createTrackedJobsPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({}),
      onSettled,
      onInvalidate: vi.fn(),
    });

    poller.trackJob("job-a", { kind: "sync" });
    for (let i = 0; i < 6; i += 1) {
      await poller.pollOnce();
      expect(poller.getSnapshot().active).toBe(true);
    }
    await poller.pollOnce();
    expect(poller.getSnapshot().active).toBe(false);
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(onSettled.mock.calls[0][0].dropped).toHaveLength(1);
    expect(onSettled.mock.calls[0][0].shouldRefreshWorkspace).toBe(false);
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
    expect(poller.getSnapshot()).toMatchObject({
      active: true,
      jobIds: ["job-100"],
      scanningSourceIds: [],
      sync: false,
      score: true,
    });
  });
});
