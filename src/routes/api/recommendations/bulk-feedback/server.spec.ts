import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { MAX_BULK_CURATION_IDS } from "#lib/bulk-curation.js";
import { engine } from "#lib/server/engine.js";
import { POST } from "./+server";

const mockedEngine = vi.mocked(engine);

function makeEvent(body: string | Record<string, unknown>) {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  return {
    request: new Request("http://bookward.test/api/recommendations/bulk-feedback", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: raw,
    }),
  } as unknown as Parameters<typeof POST>[0];
}

describe("POST /api/recommendations/bulk-feedback proxy", () => {
  it("forwards maybe_later snooze payloads with defer_until and timezone", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      updated: 2,
      skipped: 0,
      status: "maybe_later",
      ids: [10, 11],
      decisions: [
        { id: 10, decision_id: 101 },
        { id: 11, decision_id: 102 },
      ],
      defer_until: "2027-03-01",
      defer_reason: "date",
    });

    const response = await POST(
      makeEvent({
        ids: [10, 11, 10],
        action: "maybe_later",
        defer_until: "2027-03-01",
        timezone: "UTC",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/bulk-feedback",
      {
        method: "POST",
        body: JSON.stringify({
          ids: [10, 11],
          action: "maybe_later",
          defer_until: "2027-03-01",
          defer_reason: "date",
          timezone: "UTC",
        }),
      },
    );
  });

  it("rejects invalid actions, missing defer_until on snooze, and >100 IDs with HTTP 400", async () => {
    mockedEngine.mockReset();
    expect((await POST(makeEvent({ ids: [1], action: "invalid" }))).status).toBe(400);
    expect((await POST(makeEvent({ ids: [1], action: "maybe_later" }))).status).toBe(400);
    expect(
      (
        await POST(
          makeEvent({
            ids: [1],
            action: "restore",
            defer_until: "2027-03-01",
          }),
        )
      ).status,
    ).toBe(400);
    expect(
      (
        await POST(
          makeEvent({
            ids: Array.from({ length: MAX_BULK_CURATION_IDS + 1 }, (_, i) => i + 1),
            action: "restore",
          }),
        )
      ).status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });
});
