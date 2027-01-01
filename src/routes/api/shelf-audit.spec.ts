import { beforeEach, describe, expect, it, vi } from "vitest";

const engineMock = vi.fn();

vi.mock("#lib/server/engine.js", () => ({
  engine: (...args: unknown[]) => engineMock(...args),
  engineStatus: (error: unknown) =>
    error && typeof error === "object" && "status" in error
      ? Number((error as { status: number }).status)
      : 500,
}));

import { GET as getCatalog } from "./shelf-audit/catalog/+server.js";
import { POST as postReconcile } from "./shelf-audit/reconcile/+server.js";

describe("/api/shelf-audit proxy routes", () => {
  beforeEach(() => {
    engineMock.mockReset();
  });

  it("validates shelf_path and forwards GET /api/shelf-audit/catalog", async () => {
    const emptyRes = await getCatalog({
      url: new URL("http://localhost/api/shelf-audit/catalog?shelf_path=%20"),
    } as never);
    expect(emptyRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    engineMock.mockResolvedValue({
      shelf_path: "Living Room > Shelf 1",
      expected_copies: [],
      other_copies: [],
    });

    const okRes = await getCatalog({
      url: new URL(
        "http://localhost/api/shelf-audit/catalog?shelf_path=Living%20Room%3EShelf%201",
      ),
    } as never);
    expect(okRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/shelf-audit/catalog?shelf_path=Living%20Room%20%3E%20Shelf%201",
      { method: "GET" },
    );
  });

  it("validates payload and forwards POST /api/shelf-audit/reconcile", async () => {
    const makeReq = (body: unknown) =>
      new Request("http://localhost/api/shelf-audit/reconcile", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      });

    const badStatus = await postReconcile({
      request: makeReq({
        shelf_path: "Living Room > Shelf 1",
        verified_at: "2026-12-31",
        items: [
          {
            target_type: "read",
            target_id: 1,
            copy_id: null,
            inventory_status: "invalid",
            move_to_shelf: false,
          },
        ],
      }),
    } as never);
    expect(badStatus.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    engineMock.mockResolvedValue({
      shelf_path: "Living Room > Shelf 1",
      verified_at: "2026-12-31",
      verified_count: 1,
      moved_count: 0,
      missing_count: 0,
      total_updated: 1,
      updated_reads: [],
      updated_candidates: [],
    });

    const okRes = await postReconcile({
      request: makeReq({
        shelf_path: "Living Room>Shelf 1",
        verified_at: "2026-12-31",
        items: [
          {
            target_type: "read",
            target_id: 1,
            copy_id: null,
            inventory_status: "present",
            move_to_shelf: false,
          },
        ],
      }),
    } as never);
    expect(okRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/shelf-audit/reconcile", {
      method: "POST",
      body: JSON.stringify({
        shelf_path: "Living Room > Shelf 1",
        verified_at: "2026-12-31",
        items: [
          {
            target_type: "read",
            target_id: 1,
            copy_id: null,
            inventory_status: "present",
            move_to_shelf: false,
          },
        ],
      }),
    });
  });
});
