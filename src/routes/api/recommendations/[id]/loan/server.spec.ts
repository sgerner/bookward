import { afterEach, describe, expect, it, vi } from "vitest";

const { engineMock } = vi.hoisted(() => ({
  engineMock: vi.fn(),
}));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { PUT } from "./+server";
import { POST as POST_RETURN } from "./return/+server";

afterEach(() => vi.clearAllMocks());

const makePutEvent = (id: string, body: unknown) =>
  ({
    params: { id },
    request: new Request(`http://bookward.test/api/recommendations/${id}/loan`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
  }) as unknown as Parameters<typeof PUT>[0];

const makeReturnEvent = (id: string) =>
  ({
    params: { id },
    request: new Request(
      `http://bookward.test/api/recommendations/${id}/loan/return`,
      { method: "POST" },
    ),
  }) as unknown as Parameters<typeof POST_RETURN>[0];

describe("recommendations/[id]/loan API routes", () => {
  it("forwards valid active loan updates to the engine", async () => {
    engineMock.mockResolvedValueOnce({
      id: 14,
      active_loan: {
        id: 3,
        candidate_id: 14,
        read_id: null,
        direction: "borrowed",
        counterparty: "Central Library",
        loaned_at: "2026-12-10",
        due_at: "2026-12-24",
        returned_at: null,
        note: "Libby",
      },
      status: "saved",
      job_id: null,
    });

    const resp = await PUT(
      makePutEvent("14", {
        direction: "Borrowed",
        counterparty: "  Central Library  ",
        loaned_at: "2026-12-10",
        due_at: "2026-12-24",
        note: "  Libby ",
      }),
    );
    expect(resp.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/recommendations/14/loan", {
      method: "PUT",
      body: JSON.stringify({
        direction: "borrowed",
        counterparty: "Central Library",
        loaned_at: "2026-12-10",
        due_at: "2026-12-24",
        note: "Libby",
      }),
    });
    const payload = await resp.json();
    expect(payload.active_loan.counterparty).toBe("Central Library");
    expect(payload.job_id).toBeNull();
  });

  it("rejects invalid loan payloads with 400 before calling engine", async () => {
    const resp = await PUT(
      makePutEvent("14", {
        direction: "borrowed",
        counterparty: "   ",
      }),
    );
    expect(resp.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("forwards mark-returned requests to the engine", async () => {
    engineMock.mockResolvedValueOnce({
      id: 14,
      active_loan: null,
      returned_loan: {
        id: 3,
        candidate_id: 14,
        read_id: null,
        direction: "borrowed",
        counterparty: "Central Library",
        loaned_at: "2026-12-10",
        due_at: "2026-12-24",
        returned_at: "2026-12-18",
        note: "Libby",
      },
      status: "saved",
      job_id: null,
    });

    const resp = await POST_RETURN(makeReturnEvent("14"));
    expect(resp.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/recommendations/14/loan/return",
      { method: "POST" },
    );
    const payload = await resp.json();
    expect(payload.active_loan).toBeNull();
    expect(payload.returned_loan.returned_at).toBe("2026-12-18");
  });
});
