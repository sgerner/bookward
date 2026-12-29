import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import {
  MAX_PERSONAL_TAG_LENGTH,
  PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
} from "#lib/personal-tags.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import { GET } from "./+server";
import { POST as POST_RENAME } from "./rename/+server";
import { POST as POST_DELETE } from "./delete/+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineStatus = vi.mocked(engineStatus);

function makePostEvent<T>(
  path: string,
  body: string | Record<string, unknown>,
): T {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  return {
    request: new Request(`http://bookward.test${path}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: raw,
    }),
  } as unknown as T;
}

describe("GET /api/tags proxy", () => {
  it("forwards tag summary from the engine and normalizes counts", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      tags: [
        {
          tag: "  sci-fi  ",
          read_count: 18,
          shortlist_count: 4,
          total_count: 22,
          preset_count: 1,
          smart_list_count: 2,
        },
      ],
    });

    const response = await GET({} as Parameters<typeof GET>[0]);
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/tags");
    expect(await response.json()).toEqual({
      tags: [
        {
          tag: "sci-fi",
          read_count: 18,
          shortlist_count: 4,
          total_count: 22,
          preset_count: 1,
          smart_list_count: 2,
        },
      ],
    });
  });

  it("maps upstream errors with engineStatus", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(503);
    mockedEngine.mockRejectedValueOnce(new Error("Engine busy"));

    const response = await GET({} as Parameters<typeof GET>[0]);
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ message: "Engine busy" });
  });
});

describe("POST /api/tags/rename proxy", () => {
  it("normalizes and forwards valid rename/merge payloads", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      from_tag: "sci-fi-favorites",
      to_tag: "sci-fi",
      merged: true,
      updated_reads: 6,
      updated_candidates: 1,
      updated_shortlist: 1,
      updated_presets: 1,
      updated_smart_lists: 2,
      saved_filter_presets: [],
      tags: [
        {
          tag: "sci-fi",
          read_count: 24,
          shortlist_count: 5,
          total_count: 29,
          preset_count: 2,
          smart_list_count: 3,
        },
      ],
    });

    const response = await POST_RENAME(
      makePostEvent("/api/tags/rename", {
        from_tag: "  sci-fi-favorites  ",
        to_tag: "  sci-fi ",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/tags/rename", {
      method: "POST",
      body: JSON.stringify({
        from_tag: "sci-fi-favorites",
        to_tag: "sci-fi",
      }),
    });
    const payload = await response.json();
    expect(payload.merged).toBe(true);
    expect(payload.updated_reads).toBe(6);
    expect(payload.updated_smart_lists).toBe(2);
    expect(payload.tags).toHaveLength(1);
    expect(payload.tags[0].smart_list_count).toBe(3);
  });

  it("rejects malformed JSON, empty tags, overlong tags, and identical tags with HTTP 400", async () => {
    mockedEngine.mockReset();

    expect(
      (await POST_RENAME(makePostEvent("/api/tags/rename", "{bad"))).status,
    ).toBe(400);
    expect(
      (
        await POST_RENAME(
          makePostEvent("/api/tags/rename", { from_tag: "  ", to_tag: "sci-fi" }),
        )
      ).status,
    ).toBe(400);
    expect(
      (
        await POST_RENAME(
          makePostEvent("/api/tags/rename", { from_tag: "sci-fi", to_tag: "" }),
        )
      ).status,
    ).toBe(400);

    const tooLong = await POST_RENAME(
      makePostEvent("/api/tags/rename", {
        from_tag: "sci-fi",
        to_tag: "x".repeat(MAX_PERSONAL_TAG_LENGTH + 1),
      }),
    );
    expect(tooLong.status).toBe(400);
    expect(await tooLong.json()).toEqual({
      message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
    });

    const identical = await POST_RENAME(
      makePostEvent("/api/tags/rename", {
        from_tag: "sci-fi",
        to_tag: "  sci-fi  ",
      }),
    );
    expect(identical.status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });
});

describe("POST /api/tags/delete proxy", () => {
  it("normalizes and forwards valid delete payloads", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      tag: "goodreads-2024",
      updated_reads: 7,
      updated_candidates: 0,
      updated_shortlist: 0,
      updated_presets: 0,
      updated_smart_lists: 1,
      saved_filter_presets: [],
      tags: [],
    });

    const response = await POST_DELETE(
      makePostEvent("/api/tags/delete", { tag: "  goodreads-2024 " }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/tags/delete", {
      method: "POST",
      body: JSON.stringify({ tag: "goodreads-2024" }),
    });
    const payload = await response.json();
    expect(payload.updated_reads).toBe(7);
    expect(payload.updated_smart_lists).toBe(1);
    expect(payload.tags).toEqual([]);
  });

  it("rejects empty and overlong tag names with HTTP 400", async () => {
    mockedEngine.mockReset();
    expect(
      (await POST_DELETE(makePostEvent("/api/tags/delete", { tag: "   " }))).status,
    ).toBe(400);
    const tooLong = await POST_DELETE(
      makePostEvent("/api/tags/delete", {
        tag: "x".repeat(MAX_PERSONAL_TAG_LENGTH + 1),
      }),
    );
    expect(tooLong.status).toBe(400);
    expect(await tooLong.json()).toEqual({
      message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
    });
    expect(mockedEngine).not.toHaveBeenCalled();
  });
});
