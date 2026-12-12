import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engineWithHeaders: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engineWithHeaders } from "#lib/server/engine.js";
import { GET } from "./+server";

const mockedEngineWithHeaders = vi.mocked(engineWithHeaders);

function makeEvent(urlStr: string) {
  return {
    url: new URL(urlStr),
    locals: {
      user: {
        id: 1,
        username: "reader",
        role: "admin",
        profile_id: 1,
        profile_name: "Primary",
      },
    },
  } as unknown as Parameters<typeof GET>[0];
}

describe("GET /api/recommendations proxy", () => {
  it("rejects mutually exclusive similar_to_read and similar_to_candidate with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&similar_to_read=1&similar_to_candidate=2",
      ),
    );
    expect(response.status).toBe(400);
    const body = await response.json();
    expect(body.message).toBe("Choose a valid recommendation page.");
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("rejects non-positive similarity IDs with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&similar_to_read=0",
      ),
    );
    expect(response.status).toBe(400);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards similar_to_read to engine and returns parsed similar_anchor metadata", async () => {
    mockedEngineWithHeaders.mockReset();
    const anchor = {
      entity_type: "read",
      entity_id: 42,
      title: "Piranesi",
      author: "Susanna Clarke",
      cache_status: "cached",
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [
        {
          id: 10,
          title: "The Starless Sea",
          author: "Erin Morgenstern",
          description: "A subterranean library.",
          cover_url: "",
          source_url: "",
          release_date: "2019-11-05",
          date_kind: "published",
          genres: ["Fantasy"],
          score: 88,
          explanation: ["Cached embedding match"],
          status: "recommended",
          source_name: "Test Source",
        },
      ],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Similar-Anchor": JSON.stringify(anchor),
      }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&similar_to_read=42",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    expect(path).toContain("similar_to_read=42");
    expect(response.headers.get("X-Bookward-Similar-Anchor")).toBe(
      JSON.stringify(anchor),
    );
    const body = await response.json();
    expect(body.items).toHaveLength(1);
    expect(body.similar_anchor).toEqual(anchor);
  });
});
