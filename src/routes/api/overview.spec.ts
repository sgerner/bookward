import { afterEach, describe, expect, it, vi } from "vitest";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { EngineError } from "#lib/server/engine.js";
import { GET } from "./overview/+server";

afterEach(() => {
  vi.clearAllMocks();
});

const makeEngineRecommendation = (
  id: number,
  status: string,
  genres: string[] = ["Science Fiction"],
) => ({
  id,
  title: `Book ${id}`,
  author: `Author ${id}`,
  description: `Synopsis ${id}`,
  cover_url: `https://covers.example/${id}.jpg`,
  source_url: `https://books.example/${id}`,
  source_id: 2,
  source_enabled: true,
  release_date: "2026-05-01",
  date_kind: "day",
  genres,
  score: 90 - id,
  explanation: [`Match ${id}`],
  status,
  source_name: "Feed",
});

describe("/api/overview endpoint", () => {
  it("validates view and filter parameters and always sets Cache-Control: private, no-store", async () => {
    for (const invalidQuery of [
      "",
      "view=unknown",
      "view=decisions&filter=invalid",
    ]) {
      const response = await GET({
        url: new URL(
          `http://bookward.test/api/overview${invalidQuery ? `?${invalidQuery}` : ""}`,
        ),
      } as never);
      const payload = await response.json();

      expect(response.status).toBe(400);
      expect(response.headers.get("cache-control")).toBe("private, no-store");
      expect(payload).toEqual({ message: "Choose a valid overview slice." });
    }
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("forwards discover slice requests and attaches run IDs only to recommended items", async () => {
    engineMock.mockResolvedValue({
      recommendation_run_id: "run-discover-1234",
      counts: {
        reads: 18,
        candidates: 42,
        accepted_candidates: 35,
        decision_candidates: 9,
        shortlist_candidates: 4,
      },
      preparation: {
        active: false,
        scanning: false,
        scoring: false,
      },
      hydrated: {
        discover: true,
        saved: false,
        decisions: false,
        history: false,
      },
      recommendations: [
        makeEngineRecommendation(1, "recommended", ["Space Opera", "Fantasy"]),
        makeEngineRecommendation(2, "saved", ["Mystery"]),
      ],
      recommendations_has_more: true,
      recommendation_genres: ["Fantasy", "Space Opera"],
      decisions: [],
      decisions_has_more: false,
      decision_genres: [],
      history: [],
    });

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/overview?view=discover&filter=read",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(engineMock).toHaveBeenCalledWith(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=discover",
    );
    expect(payload.recommendation_run_id).toBe("run-discover-1234");
    expect(payload.books).toHaveLength(2);
    expect(payload.books[0].recommendation_run_id).toBe("run-discover-1234");
    expect(payload.books[1].recommendation_run_id).toBe("");
    expect(payload.shortlistCount).toBe(4);
    expect(payload.readCount).toBe(18);
    expect(payload.recommendations_has_more).toBe(true);
    expect(payload.recommendation_genres).toEqual(["Fantasy", "Space Opera"]);
    expect(payload.hydrated).toEqual({
      discover: true,
      saved: false,
      decisions: false,
      history: false,
    });
    expect(payload.overviewJobs).toEqual({
      active: false,
      source_ids: [],
      sync: false,
      score: false,
      job_ids: [],
    });
  });

  it("forwards decisions filter hints and maps saved and settings slices with empty run IDs", async () => {
    engineMock.mockResolvedValueOnce({
      recommendation_run_id: "",
      counts: {
        reads: 7,
        shortlist_candidates: 3,
        decision_candidates: 5,
      },
      hydrated: {
        discover: false,
        saved: false,
        decisions: true,
        history: false,
      },
      recommendations: [],
      decisions: [makeEngineRecommendation(11, "rejected", ["Thriller"])],
      decisions_has_more: true,
      decision_genres: ["Thriller"],
      history: [],
    });

    const decisionsResponse = await GET({
      url: new URL(
        "http://bookward.test/api/overview?view=decisions&filter=rejected",
      ),
    } as never);
    const decisionsPayload = await decisionsResponse.json();

    expect(decisionsResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=decisions&filter=rejected",
    );
    expect(decisionsPayload.decisions).toHaveLength(1);
    expect(decisionsPayload.decisions[0].recommendation_run_id).toBe("");
    expect(decisionsPayload.decisions_has_more).toBe(true);
    expect(decisionsPayload.decision_genres).toEqual(["Thriller"]);
    expect(decisionsPayload.shortlistCount).toBe(3);

    engineMock.mockResolvedValueOnce({
      recommendation_run_id: "",
      counts: { reads: 2, shortlist_candidates: 2 },
      hydrated: {
        discover: false,
        saved: true,
        decisions: false,
        history: false,
      },
      recommendations: [
        makeEngineRecommendation(21, "saved"),
        makeEngineRecommendation(22, "imported"),
      ],
      decisions: [],
      history: [],
    });

    const savedResponse = await GET({
      url: new URL("http://bookward.test/api/overview?view=saved"),
    } as never);
    const savedPayload = await savedResponse.json();

    expect(savedResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=saved",
    );
    expect(savedPayload.books.map((b: { status: string }) => b.status)).toEqual([
      "saved",
      "imported",
    ]);
    expect(
      savedPayload.books.every(
        (b: { recommendation_run_id: string }) => b.recommendation_run_id === "",
      ),
    ).toBe(true);
  });

  it("propagates upstream EngineError status via engineStatus with private no-store cache headers", async () => {
    engineMock.mockRejectedValueOnce(
      new EngineError("Bookward's recommendation engine is unavailable.", 503),
    );

    const response = await GET({
      url: new URL("http://bookward.test/api/overview?view=settings"),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(503);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(payload).toEqual({
      message: "Bookward's recommendation engine is unavailable.",
    });
  });
});
