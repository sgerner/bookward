import { beforeEach, describe, expect, it, vi } from "vitest";

const { mockedEngine, mockedEngineStatus } = vi.hoisted(() => ({
  mockedEngine: vi.fn(),
  mockedEngineStatus: vi.fn(() => 502),
}));

vi.mock("#lib/server/engine.js", () => ({
  engine: mockedEngine,
  engineStatus: mockedEngineStatus,
}));

import { GET } from "./+server.js";

function makeEvent(queryString = "") {
  const url = new URL(
    `http://bookward.test/api/reads/anniversaries${queryString ? `?${queryString}` : ""}`,
  );
  return { url } as Parameters<typeof GET>[0];
}

describe("GET /api/reads/anniversaries", () => {
  beforeEach(() => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockClear();
  });

  it("forwards validated date and window parameters and projects items", async () => {
    mockedEngine.mockResolvedValueOnce({
      reference_date: "2026-06-15",
      window: "day",
      count: 1,
      items: [
        {
          completion_id: 12,
          read_id: 42,
          title: "Piranesi",
          author: "Susanna Clarke",
          read_at: "2023-06-15",
          anniversary_date: "2026-06-15",
          day_offset: 0,
          years_ago: 3,
          rating: 5,
          review_excerpt: "Labyrinthine and serene.",
        },
      ],
    });

    const response = await GET(makeEvent("date=2026-06-15&window=day"));
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reads/anniversaries?date=2026-06-15&window=day",
    );
    const body = await response.json();
    expect(body).toEqual({
      reference_date: "2026-06-15",
      window: "day",
      count: 1,
      items: [
        {
          completion_id: 12,
          read_id: 42,
          title: "Piranesi",
          author: "Susanna Clarke",
          read_at: "2023-06-15",
          anniversary_date: "2026-06-15",
          day_offset: 0,
          years_ago: 3,
          rating: 5,
          review_excerpt: "Labyrinthine and serene.",
        },
      ],
    });
  });

  it("rejects invalid date and window query parameters with 400", async () => {
    const badDate = await GET(makeEvent("date=2026-6-5"));
    expect(badDate.status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    const badWindow = await GET(makeEvent("window=month"));
    expect(badWindow.status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });
});
