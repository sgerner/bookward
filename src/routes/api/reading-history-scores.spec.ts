import { afterEach, describe, expect, it, vi } from "vitest";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { EngineError } from "#lib/server/engine.js";
import { GET } from "./reading-history/scores/+server";

afterEach(() => vi.clearAllMocks());

describe("reading-history scores endpoint", () => {
  it("defaults to a bounded 200-row batch and forwards valid 200-row requests", async () => {
    engineMock.mockResolvedValue([
      {
        id: 11,
        algorithm_score: 88.4,
        algorithm_explanation: ["Strong thematic match"],
        metadata_confidence: 1,
      },
    ]);

    const defaultResponse = await GET({
      url: new URL("http://bookward.test/api/reading-history/scores"),
    } as never);
    expect(defaultResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/scores?offset=0&limit=200",
    );
    expect(await defaultResponse.json()).toEqual({
      scores: [
        {
          id: 11,
          algorithm_score: 88.4,
          algorithm_explanation: ["Strong thematic match"],
          metadata_confidence: 1,
        },
      ],
    });

    const pagedResponse = await GET({
      url: new URL(
        "http://bookward.test/api/reading-history/scores?offset=200&limit=200",
      ),
    } as never);
    expect(pagedResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith(
      "/api/reading-history/scores?offset=200&limit=200",
    );
  });

  it("rejects out-of-range score batch parameters before contacting the engine", async () => {
    for (const invalidQuery of [
      "limit=0",
      "limit=201",
      "offset=-1",
      "limit=20.5",
    ]) {
      const response = await GET({
        url: new URL(
          `http://bookward.test/api/reading-history/scores?${invalidQuery}`,
        ),
      } as never);
      expect(response.status, invalidQuery).toBe(400);
    }
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("forwards upstream engine errors cleanly so failed batches can be retried", async () => {
    engineMock.mockRejectedValueOnce(
      new EngineError("Upstream score batch failed.", 502),
    );

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/reading-history/scores?offset=200&limit=200",
      ),
    } as never);
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({
      message: "Upstream score batch failed.",
    });
  });

  it("forwards comma-separated and repeated positive integer ids up to 200 in request order", async () => {
    engineMock.mockResolvedValue([
      {
        id: 42,
        algorithm_score: 91.3,
        algorithm_explanation: ["High affinity"],
        metadata_confidence: 1,
      },
      {
        id: 7,
        algorithm_score: 74.1,
        algorithm_explanation: ["Secondary match"],
        metadata_confidence: 0.9,
      },
      {
        id: 19,
        algorithm_score: 82.0,
        algorithm_explanation: ["Author overlap"],
        metadata_confidence: 1,
      },
    ]);

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/reading-history/scores?ids=42,7&ids=42&ids=19",
      ),
    } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/scores?ids=42,7,19",
    );
    expect(await response.json()).toEqual({
      scores: [
        {
          id: 42,
          algorithm_score: 91.3,
          algorithm_explanation: ["High affinity"],
          metadata_confidence: 1,
        },
        {
          id: 7,
          algorithm_score: 74.1,
          algorithm_explanation: ["Secondary match"],
          metadata_confidence: 0.9,
        },
        {
          id: 19,
          algorithm_score: 82.0,
          algorithm_explanation: ["Author overlap"],
          metadata_confidence: 1,
        },
      ],
    });

    const maxIds = Array.from({ length: 200 }, (_, idx) => idx + 1).join(",");
    const maxResponse = await GET({
      url: new URL(
        `http://bookward.test/api/reading-history/scores?ids=${maxIds}`,
      ),
    } as never);
    expect(maxResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith(
      `/api/reading-history/scores?ids=${maxIds}`,
    );
  });

  it("rejects empty, non-positive, malformed, or >200 ids queries with HTTP 400", async () => {
    const tooManyIds = Array.from({ length: 201 }, (_, idx) => idx + 1).join(
      ",",
    );
    for (const invalidQuery of [
      "ids=",
      "ids=0",
      "ids=-1",
      "ids=1.5",
      "ids=abc",
      "ids=01",
      "ids=1,,2",
      `ids=${tooManyIds}`,
    ]) {
      const response = await GET({
        url: new URL(
          `http://bookward.test/api/reading-history/scores?${invalidQuery}`,
        ),
      } as never);
      expect(response.status, invalidQuery).toBe(400);
    }
    expect(engineMock).not.toHaveBeenCalled();
  });
});
