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
import { DELETE, PUT } from "./[awardId]/+server";

afterEach(() => {
  vi.clearAllMocks();
});

describe("/api/recommendations/[id]/awards proxy", () => {
  it("lists, creates, updates, and deletes candidate awards", async () => {
    engineMock.mockResolvedValueOnce({ awards: [] });
    const getRes = await GET({ params: { id: "42" } } as never);
    expect(getRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/recommendations/42/awards");

    engineMock.mockResolvedValueOnce({
      award: {
        id: 3,
        candidate_id: 42,
        read_id: null,
        award_name: "Pulitzer Prize",
        award_year: 2025,
        honor_level: "finalist",
        category: "Fiction",
      },
    });
    const postRes = await POST({
      params: { id: "42" },
      request: new Request("http://bookward.test/api/recommendations/42/awards", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          award_name: "Pulitzer Prize",
          award_year: 2025,
          honor_level: "finalist",
          category: "Fiction",
        }),
      }),
    } as never);
    expect(postRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/recommendations/42/awards", {
      method: "POST",
      body: JSON.stringify({
        award_name: "Pulitzer Prize",
        award_year: 2025,
        honor_level: "finalist",
        category: "Fiction",
      }),
    });

    engineMock.mockResolvedValueOnce({
      award: {
        id: 3,
        candidate_id: 42,
        read_id: null,
        award_name: "Pulitzer Prize",
        award_year: 2025,
        honor_level: "winner",
        category: "Fiction",
      },
    });
    const putRes = await PUT({
      params: { id: "42", awardId: "3" },
      request: new Request(
        "http://bookward.test/api/recommendations/42/awards/3",
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            award_name: "Pulitzer Prize",
            award_year: 2025,
            honor_level: "winner",
            category: "Fiction",
          }),
        },
      ),
    } as never);
    expect(putRes.status).toBe(200);

    engineMock.mockResolvedValueOnce({ deleted: true, id: 3 });
    const delRes = await DELETE({
      params: { id: "42", awardId: "3" },
    } as never);
    expect(delRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/recommendations/42/awards/3", {
      method: "DELETE",
    });
  });

  it("rejects invalid candidate or award IDs", async () => {
    const res = await DELETE({
      params: { id: "42", awardId: "0" },
    } as never);
    expect(res.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });
});
