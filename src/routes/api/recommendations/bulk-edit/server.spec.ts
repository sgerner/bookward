import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { MAX_BULK_CURATION_IDS } from "#lib/bulk-curation.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import { POST } from "./+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineStatus = vi.mocked(engineStatus);

function makeEvent(body: string | Record<string, unknown>) {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  return {
    request: new Request("http://bookward.test/api/recommendations/bulk-edit", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: raw,
    }),
  } as unknown as Parameters<typeof POST>[0];
}

describe("POST /api/recommendations/bulk-edit proxy", () => {
  it("normalizes and forwards valid bulk tag and removal requests to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      updated: 2,
      skipped: 0,
      capped_count: 0,
      items: [
        {
          id: 11,
          tags: ["summer"],
          previous_tags: [],
          status: "saved",
          previous_status: "saved",
          decision_id: null,
          changed: true,
          capped_tags: [],
        },
        {
          id: 12,
          tags: ["summer"],
          previous_tags: ["old"],
          status: "saved",
          previous_status: "saved",
          decision_id: null,
          changed: true,
          capped_tags: [],
        },
      ],
      decisions: [],
      positions: [],
      job_id: null,
    });

    const response = await POST(
      makeEvent({
        ids: [11, 12, 11],
        add_tags: ["  summer  ", "SUMMER"],
        remove_tags: ["old"],
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/bulk-edit", {
      method: "POST",
      body: JSON.stringify({
        ids: [11, 12],
        add_tags: ["summer"],
        remove_tags: ["old"],
        remove_from_shortlist: false,
      }),
    });
    const json = await response.json();
    expect(json.updated).toBe(2);
    expect(json.job_id).toBeNull();
  });

  it("forwards restore_items for undo restoration", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      updated: 1,
      skipped: 0,
      capped_count: 0,
      items: [
        {
          id: 11,
          tags: ["prior"],
          previous_tags: ["summer"],
          status: "saved",
          previous_status: "saved",
          decision_id: null,
          changed: true,
          capped_tags: [],
        },
      ],
      decisions: [],
      positions: [],
      job_id: null,
    });

    const response = await POST(
      makeEvent({ restore_items: [{ id: 11, tags: ["prior"] }] }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/bulk-edit", {
      method: "POST",
      body: JSON.stringify({ restore_items: [{ id: 11, tags: ["prior"] }] }),
    });
  });

  it("rejects empty IDs, >100 IDs, no-op payloads, and malformed JSON with HTTP 400", async () => {
    mockedEngine.mockReset();
    expect((await POST(makeEvent("{bad"))).status).toBe(400);
    expect((await POST(makeEvent({ ids: [], add_tags: ["a"] }))).status).toBe(400);
    expect(
      (
        await POST(
          makeEvent({
            ids: Array.from({ length: MAX_BULK_CURATION_IDS + 1 }, (_, i) => i + 1),
            add_tags: ["a"],
          }),
        )
      ).status,
    ).toBe(400);
    expect((await POST(makeEvent({ ids: [1] }))).status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("maps upstream engine errors with engineStatus", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(503);
    mockedEngine.mockRejectedValueOnce(new Error("Engine unavailable"));
    const response = await POST(
      makeEvent({ ids: [1], remove_from_shortlist: true }),
    );
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ message: "Engine unavailable" });
  });
});
