import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import {
  CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE,
  CONTENT_WARNINGS_NOTE_TYPE_VALIDATION_MESSAGE,
  MAX_CONTENT_WARNINGS_NOTE_LENGTH,
} from "#lib/content-warnings.js";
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
      `http://bookward.test/api/recommendations/${id}/content-warnings`,
      {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: raw,
      },
    ),
  } as unknown as Parameters<typeof PUT>[0];
}

describe("PUT /api/recommendations/[id]/content-warnings proxy", () => {
  it("normalizes and forwards valid content warnings updates to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 12,
      content_warnings: "Animal harm\nMedical trauma",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("12", {
        content_warnings: "  Animal harm\r\nMedical trauma  ",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/12/content-warnings",
      {
        method: "PUT",
        body: JSON.stringify({
          content_warnings: "Animal harm\nMedical trauma",
        }),
      },
    );
    expect(await response.json()).toEqual({
      id: 12,
      content_warnings: "Animal harm\nMedical trauma",
      status: "saved",
      job_id: null,
    });
  });

  it("clears a content warning note when sent null or blank", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 12,
      content_warnings: null,
      status: "saved",
      job_id: null,
    });

    const response = await PUT(makeEvent("12", { content_warnings: "   " }));
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/12/content-warnings",
      {
        method: "PUT",
        body: JSON.stringify({ content_warnings: null }),
      },
    );
    expect(await response.json()).toEqual({
      id: 12,
      content_warnings: null,
      status: "saved",
      job_id: null,
    });
  });

  it("rejects invalid candidate IDs and malformed payloads with HTTP 400", async () => {
    mockedEngine.mockReset();
    const badId = await PUT(makeEvent("abc", { content_warnings: "test" }));
    expect(badId.status).toBe(400);
    expect(await badId.json()).toEqual({
      message: CANDIDATE_ID_VALIDATION_MESSAGE,
    });

    const missingKey = await PUT(makeEvent("12", {}));
    expect(missingKey.status).toBe(400);
    expect(await missingKey.json()).toEqual({
      message: CONTENT_WARNINGS_NOTE_TYPE_VALIDATION_MESSAGE,
    });

    const tooLong = await PUT(
      makeEvent("12", {
        content_warnings: "x".repeat(MAX_CONTENT_WARNINGS_NOTE_LENGTH + 1),
      }),
    );
    expect(tooLong.status).toBe(400);
    expect(await tooLong.json()).toEqual({
      message: CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE,
    });

    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards upstream engine errors with mapped status code", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReset();
    mockedEngineStatus.mockReturnValueOnce(404);
    mockedEngine.mockRejectedValueOnce(new Error("Candidate not found"));

    const response = await PUT(
      makeEvent("999", { content_warnings: "Sensitive theme" }),
    );
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Candidate not found" });
  });
});
