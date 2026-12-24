import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { GET, POST } from "./+server";
import { DELETE, PUT } from "./[quoteId]/+server";

const mockedEngine = vi.mocked(engine);

function makeGetEvent(id: string) {
  return {
    params: { id },
    request: new Request(`http://bookward.test/api/reading-history/${id}/quotes`),
  } as unknown as Parameters<typeof GET>[0];
}

function makePostEvent(id: string, body: Record<string, unknown>) {
  return {
    params: { id },
    request: new Request(
      `http://bookward.test/api/reading-history/${id}/quotes`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      },
    ),
  } as unknown as Parameters<typeof POST>[0];
}

function makePutEvent(
  id: string,
  quoteId: string,
  body: Record<string, unknown>,
) {
  return {
    params: { id, quoteId },
    request: new Request(
      `http://bookward.test/api/reading-history/${id}/quotes/${quoteId}`,
      {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      },
    ),
  } as unknown as Parameters<typeof PUT>[0];
}

function makeDeleteEvent(id: string, quoteId: string) {
  return {
    params: { id, quoteId },
    request: new Request(
      `http://bookward.test/api/reading-history/${id}/quotes/${quoteId}`,
      { method: "DELETE" },
    ),
  } as unknown as Parameters<typeof DELETE>[0];
}

describe("reading-history quotes proxy routes", () => {
  it("GET forwards quote list requests and rejects invalid read IDs", async () => {
    mockedEngine.mockReset();
    const badRes = await GET(makeGetEvent("abc"));
    expect(badRes.status).toBe(400);

    mockedEngine.mockResolvedValueOnce({
      quotes: [
        {
          id: 10,
          read_id: 7,
          quote_text: "A saved passage.",
          location_type: "page",
          location_value: "12",
          note: "",
          created_at: "2026-04-01 12:00:00",
          updated_at: "2026-04-01 12:00:00",
        },
      ],
      quote_count: 1,
    });
    const okRes = await GET(makeGetEvent("7"));
    expect(okRes.status).toBe(200);
    expect(await okRes.json()).toMatchObject({ quote_count: 1 });
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7/quotes");
  });

  it("POST validates quote payloads and forwards normalized values", async () => {
    mockedEngine.mockReset();
    const emptyRes = await POST(makePostEvent("7", { quote_text: "   " }));
    expect(emptyRes.status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    const badLocRes = await POST(
      makePostEvent("7", {
        quote_text: "Valid text",
        location_type: "page",
        location_value: "not-a-page",
      }),
    );
    expect(badLocRes.status).toBe(400);

    mockedEngine.mockResolvedValueOnce({
      quote: {
        id: 11,
        read_id: 7,
        quote_text: "Light is the left hand of darkness.",
        location_type: "page",
        location_value: "233",
        note: "Key line",
        tags: ["craft", "light"],
        created_at: "2026-04-01 12:00:00",
        updated_at: "2026-04-01 12:00:00",
      },
      quotes: [],
      quote_count: 1,
    });
    const badTagsRes = await POST(
      makePostEvent("7", {
        quote_text: "Valid text",
        tags: ["a".repeat(45)],
      }),
    );
    expect(badTagsRes.status).toBe(400);

    const okRes = await POST(
      makePostEvent("7", {
        quote_text: "  Light is the left hand of darkness. ",
        location_type: "page",
        location_value: "233",
        note: "Key line",
        tags: [" Craft ", "LIGHT", "craft"],
      }),
    );
    expect(okRes.status).toBe(201);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reading-history/7/quotes",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          quote_text: "Light is the left hand of darkness.",
          location_type: "page",
          location_value: "233",
          note: "Key line",
          tags: ["craft", "light"],
        }),
      }),
    );
  });

  it("PUT and DELETE validate IDs and payloads and forward mutations", async () => {
    mockedEngine.mockReset();
    const emptyPut = await PUT(makePutEvent("7", "11", {}));
    expect(emptyPut.status).toBe(400);

    const badPutTags = await PUT(makePutEvent("7", "11", { tags: "not-an-array" }));
    expect(badPutTags.status).toBe(400);

    mockedEngine.mockResolvedValueOnce({
      quote: {
        id: 11,
        read_id: 7,
        quote_text: "Updated passage",
        location_type: null,
        location_value: null,
        note: "",
        tags: ["memory"],
        created_at: "2026-04-01 12:00:00",
        updated_at: "2026-04-02 12:00:00",
      },
      quotes: [],
      quote_count: 1,
    });
    const putRes = await PUT(
      makePutEvent("7", "11", {
        quote_text: "Updated passage",
        location_type: null,
        location_value: null,
        note: "",
        tags: ["Memory", " memory "],
      }),
    );
    expect(putRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reading-history/7/quotes/11",
      expect.objectContaining({
        method: "PUT",
      }),
    );
    const putBody = JSON.parse(
      String((mockedEngine.mock.calls[0]?.[1] as { body?: string })?.body ?? "{}"),
    );
    expect(putBody).toEqual({
      quote_text: "Updated passage",
      location_type: null,
      location_value: null,
      note: "",
      tags: ["memory"],
    });

    mockedEngine.mockResolvedValueOnce({
      deleted_id: 11,
      quotes: [],
      quote_count: 0,
    });
    const delRes = await DELETE(makeDeleteEvent("7", "11"));
    expect(delRes.status).toBe(200);
    expect(await delRes.json()).toEqual({
      deleted_id: 11,
      quotes: [],
      quote_count: 0,
    });
  });
});
