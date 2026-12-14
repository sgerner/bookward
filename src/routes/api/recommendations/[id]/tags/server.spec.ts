import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import {
  MAX_PERSONAL_TAGS,
  MAX_PERSONAL_TAG_LENGTH,
  PERSONAL_TAGS_COUNT_VALIDATION_MESSAGE,
  PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
  PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
} from "#lib/personal-tags.js";
import { CANDIDATE_ID_VALIDATION_MESSAGE } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import { PUT } from "./+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineStatus = vi.mocked(engineStatus);

function makeEvent(id: string, body: string | Record<string, unknown>) {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  return {
    params: { id },
    request: new Request(`http://bookward.test/api/recommendations/${id}/tags`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: raw,
    }),
  } as unknown as Parameters<typeof PUT>[0];
}

describe("PUT /api/recommendations/[id]/tags proxy", () => {
  it("normalizes and forwards valid tag updates to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 12,
      tags: ["book-club", "library hold"],
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("12", {
        tags: ["  book-club  ", "library   hold", "BOOK-CLUB", " "],
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/12/tags", {
      method: "PUT",
      body: JSON.stringify({ tags: ["book-club", "library hold"] }),
    });
    expect(await response.json()).toEqual({
      id: 12,
      tags: ["book-club", "library hold"],
      status: "saved",
      job_id: null,
    });
  });

  it("rejects invalid candidate IDs with HTTP 400", async () => {
    mockedEngine.mockReset();
    for (const badId of ["0", "-3", "abc", "1.5"]) {
      const response = await PUT(makeEvent(badId, { tags: ["book-club"] }));
      expect(response.status).toBe(400);
      expect(await response.json()).toEqual({
        message: CANDIDATE_ID_VALIDATION_MESSAGE,
      });
    }
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("rejects malformed JSON, missing tags key, non-array values, overlong tags, and too many tags", async () => {
    mockedEngine.mockReset();

    expect((await PUT(makeEvent("12", "{bad json"))).status).toBe(400);

    const missingKey = await PUT(makeEvent("12", {}));
    expect(missingKey.status).toBe(400);
    expect(await missingKey.json()).toEqual({
      message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
    });

    const nonArray = await PUT(makeEvent("12", { tags: "book-club" }));
    expect(nonArray.status).toBe(400);
    expect(await nonArray.json()).toEqual({
      message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
    });

    const tooLong = await PUT(
      makeEvent("12", { tags: ["x".repeat(MAX_PERSONAL_TAG_LENGTH + 1)] }),
    );
    expect(tooLong.status).toBe(400);
    expect(await tooLong.json()).toEqual({
      message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
    });

    const tooMany = await PUT(
      makeEvent("12", {
        tags: Array.from({ length: MAX_PERSONAL_TAGS + 1 }, (_, i) => `tag-${i}`),
      }),
    );
    expect(tooMany.status).toBe(400);
    expect(await tooMany.json()).toEqual({
      message: PERSONAL_TAGS_COUNT_VALIDATION_MESSAGE,
    });

    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards upstream engine errors with mapped status code", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(404);
    mockedEngine.mockRejectedValueOnce(new Error("Candidate not found"));

    const response = await PUT(makeEvent("999", { tags: ["book-club"] }));
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Candidate not found" });
  });
});
