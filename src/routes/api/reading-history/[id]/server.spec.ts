import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import {
  PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
  PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
  MAX_PERSONAL_TAG_LENGTH,
} from "#lib/personal-tags.js";
import { engine } from "#lib/server/engine.js";
import { PUT } from "./+server";

const mockedEngine = vi.mocked(engine);

function makeEvent(id: string, body: Record<string, unknown>) {
  return {
    params: { id },
    request: new Request(`http://bookward.test/api/reading-history/${id}`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
  } as unknown as Parameters<typeof PUT>[0];
}

describe("PUT /api/reading-history/[id] proxy tags", () => {
  it("normalizes and forwards tags-only updates with job_id null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      review: "",
      tags: ["book-club", "sci-fi"],
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", { tags: ["  book-club ", "BOOK-CLUB", "sci-fi"] }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({ tags: ["book-club", "sci-fi"] }),
    });
    const body = await response.json();
    expect(body.job_id).toBeNull();
    expect(body.item.tags).toEqual(["book-club", "sci-fi"]);
  });

  it("rejects invalid tags payloads with HTTP 400", async () => {
    mockedEngine.mockReset();

    const badType = await PUT(makeEvent("7", { tags: "book-club" }));
    expect(badType.status).toBe(400);
    expect(await badType.json()).toEqual({
      message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
    });

    const tooLong = await PUT(
      makeEvent("7", { tags: ["a".repeat(MAX_PERSONAL_TAG_LENGTH + 1)] }),
    );
    expect(tooLong.status).toBe(400);
    expect(await tooLong.json()).toEqual({
      message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
    });

    expect(mockedEngine).not.toHaveBeenCalled();
  });
});
