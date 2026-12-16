import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { CANDIDATE_ID_VALIDATION_MESSAGE } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import { PUT } from "./+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineStatus = vi.mocked(engineStatus);

function makeEvent(id: string, body: string | Record<string, unknown>) {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  return {
    params: { id },
    request: new Request(
      `http://bookward.test/api/recommendations/${id}/shortlist-position`,
      {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: raw,
      },
    ),
  } as unknown as Parameters<typeof PUT>[0];
}

describe("PUT /api/recommendations/[id]/shortlist-position proxy", () => {
  it("forwards valid positive integer and null position updates to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 12,
      shortlist_position: 2,
      status: "saved",
      positions: [
        { id: 10, shortlist_position: 1 },
        { id: 12, shortlist_position: 2 },
      ],
      job_id: null,
    });

    const response = await PUT(makeEvent("12", { shortlist_position: 2 }));
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/12/shortlist-position",
      {
        method: "PUT",
        body: JSON.stringify({ shortlist_position: 2 }),
      },
    );
    expect(await response.json()).toEqual({
      id: 12,
      shortlist_position: 2,
      status: "saved",
      positions: [
        { id: 10, shortlist_position: 1 },
        { id: 12, shortlist_position: 2 },
      ],
      job_id: null,
    });

    mockedEngine.mockResolvedValueOnce({
      id: 12,
      shortlist_position: null,
      status: "saved",
      positions: [{ id: 10, shortlist_position: 1 }],
      job_id: null,
    });
    const clearResponse = await PUT(
      makeEvent("12", { shortlist_position: null }),
    );
    expect(clearResponse.status).toBe(200);
    expect(await clearResponse.json()).toEqual({
      id: 12,
      shortlist_position: null,
      status: "saved",
      positions: [{ id: 10, shortlist_position: 1 }],
      job_id: null,
    });
  });

  it("rejects invalid candidate IDs with HTTP 400", async () => {
    mockedEngine.mockReset();
    for (const badId of ["0", "-3", "abc", "1.5"]) {
      const response = await PUT(makeEvent(badId, { shortlist_position: 1 }));
      expect(response.status).toBe(400);
      expect(await response.json()).toEqual({
        message: CANDIDATE_ID_VALIDATION_MESSAGE,
      });
    }
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("rejects malformed JSON, missing key, and non-positive or non-integer values", async () => {
    mockedEngine.mockReset();

    expect((await PUT(makeEvent("12", "{bad json"))).status).toBe(400);
    expect((await PUT(makeEvent("12", {}))).status).toBe(400);
    for (const badValue of [0, -1, 1.5, "2", true, false, []]) {
      const response = await PUT(
        makeEvent("12", { shortlist_position: badValue }),
      );
      expect(response.status).toBe(400);
    }
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards upstream engine errors with mapped status code", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(404);
    mockedEngine.mockRejectedValueOnce(new Error("Candidate not found"));

    const response = await PUT(makeEvent("999", { shortlist_position: 1 }));
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Candidate not found" });
  });
});
