import { afterEach, describe, expect, it, vi } from "vitest";

const { engineMock, engineStatusMock } = vi.hoisted(() => ({
  engineMock: vi.fn(),
  engineStatusMock: vi.fn((error: unknown) =>
    typeof (error as { status?: unknown })?.status === "number"
      ? (error as { status: number }).status
      : 500,
  ),
}));

vi.mock("#lib/server/engine.js", () => ({
  engine: engineMock,
  engineStatus: engineStatusMock,
}));

import { GET } from "./+server";

afterEach(() => {
  vi.clearAllMocks();
});

describe("/api/books/openlibrary-availability proxy", () => {
  it("returns empty items without calling engine when no ISBNs are provided", async () => {
    const res = await GET({
      url: new URL("http://bookward.test/api/books/openlibrary-availability"),
    } as never);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ items: {}, truncated: false });
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("proxies single and batched ISBN lookups to the engine", async () => {
    engineMock.mockResolvedValueOnce({
      items: {
        "9780143127741": {
          isbn: "9780143127741",
          status: "free_to_read",
          label: "Free to read",
          item_url: "https://openlibrary.org/books/OL1M",
          cached: false,
        },
      },
      truncated: false,
    });
    const singleRes = await GET({
      url: new URL(
        "http://bookward.test/api/books/openlibrary-availability?isbn=9780143127741",
      ),
    } as never);
    expect(singleRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/books/openlibrary-availability?isbn=9780143127741",
    );
    expect(await singleRes.json()).toEqual({
      items: {
        "9780143127741": {
          isbn: "9780143127741",
          status: "free_to_read",
          label: "Free to read",
          item_url: "https://openlibrary.org/books/OL1M",
          cached: false,
        },
      },
      truncated: false,
    });

    engineMock.mockResolvedValueOnce({ items: {}, truncated: true });
    const batchRes = await GET({
      url: new URL(
        "http://bookward.test/api/books/openlibrary-availability?isbns=9780143127741,9780385547345",
      ),
    } as never);
    expect(batchRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/books/openlibrary-availability?isbns=9780143127741%2C9780385547345",
    );
    expect(await batchRes.json()).toEqual({ items: {}, truncated: true });
  });

  it("maps engine errors cleanly", async () => {
    engineMock.mockRejectedValueOnce(
      Object.assign(new Error("Engine unavailable"), { status: 503 }),
    );
    const res = await GET({
      url: new URL(
        "http://bookward.test/api/books/openlibrary-availability?isbn=9780143127741",
      ),
    } as never);
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ message: "Engine unavailable" });
  });
});
