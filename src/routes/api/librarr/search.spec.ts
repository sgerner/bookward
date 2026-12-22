import { afterEach, describe, expect, it, vi } from "vitest";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { GET } from "./search/+server";
import { EngineError, LIBRARR_REQUEST_TIMEOUT_MS } from "../../../lib/server/engine.js";

afterEach(() => vi.clearAllMocks());

describe("librarr search endpoint", () => {
  it("forwards search query, media_type, and Librarr timeout headroom to the engine", async () => {
    engineMock.mockResolvedValue({
      media_type: "ebook",
      results: [{ id: "res-1", title: "Dune" }],
    });

    const url = new URL("http://bookward.test/api/librarr/search?q=Dune&media_type=ebook");
    const response = await GET({ url } as never);

    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/librarr/search?q=Dune&media_type=ebook",
      undefined,
      LIBRARR_REQUEST_TIMEOUT_MS,
    );
    expect(await response.json()).toEqual({
      media_type: "ebook",
      results: [{ id: "res-1", title: "Dune" }],
    });
  });

  it("rejects invalid query or media_type before contacting the engine", async () => {
    const response = await GET({
      url: new URL("http://bookward.test/api/librarr/search?q=a&media_type=ebook"),
    } as never);

    expect(response.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("preserves HTTP 502 Librarr errors from the engine", async () => {
    engineMock.mockRejectedValue(new EngineError("Librarr search failed: timed out", 502));

    const response = await GET({
      url: new URL("http://bookward.test/api/librarr/search?q=Dune&media_type=audiobook"),
    } as never);

    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ message: "Librarr search failed: timed out" });
  });
});
