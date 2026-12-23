import { afterEach, describe, expect, it, vi } from "vitest";

const { engineMock } = vi.hoisted(() => ({
  engineMock: vi.fn(),
}));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { PUT } from "./+server";
import { POST as POST_CHECKOUT } from "./checkout/+server";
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

const makeCheckoutEvent = (id: string, body?: unknown) =>
  ({
    params: { id },
    request: new Request(
      `http://bookward.test/api/recommendations/${id}/loan/checkout`,
      {
        method: "POST",
        ...(body !== undefined
          ? {
              headers: { "content-type": "application/json" },
              body: JSON.stringify(body),
            }
          : {}),
      },
    ),
  }) as unknown as Parameters<typeof POST_CHECKOUT>[0];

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

  it("validates and forwards library hold PUT requests", async () => {
    engineMock.mockResolvedValueOnce({
      id: 14,
      active_loan: {
        id: 4,
        candidate_id: 14,
        read_id: null,
        direction: "hold",
        counterparty: "Central Library",
        loaned_at: "2026-12-10",
        due_at: null,
        returned_at: null,
        note: "Libby",
        hold_status: "ready",
        queue_position: 1,
        estimated_wait_days: 0,
        pickup_expires_at: "2026-12-21",
      },
      status: "saved",
      job_id: null,
    });

    const resp = await PUT(
      makePutEvent("14", {
        direction: "hold",
        counterparty: "  Central Library  ",
        loaned_at: "2026-12-10",
        hold_status: "ready",
        queue_position: 1,
        estimated_wait_days: 0,
        pickup_expires_at: "2026-12-21",
        note: "  Libby ",
      }),
    );
    expect(resp.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/recommendations/14/loan", {
      method: "PUT",
      body: JSON.stringify({
        direction: "hold",
        counterparty: "Central Library",
        loaned_at: "2026-12-10",
        due_at: null,
        note: "Libby",
        hold_status: "ready",
        queue_position: 1,
        estimated_wait_days: 0,
        pickup_expires_at: "2026-12-21",
      }),
    });
    const payload = await resp.json();
    expect(payload.active_loan.direction).toBe("hold");
    expect(payload.active_loan.hold_status).toBe("ready");
  });

  it("forwards hold checkout requests with optional body and rejects invalid dates", async () => {
    engineMock.mockResolvedValueOnce({
      id: 14,
      active_loan: {
        id: 4,
        candidate_id: 14,
        read_id: null,
        direction: "borrowed",
        counterparty: "Central Library",
        loaned_at: "2026-12-19",
        due_at: "2027-01-02",
        returned_at: null,
        note: "Picked up",
      },
      status: "saved",
      job_id: null,
    });

    const resp = await POST_CHECKOUT(
      makeCheckoutEvent("14", {
        loaned_at: "2026-12-19",
        due_at: "2027-01-02",
        note: "  Picked up ",
      }),
    );
    expect(resp.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/recommendations/14/loan/checkout",
      {
        method: "POST",
        body: JSON.stringify({
          loaned_at: "2026-12-19",
          due_at: "2027-01-02",
          note: "Picked up",
        }),
      },
    );

    engineMock.mockResolvedValueOnce({
      id: 14,
      active_loan: {
        id: 4,
        candidate_id: 14,
        read_id: null,
        direction: "borrowed",
        counterparty: "Central Library",
        loaned_at: "2026-12-19",
        due_at: null,
        returned_at: null,
        note: null,
      },
      status: "saved",
      job_id: null,
    });
    const emptyResp = await POST_CHECKOUT(makeCheckoutEvent("14"));
    expect(emptyResp.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith(
      "/api/recommendations/14/loan/checkout",
      {
        method: "POST",
      },
    );

    const badResp = await POST_CHECKOUT(
      makeCheckoutEvent("14", { due_at: "invalid-date" }),
    );
    expect(badResp.status).toBe(400);
  });
});
