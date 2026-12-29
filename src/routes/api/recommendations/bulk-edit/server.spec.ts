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
  it("normalizes and forwards valid bulk tag, owned, book_format, and list updates", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      updated: 2,
      skipped: 0,
      capped_count: 0,
      list_added_count: 1,
      list_skipped_existing_count: 1,
      list_removed_count: 0,
      items: [
        {
          id: 11,
          status: "saved",
          tags: ["priority"],
          previous_tags: [],
          owned: true,
          previous_owned: false,
          book_format: "audiobook",
          previous_book_format: null,
          added_to_list_id: 7,
          removed_from_list_id: null,
          changed: true,
          capped_tags: [],
        },
        {
          id: 12,
          status: "saved",
          tags: ["priority"],
          previous_tags: ["old"],
          owned: true,
          previous_owned: true,
          book_format: "audiobook",
          previous_book_format: "print",
          added_to_list_id: null,
          removed_from_list_id: null,
          changed: true,
          capped_tags: [],
        },
      ],
      job_id: null,
    });

    const response = await POST(
      makeEvent({
        ids: [11, 12, 11],
        add_tags: ["  priority  ", "PRIORITY"],
        remove_tags: ["old"],
        owned: true,
        book_format: "AUDIOBOOK",
        add_to_list_id: 7,
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/bulk-edit", {
      method: "POST",
      body: JSON.stringify({
        ids: [11, 12],
        add_tags: ["priority"],
        remove_tags: ["old"],
        owned: true,
        book_format: "audiobook",
        add_to_list_id: 7,
      }),
    });
    const json = await response.json();
    expect(json.updated).toBe(2);
    expect(json.list_added_count).toBe(1);
    expect(json.job_id).toBeNull();
  });

  it("forwards restore_items payloads for atomic undo", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      updated: 1,
      skipped: 0,
      capped_count: 0,
      list_added_count: 0,
      list_skipped_existing_count: 0,
      list_removed_count: 1,
      items: [
        {
          id: 11,
          status: "saved",
          tags: [],
          previous_tags: ["priority"],
          owned: false,
          previous_owned: true,
          book_format: null,
          previous_book_format: "audiobook",
          added_to_list_id: null,
          removed_from_list_id: 7,
          changed: true,
          capped_tags: [],
        },
      ],
      job_id: null,
    });

    const response = await POST(
      makeEvent({
        restore_items: [
          {
            id: 11,
            tags: [],
            owned: false,
            book_format: null,
            remove_from_list_id: 7,
          },
        ],
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/bulk-edit", {
      method: "POST",
      body: JSON.stringify({
        restore_items: [
          {
            id: 11,
            tags: [],
            owned: false,
            book_format: null,
            remove_from_list_id: 7,
          },
        ],
      }),
    });
  });

  it("rejects invalid JSON, invalid IDs, >100 IDs, empty mutations, and invalid fields with HTTP 400", async () => {
    mockedEngine.mockReset();
    expect((await POST(makeEvent("{bad"))).status).toBe(400);
    expect((await POST(makeEvent({ ids: [], add_tags: ["a"] }))).status).toBe(400);
    expect((await POST(makeEvent({ ids: [0, -2], add_tags: ["a"] }))).status).toBe(400);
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
    expect((await POST(makeEvent({ ids: [1], owned: "yes" }))).status).toBe(400);
    expect((await POST(makeEvent({ ids: [1], book_format: "vinyl" }))).status).toBe(400);
    expect((await POST(makeEvent({ ids: [1], add_to_list_id: 0 }))).status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("maps upstream engine errors with engineStatus", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(404);
    mockedEngine.mockRejectedValueOnce(new Error("Custom list not found."));
    const response = await POST(
      makeEvent({ ids: [1], add_to_list_id: 999 }),
    );
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Custom list not found." });
  });
});
