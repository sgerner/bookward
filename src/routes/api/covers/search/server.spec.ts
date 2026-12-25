import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine, engineStatus } from "#lib/server/engine.js";
import { GET } from "./+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineStatus = vi.mocked(engineStatus);

function makeEvent(query: string) {
  const url = new URL(`http://bookward.test/api/covers/search${query}`);
  return {
    url,
  } as unknown as Parameters<typeof GET>[0];
}

describe("GET /api/covers/search proxy", () => {
  it("forwards search parameters and returns alternate cover results", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      results: [
        {
          cover_url: "https://covers.openlibrary.org/b/id/9001-L.jpg",
          provider: "openlibrary",
          label: "Open Library · 1969",
          title: "The Left Hand of Darkness",
          author: "Ursula K. Le Guin",
          isbn: "9780441478125",
          publish_year: 1969,
        },
      ],
    });

    const response = await GET(
      makeEvent(
        "?title=The+Left+Hand+of+Darkness&author=Ursula+K.+Le+Guin&isbn=9780441478125&limit=8",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/covers/search?title=The+Left+Hand+of+Darkness&author=Ursula+K.+Le+Guin&isbn=9780441478125&limit=8",
    );
    expect(await response.json()).toEqual({
      query: "",
      results: [
        {
          cover_url: "https://covers.openlibrary.org/b/id/9001-L.jpg",
          provider: "openlibrary",
          label: "Open Library · 1969",
          title: "The Left Hand of Darkness",
          author: "Ursula K. Le Guin",
          isbn: "9780441478125",
          publish_year: 1969,
        },
      ],
    });
  });

  it("rejects empty queries with HTTP 400 without calling the engine", async () => {
    mockedEngine.mockReset();

    const response = await GET(makeEvent(""));
    expect(response.status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards upstream engine errors with mapped status", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(503);
    mockedEngine.mockRejectedValueOnce(new Error("Upstream unavailable"));

    const response = await GET(makeEvent("?q=Piranesi"));
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ message: "Upstream unavailable" });
  });
});
