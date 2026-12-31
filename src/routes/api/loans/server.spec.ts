import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { GET } from "./+server";

const mockedEngine = vi.mocked(engine);

function makeEvent(queryString = "") {
  const url = new URL(
    `http://bookward.test/api/loans${queryString ? `?${queryString}` : ""}`,
  );
  return {
    url,
    request: new Request(url.toString()),
  } as unknown as Parameters<typeof GET>[0];
}

describe("lending ledger /api/loans proxy route", () => {
  it("returns 400 for invalid query parameters without calling engine", async () => {
    mockedEngine.mockReset();

    for (const qs of [
      "status=unknown",
      "direction=invalid",
      "overdue_only=maybe",
      `counterparty=${"a".repeat(201)}`,
    ]) {
      const res = await GET(makeEvent(qs));
      expect(res.status, `Expected 400 for ${qs}`).toBe(400);
    }
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards validated parameters and normalizes ledger response", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      items: [
        {
          id: 4,
          candidate_id: 10,
          read_id: null,
          direction: "lent",
          counterparty: "Maya Chen",
          loaned_at: "2026-11-28",
          due_at: "2026-12-26",
          returned_at: null,
          note: "Paperback copy",
          book_title: "Piranesi",
          book_author: "Susanna Clarke",
          book_scope: "shortlist",
          target_view: "saved",
          candidate_status: "saved",
          urgency: "overdue",
          is_active: true,
        },
      ],
      summary: {
        active_lent: 1,
        active_borrowed: 0,
        active_holds: 0,
        active_total: 1,
        overdue: 1,
        due_soon: 0,
        returned: 3,
      },
      counterparties: [
        { counterparty: "Maya Chen", active_count: 1, total_count: 4 },
      ],
      total: 1,
    });

    const res = await GET(
      makeEvent(
        "status=all&direction=lent&counterparty=Maya%20Chen&overdue_only=true",
      ),
    );
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({
      total: 1,
      summary: {
        active_lent: 1,
        active_total: 1,
        overdue: 1,
        returned: 3,
      },
      counterparties: [
        { counterparty: "Maya Chen", active_count: 1, total_count: 4 },
      ],
      items: [
        {
          id: 4,
          book_title: "Piranesi",
          book_scope: "shortlist",
          urgency: "overdue",
        },
      ],
    });
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/loans?status=all&direction=lent&counterparty=Maya+Chen&overdue_only=true",
    );
  });

  it("propagates engine error status", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockRejectedValueOnce(new Error("Engine unavailable"));

    const res = await GET(makeEvent("status=active"));
    expect(res.status).toBe(502);
    expect(await res.json()).toEqual({ message: "Engine unavailable" });
  });
});
