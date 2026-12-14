import { afterEach, describe, expect, it, vi } from "vitest";
import {
  applyBookStatusDeltas,
  buildRecommendationsSearchParams,
  buildViewUrl,
  readUrlViewState,
} from "./page-state";
import { formatRecommendationStatus } from "./live-status";
import { actions } from "../routes/+page.server";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

type TestBook = {
  id: number;
  title: string;
  status: string;
};

const book = (id: number, status = "recommended"): TestBook => ({
  id,
  title: `Book ${id}`,
  status,
});

describe("Did not finish (dnf) frontend state & action workflow", () => {
  it("parses and builds History URLs for filter=dnf", () => {
    const parsed = readUrlViewState(
      new URL("http://bookward.test/?view=decisions&filter=dnf"),
    );
    expect(parsed.view).toBe("decisions");
    expect(parsed.decisionFilter).toBe("dnf");

    const built = buildViewUrl(new URL("http://bookward.test/"), {
      view: "decisions",
      decisionFilter: "dnf",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: null,
      similarToCandidate: null,
    });
    expect(`${built.pathname}${built.search}`).toBe("/?view=decisions&filter=dnf");

    const params = buildRecommendationsSearchParams({
      status: "dnf",
      limit: 24,
      offset: 0,
    });
    expect(params.get("status")).toBe("dnf");
  });

  it("moves books between Shortlist, Discover, and History DNF slices accurately", () => {
    const initial = {
      serverBooks: [book(1, "recommended")],
      serverShortlistBooks: [book(2, "saved")],
      digestReviewBooks: [] as TestBook[],
      serverDecisions: [book(3, "maybe_later")],
      additionalDiscoverBooks: [] as TestBook[],
      filteredDiscoverBooks: [] as TestBook[],
      additionalDecisionBooks: [] as TestBook[],
      queriedDecisionBooks: [] as TestBook[],
      detachedBooks: new Map<number, TestBook>(),
    };

    const afterShortlistDnf = applyBookStatusDeltas(
      initial,
      [{ id: 2, status: "dnf" }],
      {
        hasLoadedQueriedDecisions: true,
        queriedDecisionApiStatus: "dnf",
      },
    );
    expect(
      afterShortlistDnf.serverShortlistBooks?.filter(
        (item) => item.status === "saved" || item.status === "imported",
      ),
    ).toEqual([]);
    expect(
      afterShortlistDnf.serverDecisions.map((item) => [item.id, item.status]),
    ).toEqual([
      [2, "dnf"],
      [3, "maybe_later"],
    ]);
    expect(
      afterShortlistDnf.queriedDecisionBooks.map((item) => [item.id, item.status]),
    ).toEqual([[2, "dnf"]]);

    const afterReturnToDiscover = applyBookStatusDeltas(
      {
        ...afterShortlistDnf,
        serverShortlistBooks: afterShortlistDnf.serverShortlistBooks ?? [],
      },
      [{ id: 2, status: "recommended" }],
      {
        hasLoadedQueriedDecisions: true,
        queriedDecisionApiStatus: "dnf",
      },
    );
    expect(
      afterReturnToDiscover.queriedDecisionBooks.filter((item) => item.status === "dnf"),
    ).toEqual([]);
    expect(afterReturnToDiscover.serverBooks.map((item) => item.id)).toContain(2);
  });

  it("formats live status copy for the Did not finish History filter", () => {
    expect(
      formatRecommendationStatus({
        view: "decisions",
        decisionFilter: "dnf",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        digestVisible: false,
        discoverHasMore: false,
        decisionsHasMore: false,
      }),
    ).toBe("No did not finish books.");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        decisionFilter: "dnf",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 3,
        hasActiveFilter: false,
        digestVisible: false,
        discoverHasMore: false,
        decisionsHasMore: true,
      }),
    ).toBe("More did not finish books are available.");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        decisionFilter: "dnf",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        digestVisible: false,
        discoverHasMore: false,
        decisionsHasMore: false,
        importedDnfCount: 2,
      }),
    ).toBe("Showing 2 imported did not finish books.");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        decisionFilter: "dnf",
        visibleCount: 1,
        matchedCount: 1,
        shortlistTotalCount: 0,
        totalDecisionCount: 4,
        hasActiveFilter: false,
        digestVisible: false,
        discoverHasMore: false,
        decisionsHasMore: false,
        importedDnfCount: 2,
      }),
    ).toBe("Showing 1 of 4 past decisions and 2 imported did not finish books.");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        decisionFilter: "dnf",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        digestVisible: false,
        discoverHasMore: false,
        decisionsHasMore: false,
        importedDnfLoading: true,
      }),
    ).toBe("Loading imported did not finish books…");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        decisionFilter: "dnf",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        digestVisible: false,
        discoverHasMore: false,
        decisionsHasMore: false,
        importedDnfError: true,
      }),
    ).toBe("");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        decisionFilter: "dnf",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: true,
        digestVisible: false,
        discoverHasMore: false,
        decisionsHasMore: false,
        importedDnfCount: 0,
      }),
    ).toBe("No books match these filters.");
  });

  it("submits action='dnf' through ?/decide and returns Undo toast metadata", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 42,
          status: "dnf",
          decision_id: 901,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const formData = new FormData();
    formData.set("id", "42");
    formData.set("status", "dnf");

    const result = (await actions.decide({
      request: new Request("http://bookward.test/?/decide", {
        method: "POST",
        body: formData,
      }),
      locals: { user: null },
    } as never)) as Record<string, unknown>;

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [calledUrl, calledInit] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(calledUrl).toContain("/api/recommendations/42/feedback");
    expect(JSON.parse(String(calledInit.body))).toEqual(
      expect.objectContaining({ action: "dnf" }),
    );
    expect(result).toEqual({
      message: "Marked as Did not finish.",
      undo_id: 901,
      id: 42,
      undo_label: "marking this book as did not finish",
      delta: {
        books: [{ id: 42, status: "dnf" }],
      },
    });
  });
});
