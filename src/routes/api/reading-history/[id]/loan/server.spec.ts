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
    request: new Request(`http://bookward.test/api/reading-history/${id}/loan`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
  }) as unknown as Parameters<typeof PUT>[0];

const makeReturnEvent = (id: string) =>
  ({
    params: { id },
    request: new Request(
      `http://bookward.test/api/reading-history/${id}/loan/return`,
      { method: "POST" },
    ),
  }) as unknown as Parameters<typeof POST_RETURN>[0];

describe("reading-history/[id]/loan API routes", () => {
  it("forwards valid active loan updates to the engine", async () => {
    engineMock.mockResolvedValueOnce({
      id: 42,
      active_loan: {
        id: 9,
        candidate_id: null,
        read_id: 42,
        direction: "lent",
        counterparty: "Alex",
        loaned_at: "2026-12-11",
        due_at: "2026-12-25",
        returned_at: null,
        note: "Paperback",
      },
      job_id: null,
    });

    const resp = await PUT(
      makePutEvent("42", {
        direction: "lent",
        counterparty: "Alex",
        loaned_at: "2026-12-11",
        due_at: "2026-12-25",
        note: "Paperback",
      }),
    );
    expect(resp.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/42/loan", {
      method: "PUT",
      body: JSON.stringify({
        direction: "lent",
        counterparty: "Alex",
        loaned_at: "2026-12-11",
        due_at: "2026-12-25",
        note: "Paperback",
      }),
    });
    const payload = await resp.json();
    expect(payload.active_loan.direction).toBe("lent");
    expect(payload.active_loan.counterparty).toBe("Alex");
  });

  it("forwards mark-returned requests to the engine", async () => {
    engineMock.mockResolvedValueOnce({
      id: 42,
      active_loan: null,
      returned_loan: {
        id: 9,
        candidate_id: null,
        read_id: 42,
        direction: "lent",
        counterparty: "Alex",
        loaned_at: "2026-12-11",
        due_at: "2026-12-25",
        returned_at: "2026-12-18",
        note: "Paperback",
      },
      job_id: null,
    });

    const resp = await POST_RETURN(makeReturnEvent("42"));
    expect(resp.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/reading-history/42/loan/return",
      { method: "POST" },
    );
    const payload = await resp.json();
    expect(payload.active_loan).toBeNull();
    expect(payload.returned_loan.returned_at).toBe("2026-12-18");
  });
});
