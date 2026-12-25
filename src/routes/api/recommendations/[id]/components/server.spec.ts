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

describe("/api/recommendations/[id]/components proxy", () => {
  it("lists components for a valid candidate ID", async () => {
    engineMock.mockResolvedValue({
      components: [
        {
          id: 7,
          candidate_id: 42,
          read_id: null,
          position: 1,
          title: "Exhalation",
          component_type: "story",
          is_read: true,
          completed_at: null,
          rating: 5,
          note: "",
        },
      ],
    });
    const res = await GET({ params: { id: "42" } } as never);
    expect(res.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/recommendations/42/components",
    );
    const body = await res.json();
    expect(body.components).toHaveLength(1);
    expect(body.components[0].title).toBe("Exhalation");
  });

  it("rejects invalid candidate IDs and malformed reorder payloads", async () => {
    const badId = await GET({ params: { id: "nope" } } as never);
    expect(badId.status).toBe(400);

    const badReorder = await PUT_REORDER({
      params: { id: "42" },
      request: new Request(
        "http://bookward.test/api/recommendations/42/components/reorder",
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ordered_ids: [7, 7] }),
        },
      ),
    } as never);
    expect(badReorder.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("forwards POST, PUT, reorder, and DELETE to engine", async () => {
    engineMock.mockResolvedValueOnce({
      component: {
        id: 8,
        candidate_id: 42,
        read_id: null,
        position: 2,
        title: "Anxiety Is the Dizziness of Freedom",
        component_type: "novella",
        is_read: false,
        completed_at: null,
        rating: null,
        note: "",
      },
      components: [],
      job_id: null,
    });

    const postRes = await POST({
      params: { id: "42" },
      request: new Request(
        "http://bookward.test/api/recommendations/42/components",
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            title: "Anxiety Is the Dizziness of Freedom",
            component_type: "novella",
            is_read: false,
          }),
        },
      ),
    } as never);
    expect(postRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/recommendations/42/components",
      {
        method: "POST",
        body: JSON.stringify({
          title: "Anxiety Is the Dizziness of Freedom",
          component_type: "novella",
          is_read: false,
          completed_at: null,
          rating: null,
          note: "",
        }),
      },
    );

    engineMock.mockResolvedValueOnce({ components: [], job_id: null });
    const putRes = await PUT({
      params: { id: "42", componentId: "8" },
      request: new Request(
        "http://bookward.test/api/recommendations/42/components/8",
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            title: "Anxiety Is the Dizziness of Freedom",
            component_type: "novella",
            is_read: true,
            completed_at: "2026-03-01",
            rating: 4.75,
            note: "Compelling.",
          }),
        },
      ),
    } as never);
    expect(putRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/recommendations/42/components/8",
      {
        method: "PUT",
        body: JSON.stringify({
          title: "Anxiety Is the Dizziness of Freedom",
          component_type: "novella",
          is_read: true,
          completed_at: "2026-03-01",
          rating: 4.75,
          note: "Compelling.",
        }),
      },
    );

    engineMock.mockResolvedValueOnce({ components: [], job_id: null });
    const reorderRes = await PUT_REORDER({
      params: { id: "42" },
      request: new Request(
        "http://bookward.test/api/recommendations/42/components/reorder",
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ordered_ids: [8, 7] }),
        },
      ),
    } as never);
    expect(reorderRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/recommendations/42/components/reorder",
      {
        method: "PUT",
        body: JSON.stringify({ ordered_ids: [8, 7] }),
      },
    );

    engineMock.mockResolvedValueOnce({ deleted: true, id: 8, components: [] });
    const delRes = await DELETE({
      params: { id: "42", componentId: "8" },
    } as never);
    expect(delRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/recommendations/42/components/8",
      {
        method: "DELETE",
      },
    );
  });
});
