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
    request: new Request("http://bookward.test/api/reading-history/bulk-edit", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: raw,
    }),
  } as unknown as Parameters<typeof POST>[0];
}

describe("POST /api/reading-history/bulk-edit proxy", () => {
  it("normalizes and forwards valid bulk tag and exclusion updates to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      updated: 2,
      skipped: 0,
      capped_count: 0,
      exclusion_changed_count: 2,
      items: [
        {
          id: 41,
          tags: ["technical"],
          previous_tags: [],
          exclude_from_recommendations: true,
          previous_excluded: false,
          source: "manual",
          changed: true,
          capped_tags: [],
        },
        {
          id: 42,
          tags: ["technical"],
          previous_tags: ["old"],
          exclude_from_recommendations: true,
          previous_excluded: false,
          source: "manual",
          changed: true,
          capped_tags: [],
        },
      ],
      job_id: "score-1",
    });

    const response = await POST(
      makeEvent({
        ids: [41, 42, 41],
        add_tags: ["  technical  ", "TECHNICAL"],
        remove_tags: ["old"],
        exclude_from_recommendations: true,
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/bulk-edit", {
      method: "POST",
      body: JSON.stringify({
        ids: [41, 42],
        add_tags: ["technical"],
        remove_tags: ["old"],
        exclude_from_recommendations: true,
      }),
    });
    const json = await response.json();
    expect(json.updated).toBe(2);
    expect(json.job_id).toBe("score-1");
  });

  it("rejects invalid payloads, >100 IDs, and non-boolean exclusion with HTTP 400", async () => {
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
    expect(
      (
        await POST(
          makeEvent({
            ids: [1],
            exclude_from_recommendations: "yes",
          }),
        )
      ).status,
    ).toBe(400);
    expect((await POST(makeEvent({ ids: [1] }))).status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("maps upstream engine errors with engineStatus", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(500);
    mockedEngine.mockRejectedValueOnce(new Error("Database error"));
    const response = await POST(
      makeEvent({ ids: [1], exclude_from_recommendations: true }),
    );
    expect(response.status).toBe(500);
    expect(await response.json()).toEqual({ message: "Database error" });
  });
});
