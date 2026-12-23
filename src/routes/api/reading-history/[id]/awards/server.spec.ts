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

describe("/api/reading-history/[id]/awards proxy", () => {
  it("lists awards for a valid reading history ID", async () => {
    engineMock.mockResolvedValue({
      awards: [
        {
          id: 4,
          candidate_id: null,
          read_id: 9,
          award_name: "Booker Prize",
          award_year: 2023,
          honor_level: "winner",
          category: "",
        },
      ],
    });
    const res = await GET({ params: { id: "9" } } as never);
    expect(res.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/9/awards");
    const body = await res.json();
    expect(body.awards).toHaveLength(1);
    expect(body.awards[0].award_name).toBe("Booker Prize");
  });

  it("rejects invalid reading history IDs before calling engine", async () => {
    const res = await GET({ params: { id: "abc" } } as never);
    expect(res.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("validates payload on POST and forwards valid awards to engine", async () => {
    const badRes = await POST({
      params: { id: "9" },
      request: new Request("http://bookward.test/api/reading-history/9/awards", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          award_name: "Hugo Award",
          award_year: "24",
          honor_level: "winner",
        }),
      }),
    } as never);
    expect(badRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    engineMock.mockResolvedValue({
      award: {
        id: 12,
        candidate_id: null,
        read_id: 9,
        award_name: "Hugo Award",
        award_year: 2024,
        honor_level: "winner",
        category: "Best Novel",
      },
    });
    const okRes = await POST({
      params: { id: "9" },
      request: new Request("http://bookward.test/api/reading-history/9/awards", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          award_name: "Hugo Award",
          award_year: "2024",
          honor_level: "Winner",
          category: "Best Novel",
        }),
      }),
    } as never);
    expect(okRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/9/awards", {
      method: "POST",
      body: JSON.stringify({
        award_name: "Hugo Award",
        award_year: 2024,
        honor_level: "winner",
        category: "Best Novel",
      }),
    });
  });

  it("forwards PUT and DELETE for a specific awardId", async () => {
    engineMock.mockResolvedValueOnce({
      award: {
        id: 12,
        candidate_id: null,
        read_id: 9,
        award_name: "Hugo Award",
        award_year: 2024,
        honor_level: "finalist",
        category: "Best Novel",
      },
    });
    const putRes = await PUT({
      params: { id: "9", awardId: "12" },
      request: new Request(
        "http://bookward.test/api/reading-history/9/awards/12",
        {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            award_name: "Hugo Award",
            award_year: 2024,
            honor_level: "finalist",
            category: "Best Novel",
          }),
        },
      ),
    } as never);
    expect(putRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/9/awards/12", {
      method: "PUT",
      body: JSON.stringify({
        award_name: "Hugo Award",
        award_year: 2024,
        honor_level: "finalist",
        category: "Best Novel",
      }),
    });

    engineMock.mockResolvedValueOnce({ deleted: true, id: 12 });
    const delRes = await DELETE({
      params: { id: "9", awardId: "12" },
    } as never);
    expect(delRes.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/9/awards/12", {
      method: "DELETE",
    });
  });
});
