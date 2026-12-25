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

import { GET, POST } from "./+server";
import { DELETE, PUT } from "./[componentId]/+server";
import { PUT as PUT_REORDER } from "./reorder/+server";

afterEach(() => {
  vi.clearAllMocks();
});

describe("/api/reading-history/[id]/components proxy", () => {
  it("lists components for a valid reading history ID", async () => {
    engineMock.mockResolvedValue({
      components: [
        {
          id: 4,
          candidate_id: null,
          read_id: 9,
          position: 1,
          title: "Story of Your Life",
          component_type: "novella",
          is_read: true,
          completed_at: "2026-01-12",
          rating: 5,
          note: "Brilliant.",
        },
      ],
    });
    const res = await GET({ params: { id: "9" } } as never);
    expect(res.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/9/components",
    );
    const body = await res.json();
    expect(body.components).toHaveLength(1);
    expect(body.components[0].title).toBe("Story of Your Life");
  });

  it("rejects invalid reading history IDs before calling engine", async () => {
    const res = await GET({ params: { id: "abc" } } as never);
    expect(res.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("validates payload on POST and forwards valid components to engine", async () => {
    const badRes = await POST({
      params: { id: "9" },
      request: new Request(
        "http://bookward.test/api/reading-history/9/components",
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            title: "   ",
            component_type: "story",
          }),
        },
      ),
    } as never);
    expect(badRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    engineMock.mockResolvedValue({
      component: {
        id: 12,
        candidate_id: null,
        read_id: 9,
        position: 2,
        title: "Tower of Babylon",
        component_type: "story",
        is_read: true,
        completed_at: "2026-02-01",
        rating: 4.5,
        note: "Great opener",
      },
      components: [],
      job_id: null,
    });
    const okRes = await POST({
      params: { id: "9" },
      request: new Request(
        "http://bookward.test/api/reading-history/9/components",
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            title: "  Tower of Babylon ",
            component_type: "Story",
            is_read: true,
            completed_at: "2026-02-01",
            rating: "4.5",
            note: " Great opener ",
          }),
        },
      ),
    } as never);
    expect(okRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/9/components",
      {
        method: "POST",
        body: JSON.stringify({
          title: "Tower of Babylon",
          component_type: "story",
          is_read: true,
          completed_at: "2026-02-01",
          rating: 4.5,
          note: "Great opener",
        }),
      },
    );
  });

  it("forwards PUT, DELETE, and reorder for components", async () => {
    engineMock.mockResolvedValueOnce({
      component: {
        id: 12,
        candidate_id: null,
        read_id: 9,
        position: 1,
        title: "Tower of Babylon",
        component_type: "story",
        is_read: false,
        completed_at: null,
        rating: null,
        note: "",
      },
      components: [],
      job_id: null,
    });
    const putRes = await PUT({
      params: { id: "9", componentId: "12" },
      request: new Request(
        "http://bookward.test/api/reading-history/9/components/12",
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            title: "Tower of Babylon",
            component_type: "story",
            is_read: false,
            completed_at: null,
            rating: null,
            note: "",
          }),
        },
      ),
    } as never);
    expect(putRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/9/components/12",
      {
        method: "PUT",
        body: JSON.stringify({
          title: "Tower of Babylon",
          component_type: "story",
          is_read: false,
          completed_at: null,
          rating: null,
          note: "",
        }),
      },
    );

    engineMock.mockResolvedValueOnce({ components: [], job_id: null });
    const reorderRes = await PUT_REORDER({
      params: { id: "9" },
      request: new Request(
        "http://bookward.test/api/reading-history/9/components/reorder",
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ordered_ids: [12, 4] }),
        },
      ),
    } as never);
    expect(reorderRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/9/components/reorder",
      {
        method: "PUT",
        body: JSON.stringify({ ordered_ids: [12, 4] }),
      },
    );

    engineMock.mockResolvedValueOnce({ deleted: true, id: 12, components: [] });
    const delRes = await DELETE({
      params: { id: "9", componentId: "12" },
    } as never);
    expect(delRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/9/components/12",
      {
        method: "DELETE",
      },
    );
  });
});
