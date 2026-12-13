import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import {
  CANDIDATE_ID_VALIDATION_MESSAGE,
  CANDIDATE_NOTE_LENGTH_VALIDATION_MESSAGE,
  CANDIDATE_NOTE_TYPE_VALIDATION_MESSAGE,
  MAX_CANDIDATE_NOTE_LENGTH,
} from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import { PUT } from "./+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineStatus = vi.mocked(engineStatus);

function makeEvent(id: string, body: string | Record<string, unknown>) {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  return {
    params: { id },
    request: new Request(`http://bookward.test/api/recommendations/${id}/note`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: raw,
    }),
  } as unknown as Parameters<typeof PUT>[0];
}

describe("PUT /api/recommendations/[id]/note proxy", () => {
  it("normalizes and forwards valid note updates to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 12,
      note: "Recommended by Sam\nAutumn read-along",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("12", { note: "  Recommended by Sam\r\nAutumn read-along  " }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/12/note", {
      method: "PUT",
      body: JSON.stringify({ note: "Recommended by Sam\nAutumn read-along" }),
    });
    expect(await response.json()).toEqual({
      id: 12,
      note: "Recommended by Sam\nAutumn read-along",
      status: "saved",
      job_id: null,
    });
  });

  it("treats null as an empty string to clear a note", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 12,
      note: "",
      status: "maybe_later",
      job_id: null,
    });

    const response = await PUT(makeEvent("12", { note: null }));
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/12/note", {
      method: "PUT",
      body: JSON.stringify({ note: "" }),
    });
    expect(await response.json()).toEqual({
      id: 12,
      note: "",
      status: "maybe_later",
      job_id: null,
    });
  });

  it("rejects invalid candidate IDs with HTTP 400", async () => {
    mockedEngine.mockReset();
    for (const badId of ["0", "-3", "abc", "1.5"]) {
      const response = await PUT(makeEvent(badId, { note: "Hello" }));
      expect(response.status).toBe(400);
      expect(await response.json()).toEqual({ message: CANDIDATE_ID_VALIDATION_MESSAGE });
    }
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("rejects malformed JSON, missing note key, non-string values, and overlong notes", async () => {
    mockedEngine.mockReset();

    const malformed = await PUT(makeEvent("12", "{bad json"));
    expect(malformed.status).toBe(400);

    const missingKey = await PUT(makeEvent("12", {}));
    expect(missingKey.status).toBe(400);
    expect(await missingKey.json()).toEqual({
      message: CANDIDATE_NOTE_TYPE_VALIDATION_MESSAGE,
    });

    const nonString = await PUT(makeEvent("12", { note: 42 }));
    expect(nonString.status).toBe(400);
    expect(await nonString.json()).toEqual({
      message: CANDIDATE_NOTE_TYPE_VALIDATION_MESSAGE,
    });

    const tooLong = await PUT(
      makeEvent("12", { note: "x".repeat(MAX_CANDIDATE_NOTE_LENGTH + 1) }),
    );
    expect(tooLong.status).toBe(400);
    expect(await tooLong.json()).toEqual({
      message: CANDIDATE_NOTE_LENGTH_VALIDATION_MESSAGE,
    });

    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards upstream engine errors with mapped status code", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReset();
    mockedEngineStatus.mockReturnValueOnce(404);
    mockedEngine.mockRejectedValueOnce(new Error("Candidate not found"));

    const response = await PUT(makeEvent("999", { note: "Test" }));
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Candidate not found" });
  });
});
