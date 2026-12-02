import { afterEach, describe, expect, it, vi } from "vitest";
import { getSharedRatingSession } from "./components/reader/shared-rating-session";
import { createHistoryEditRefreshCoordinator } from "./history-edit-refresh";

function jsonResponse(payload: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => payload,
  };
}

describe("createHistoryEditRefreshCoordinator", () => {
  it("polls /api/jobs/[id] until complete, refreshes History and non-tracking Shortlist slices, and defers Discover refresh until entry", async () => {
    const requestedUrls: string[] = [];
    const requestHeaders: Array<HeadersInit | undefined> = [];
    let pollCount = 0;
    let activeView: "history" | "saved" | "discover" = "history";
    let refreshedShortlist: Array<{ id: number; title: string; score: number }> = [];
    const refreshHistoryScores = vi.fn().mockResolvedValue(undefined);
    const refreshDiscoverNow = vi.fn().mockResolvedValue(undefined);

    const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
      requestedUrls.push(url);
      requestHeaders.push(init?.headers);
      if (url === "/api/jobs/job-score-1") {
        pollCount += 1;
        return jsonResponse({
          id: "job-score-1",
          kind: "score",
          status: pollCount < 3 ? "running" : "complete",
        });
      }
      if (url === "/api/recommendations?status=saved&limit=2&offset=0") {
        return jsonResponse({
          items: [
            { id: 1, title: "Shortlist One", score: 88.4 },
            { id: 2, title: "Shortlist Two", score: 84.1 },
          ],
          has_more: true,
        });
      }
      if (url === "/api/recommendations?status=saved&limit=2&offset=2") {
        return jsonResponse({
          items: [{ id: 3, title: "Shortlist Three", score: 79.5 }],
          has_more: false,
        });
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const coordinator = createHistoryEditRefreshCoordinator<{
      id: number;
      title: string;
      score: number;
    }>({
      fetchImpl,
      getProfileHeaders: () => ({ "x-bookward-profile": "alice-profile" }),
      refreshHistoryScores,
      onShortlistRefreshed: (books) => {
        refreshedShortlist = books;
      },
      isDiscoverActive: () => activeView === "discover",
      refreshDiscoverNow,
      shortlistPageSize: 2,
      pollIntervalMs: 1,
      sleep: async () => undefined,
    });

    await coordinator.scheduleAfterHistoryEdit("job-score-1");

    expect(pollCount).toBe(3);
    expect(refreshHistoryScores).toHaveBeenCalledTimes(1);
    expect(refreshedShortlist).toEqual([
      { id: 1, title: "Shortlist One", score: 88.4 },
      { id: 2, title: "Shortlist Two", score: 84.1 },
      { id: 3, title: "Shortlist Three", score: 79.5 },
    ]);
    // Never issues a tracking Discover fetch while editing in History/Shortlist
    expect(requestedUrls.some((url) => url.includes("status=recommended"))).toBe(false);
    expect(refreshDiscoverNow).not.toHaveBeenCalled();
    expect(coordinator.isDiscoverDirty()).toBe(true);
    for (const hdrs of requestHeaders) {
      expect(hdrs).toEqual({ "x-bookward-profile": "alice-profile" });
    }

    // Switching to Shortlist leaves Discover dirty without triggering Discover refresh
    activeView = "saved";
    expect(coordinator.isDiscoverDirty()).toBe(true);
    expect(refreshDiscoverNow).not.toHaveBeenCalled();

    // Entering Discover triggers a single lazy refresh and clears dirty state
    activeView = "discover";
    await expect(coordinator.refreshDiscoverOnEntry()).resolves.toBe(true);
    expect(refreshDiscoverNow).toHaveBeenCalledTimes(1);
    expect(coordinator.isDiscoverDirty()).toBe(false);

    // Subsequent Discover re-entries do not re-fetch when clean
    await expect(coordinator.refreshDiscoverOnEntry()).resolves.toBe(false);
    expect(refreshDiscoverNow).toHaveBeenCalledTimes(1);
  });

  it("supersedes in-flight job polling when a newer History edit arrives", async () => {
    let releaseFirstPoll!: () => void;
    const firstPollGate = new Promise<void>((resolve) => {
      releaseFirstPoll = resolve;
    });
    const refreshHistoryScores = vi.fn().mockResolvedValue(undefined);
    const onShortlistRefreshed = vi.fn();

    const fetchImpl = vi.fn(async (url: string) => {
      if (url === "/api/jobs/job-old") {
        await firstPollGate;
        return jsonResponse({ id: "job-old", kind: "score", status: "complete" });
      }
      if (url === "/api/jobs/job-new") {
        return jsonResponse({ id: "job-new", kind: "score", status: "complete" });
      }
      if (url.startsWith("/api/recommendations?status=saved")) {
        return jsonResponse({ items: [{ id: 7, title: "Saved Book", score: 91.0 }], has_more: false });
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    const coordinator = createHistoryEditRefreshCoordinator<{
      id: number;
      title: string;
      score: number;
    }>({
      fetchImpl,
      getProfileHeaders: () => ({ "x-bookward-profile": "alice-profile" }),
      refreshHistoryScores,
      onShortlistRefreshed,
      isDiscoverActive: () => false,
      refreshDiscoverNow: vi.fn().mockResolvedValue(undefined),
      pollIntervalMs: 0,
      sleep: async () => undefined,
    });

    const firstTask = coordinator.scheduleAfterHistoryEdit("job-old");
    const secondTask = coordinator.scheduleAfterHistoryEdit("job-new");
    releaseFirstPoll();
    await Promise.all([firstTask, secondTask]);

    // Only the latest generation refreshes History scores and Shortlist
    expect(refreshHistoryScores).toHaveBeenCalledTimes(1);
    expect(onShortlistRefreshed).toHaveBeenCalledTimes(1);
    expect(onShortlistRefreshed).toHaveBeenCalledWith([
      { id: 7, title: "Saved Book", score: 91.0 },
    ]);
  });

  it("refreshes Discover immediately when an edit finishes while Discover is active", async () => {
    const refreshDiscoverNow = vi.fn().mockResolvedValue(undefined);
    const coordinator = createHistoryEditRefreshCoordinator<{ id: number }>({
      fetchImpl: vi.fn(async (url: string) => {
        if (url === "/api/jobs/job-live") {
          return jsonResponse({ id: "job-live", kind: "score", status: "complete" });
        }
        return jsonResponse({ items: [], has_more: false });
      }),
      getProfileHeaders: () => ({ "x-bookward-profile": "alice-profile" }),
      refreshHistoryScores: vi.fn().mockResolvedValue(undefined),
      onShortlistRefreshed: vi.fn(),
      isDiscoverActive: () => true,
      refreshDiscoverNow,
      pollIntervalMs: 0,
      sleep: async () => undefined,
    });

    await coordinator.scheduleAfterHistoryEdit("job-live");

    expect(refreshDiscoverNow).toHaveBeenCalledTimes(1);
    expect(coordinator.isDiscoverDirty()).toBe(false);
  });
});

describe("getSharedRatingSession history-edit refresh integration", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("forwards follow-up scoring job_id from PUT /api/reading-history/[id] to onHistoryEditCommitted and falls back to scoreRefreshListeners when absent", async () => {
    const fetchMock = vi.fn(async () =>
      new Response(
        JSON.stringify({
          item: { id: 12, rating: 5 },
          job_id: "job-rating-99",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const session = getSharedRatingSession({});
    const scoreRefreshListener = vi.fn();
    session.subscribeScoreRefresh(scoreRefreshListener);
    const onHistoryEditCommitted = vi.fn();
    const announceSuccess = vi.fn();

    session.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "alice-profile" }),
      announceSuccess,
      announceError: vi.fn(),
      onHistoryEditCommitted,
    });

    await session.controller.update(
      { id: 12, title: "Left Hand of Darkness", rating: null },
      5,
      "history",
    );

    expect(onHistoryEditCommitted).toHaveBeenCalledTimes(1);
    expect(onHistoryEditCommitted).toHaveBeenCalledWith("job-rating-99");
    expect(scoreRefreshListener).not.toHaveBeenCalled();

    // Without onHistoryEditCommitted (standalone component mount), falls back to scoreRefreshListeners
    session.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "alice-profile" }),
      announceSuccess,
      announceError: vi.fn(),
    });
    await session.controller.update(
      { id: 12, title: "Left Hand of Darkness", rating: 5 },
      4,
      "history",
    );
    expect(scoreRefreshListener).toHaveBeenCalledTimes(1);
  });
});
