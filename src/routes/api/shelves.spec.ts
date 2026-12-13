import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as shelvesRoute from "./shelves/+server";

afterEach(() => vi.clearAllMocks());

describe("/api/shelves endpoint", () => {
  it("exposes read-only GET handler and forwards shelf=did-not-finish to the engine", async () => {
    expect("POST" in shelvesRoute).toBe(false);
    expect("PUT" in shelvesRoute).toBe(false);
    expect("DELETE" in shelvesRoute).toBe(false);

    engineMock.mockResolvedValueOnce([
      {
        id: 11,
        shelf: "did-not-finish",
        source: "storygraph_csv",
        source_label: "StoryGraph",
        title: "The Priory of the Orange Tree",
        author: "Samantha Shannon",
        additional_authors: "",
        isbn: "9781635570298",
        openlibrary_work_id: "OL20000001W",
        added_at: "2026-03-14",
        updated_at: "2026-03-14T10:00:00Z",
      },
    ]);

    const response = await shelvesRoute.GET({
      url: new URL("http://bookward.test/api/shelves?shelf=did-not-finish"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(engineMock).toHaveBeenCalledWith("/api/shelves?shelf=did-not-finish");
    expect(await response.json()).toEqual({
      items: [
        expect.objectContaining({
          id: 11,
          shelf: "did-not-finish",
          source: "storygraph_csv",
          source_label: "StoryGraph",
          title: "The Priory of the Orange Tree",
          author: "Samantha Shannon",
        }),
      ],
    });
  });

  it("allows omitting shelf query parameter", async () => {
    engineMock.mockResolvedValueOnce([]);

    const response = await shelvesRoute.GET({
      url: new URL("http://bookward.test/api/shelves"),
    } as never);

    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/shelves");
    expect(await response.json()).toEqual({ items: [] });
  });

  it("rejects invalid shelf filters with 400 without calling the engine", async () => {
    const response = await shelvesRoute.GET({
      url: new URL("http://bookward.test/api/shelves?shelf=favorites"),
    } as never);

    expect(response.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
    expect(await response.json()).toEqual({
      message: "Choose a valid shelf filter.",
    });
  });

  it("propagates upstream engine errors and HTTP statuses", async () => {
    engineMock.mockRejectedValueOnce(new EngineError("Engine unavailable", 503));

    const response = await shelvesRoute.GET({
      url: new URL("http://bookward.test/api/shelves?shelf=did-not-finish"),
    } as never);

    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ message: "Engine unavailable" });
  });
});
