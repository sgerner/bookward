import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { GET } from "./+server";

const mockedEngine = vi.mocked(engine);

function makeEvent(queryString = "") {
  const url = new URL(
    `http://bookward.test/api/library/search${queryString ? `?${queryString}` : ""}`,
  );
  return {
    url,
    request: new Request(url.toString()),
  } as unknown as Parameters<typeof GET>[0];
}

describe("unified /api/library/search proxy route", () => {
  it("returns 400 for invalid limit or types without calling engine", async () => {
    mockedEngine.mockReset();

    for (const qs of [
      "q=solitude&limit=0",
      "q=solitude&limit=-1",
      "q=solitude&limit=51",
      "q=solitude&limit=abc",
      "q=solitude&types=unknown",
      "q=solitude&types=books,bogus",
      "q=solitude&types=books,",
      `q=${"a".repeat(201)}`,
    ]) {
      const res = await GET(makeEvent(qs));
      expect(res.status, `Expected 400 for ${qs}`).toBe(400);
    }
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards validated parameters and normalizes grouped response", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      query: "solitude",
      min_query_length: 2,
      groups: {
        books: {
          items: [
            {
              kind: "read",
              id: 1,
              title: "Piranesi",
              subtitle: "Susanna Clarke",
              matched_field: "review",
              snippet: "Captures quiet solitude inside the endless House.",
              target: {
                view: "decisions",
                decision_filter: "read",
                read_id: 1,
                open_details: false,
              },
            },
          ],
          total: 1,
        },
        quotes: { items: [], total: 0 },
        notes: { items: [], total: 0 },
        lists: { items: [], total: 0 },
      },
      total: 1,
    });

    const res = await GET(
      makeEvent("q=solitude&types=books,quotes,books&limit=12"),
    );
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({
      query: "solitude",
      total: 1,
      groups: {
        books: { total: 1 },
        quotes: { items: [], total: 0 },
        notes: { items: [], total: 0 },
        lists: { items: [], total: 0 },
      },
    });
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/library/search?q=solitude&types=books%2Cquotes&limit=12",
    );
  });

  it("propagates engine error status", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockRejectedValueOnce(new Error("Engine unavailable"));

    const res = await GET(makeEvent("q=solitude"));
    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({ message: "Engine unavailable" });
  });
});
