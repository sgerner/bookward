import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { CANDIDATE_ID_VALIDATION_MESSAGE } from "#lib/reading-history-reviews.js";
import { engine, engineStatus } from "#lib/server/engine.js";
import { PATCH, PUT } from "./+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineStatus = vi.mocked(engineStatus);

function makeEvent(id: string, body: string | Record<string, unknown>) {
  const raw = typeof body === "string" ? body : JSON.stringify(body);
  return {
    params: { id },
    request: new Request(
      `http://bookward.test/api/recommendations/${id}/metadata`,
      {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: raw,
      },
    ),
  } as unknown as Parameters<typeof PUT>[0];
}

describe("PUT /api/recommendations/[id]/metadata proxy", () => {
  it("forwards valid owned and book_format updates to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "print",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", { owned: true, book_format: "Print" }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/14/metadata", {
      method: "PUT",
      body: JSON.stringify({ owned: true, book_format: "print" }),
    });
    expect(await response.json()).toEqual({
      id: 14,
      owned: true,
      book_format: "print",
      audio_minutes: null,
      narrator: null,
      translator: null,
      original_language: null,
      country: null,
      publisher: null,
      imprint: null,
      shelf_location: null,
      acquisition_source: null,
      acquired_at: null,
      purchase_price: null,
      copy_condition: null,
      inventory_status: null,
      last_verified_at: null,
      recommended_by: null,
      moods: [],
      pace: null,
      copies: [],
      copy_count: 0,
      status: "saved",
      job_id: null,
    });

    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: null,
      narrator: "Moira Quirk",
      translator: "Ken Liu",
      status: "saved",
      job_id: null,
    });
    const clearResp = await PUT(
      makeEvent("14", {
        book_format: null,
        narrator: "  Moira   Quirk ",
        translator: "Ken Liu",
      }),
    );
    expect(clearResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          book_format: null,
          narrator: "Moira Quirk",
          translator: "Ken Liu",
        }),
      },
    );
    expect(await clearResp.json()).toEqual({
      id: 14,
      owned: true,
      book_format: null,
      audio_minutes: null,
      narrator: "Moira Quirk",
      translator: "Ken Liu",
      original_language: null,
      country: null,
      publisher: null,
      imprint: null,
      shelf_location: null,
      acquisition_source: null,
      acquired_at: null,
      purchase_price: null,
      copy_condition: null,
      inventory_status: null,
      last_verified_at: null,
      recommended_by: null,
      moods: [],
      pace: null,
      copies: [],
      copy_count: 0,
      status: "saved",
      job_id: null,
    });
  });

  it("supports PUT and PATCH for publisher and imprint with trimming, clearing, and length validation", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: false,
      book_format: null,
      publisher: "Fitzcarraldo Editions",
      imprint: "Fitzcarraldo Essays",
      status: "saved",
      job_id: null,
    });

    const patchResp = await PATCH(
      makeEvent("14", {
        publisher: "  Fitzcarraldo   Editions ",
        imprint: " Fitzcarraldo\nEssays ",
      }),
    );
    expect(patchResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          publisher: "Fitzcarraldo Editions",
          imprint: "Fitzcarraldo Essays",
        }),
      },
    );
    const patchBody = await patchResp.json();
    expect(patchBody.publisher).toBe("Fitzcarraldo Editions");
    expect(patchBody.imprint).toBe("Fitzcarraldo Essays");

    const invalidResp = await PUT(
      makeEvent("14", { publisher: "x".repeat(301) }),
    );
    expect(invalidResp.status).toBe(400);
  });

  it("forwards shelf_location and acquisition metadata updates and clears blanks to null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "print",
      shelf_location: "Living Room – Shelf B",
      acquisition_source: "Powell's",
      acquired_at: "2025-11",
      purchase_price: "$18.50",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", {
        shelf_location: "  Living Room – Shelf B  ",
        acquisition_source: " Powell's ",
        acquired_at: "2025-11",
        purchase_price: " $18.50 ",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          shelf_location: "Living Room – Shelf B",
          acquisition_source: "Powell's",
          acquired_at: "2025-11",
          purchase_price: "$18.50",
        }),
      },
    );
    expect(await response.json()).toEqual({
      id: 14,
      owned: true,
      book_format: "print",
      audio_minutes: null,
      narrator: null,
      translator: null,
      original_language: null,
      country: null,
      publisher: null,
      imprint: null,
      shelf_location: "Living Room – Shelf B",
      acquisition_source: "Powell's",
      acquired_at: "2025-11",
      purchase_price: "$18.50",
      copy_condition: null,
      inventory_status: null,
      last_verified_at: null,
      recommended_by: null,
      moods: [],
      pace: null,
      copies: [],
      copy_count: 0,
      status: "saved",
      job_id: null,
    });

    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "print",
      shelf_location: null,
      acquisition_source: null,
      acquired_at: null,
      purchase_price: null,
      status: "saved",
      job_id: null,
    });
    const clearResp = await PUT(
      makeEvent("14", {
        shelf_location: "   ",
        acquisition_source: null,
        acquired_at: "",
        purchase_price: null,
      }),
    );
    expect(clearResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          shelf_location: null,
          acquisition_source: null,
          acquired_at: null,
          purchase_price: null,
        }),
      },
    );
  });

  it("rejects invalid candidate IDs and invalid payloads with HTTP 400", async () => {
    mockedEngine.mockReset();
    const badIdResp = await PUT(makeEvent("0", { owned: true }));
    expect(badIdResp.status).toBe(400);
    expect(await badIdResp.json()).toEqual({
      message: CANDIDATE_ID_VALIDATION_MESSAGE,
    });

    expect((await PUT(makeEvent("14", "{bad json"))).status).toBe(400);
    expect((await PUT(makeEvent("14", {}))).status).toBe(400);
    expect((await PUT(makeEvent("14", { owned: "yes" }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { book_format: "scroll" }))).status).toBe(
      400,
    );
    expect(
      (await PUT(makeEvent("14", { shelf_location: "x".repeat(121) }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("14", { acquisition_source: 42 }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("14", { acquired_at: "2025-02-30" }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("14", { acquired_at: "Nov 2025" }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("14", { purchase_price: "$".repeat(41) }))).status,
    ).toBe(400);
    expect((await PUT(makeEvent("14", { narrator: 123 }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { translator: true }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { audio_minutes: 0 }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { audio_minutes: -15 }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { audio_minutes: true }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { audio_minutes: 12.5 }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { audio_minutes: "120" }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { audio_minutes: 60001 }))).status).toBe(400);
    expect(
      (await PUT(makeEvent("14", { recommended_by: "r".repeat(121) }))).status,
    ).toBe(400);
    expect((await PUT(makeEvent("14", { recommended_by: 99 }))).status).toBe(
      400,
    );
    expect((await PUT(makeEvent("14", { pace: "warp" }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { moods: ["dark", "invalid"] }))).status).toBe(
      400,
    );
    expect((await PUT(makeEvent("14", { moods: "dark" }))).status).toBe(400);
    expect((await PUT(makeEvent("14", { copy_condition: "mint" }))).status).toBe(
      400,
    );
    expect(
      (await PUT(makeEvent("14", { inventory_status: "lost" }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("14", { last_verified_at: "2026-04" }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("14", { last_verified_at: "2026-02-30" }))).status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards copy_condition, inventory_status, and last_verified_at updates and clears to null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "print",
      copy_condition: "fine",
      inventory_status: "present",
      last_verified_at: "2026-12-22",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", {
        copy_condition: " Fine ",
        inventory_status: "PRESENT",
        last_verified_at: "2026-12-22",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          copy_condition: "fine",
          inventory_status: "present",
          last_verified_at: "2026-12-22",
        }),
      },
    );
    expect(await response.json()).toMatchObject({
      id: 14,
      copy_condition: "fine",
      inventory_status: "present",
      last_verified_at: "2026-12-22",
      job_id: null,
    });

    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "print",
      copy_condition: null,
      inventory_status: null,
      last_verified_at: null,
      status: "saved",
      job_id: null,
    });
    const clearResp = await PUT(
      makeEvent("14", {
        copy_condition: "",
        inventory_status: null,
        last_verified_at: null,
      }),
    );
    expect(clearResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          copy_condition: null,
          inventory_status: null,
          last_verified_at: null,
        }),
      },
    );
  });

  it("forwards valid audio_minutes updates and null clears to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "audiobook",
      audio_minutes: 750,
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", { book_format: "audiobook", audio_minutes: 750 }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/recommendations/14/metadata", {
      method: "PUT",
      body: JSON.stringify({ book_format: "audiobook", audio_minutes: 750 }),
    });
    expect(await response.json()).toMatchObject({
      id: 14,
      book_format: "audiobook",
      audio_minutes: 750,
    });

    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "audiobook",
      audio_minutes: null,
      status: "saved",
      job_id: null,
    });
    const clearResp = await PUT(makeEvent("14", { audio_minutes: null }));
    expect(clearResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({ audio_minutes: null }),
      },
    );
    expect(await clearResp.json()).toMatchObject({
      id: 14,
      audio_minutes: null,
    });
  });

  it("normalizes and forwards recommended_by updates and clears blanks to null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: false,
      book_format: null,
      recommended_by: "Alice Smith",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", { recommended_by: "  Alice\n  Smith  " }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({ recommended_by: "Alice Smith" }),
      },
    );
    const body = await response.json();
    expect(body.recommended_by).toBe("Alice Smith");

    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: false,
      book_format: null,
      recommended_by: null,
      status: "saved",
      job_id: null,
    });
    const clearResp = await PUT(makeEvent("14", { recommended_by: "   " }));
    expect(clearResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({ recommended_by: null }),
      },
    );
    expect(await clearResp.json()).toMatchObject({
      id: 14,
      recommended_by: null,
    });
  });

  it("forwards normalized moods and pace updates to the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: false,
      book_format: null,
      moods: ["dark", "mysterious"],
      pace: "slow",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", {
        moods: ["Mysterious", "dark", "mysterious"],
        pace: "Slow",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          moods: ["dark", "mysterious"],
          pace: "slow",
        }),
      },
    );
    expect(await response.json()).toMatchObject({
      id: 14,
      moods: ["dark", "mysterious"],
      pace: "slow",
      job_id: null,
    });
  });

  it("forwards valid cover_url updates, clears blanks to null, and rejects invalid cover URLs", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: false,
      book_format: null,
      cover_url: "https://covers.openlibrary.org/b/id/4242-L.jpg",
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", {
        cover_url: "  https://covers.openlibrary.org/b/id/4242-L.jpg  ",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({
          cover_url: "https://covers.openlibrary.org/b/id/4242-L.jpg",
        }),
      },
    );
    expect(await response.json()).toMatchObject({
      id: 14,
      cover_url: "https://covers.openlibrary.org/b/id/4242-L.jpg",
    });

    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: false,
      book_format: null,
      cover_url: null,
      status: "saved",
      job_id: null,
    });
    const resetResp = await PUT(makeEvent("14", { cover_url: "" }));
    expect(resetResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/recommendations/14/metadata",
      {
        method: "PUT",
        body: JSON.stringify({ cover_url: null }),
      },
    );

    mockedEngine.mockReset();
    expect(
      (await PUT(makeEvent("14", { cover_url: "http://example.org/a.jpg" })))
        .status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("14", { cover_url: "https://127.0.0.1/a.jpg" })))
        .status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards normalized copies and copy_count returned by the engine", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 14,
      owned: true,
      book_format: "print",
      shelf_location: "Hallway Bookcase",
      copies: [
        {
          id: 22,
          candidate_id: 14,
          read_id: null,
          is_primary: false,
          book_format: "ebook",
          isbn: null,
          shelf_location: null,
          acquisition_source: "Kobo",
          acquired_at: null,
          purchase_price: null,
          copy_condition: null,
          inventory_status: null,
          last_verified_at: null,
          note: "  Travel copy  ",
          created_at: "2026-01-02T00:00:00Z",
          updated_at: "2026-01-02T00:00:00Z",
        },
        {
          id: 21,
          candidate_id: 14,
          read_id: null,
          is_primary: true,
          book_format: "Print",
          isbn: " 9781635575637 ",
          shelf_location: "  Hallway Bookcase  ",
          acquisition_source: "Local Shop",
          acquired_at: "2025-02-01",
          purchase_price: "$18.00",
          copy_condition: "fine",
          inventory_status: "present",
          last_verified_at: "2025-02-10",
          note: "",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-03T00:00:00Z",
        },
      ],
      copy_count: 2,
      status: "saved",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("14", { shelf_location: "Hallway Bookcase" }),
    );
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.copy_count).toBe(2);
    expect(body.copies).toHaveLength(2);
    expect(body.copies[0]).toMatchObject({
      id: 21,
      is_primary: true,
      book_format: "print",
      isbn: "9781635575637",
      shelf_location: "Hallway Bookcase",
    });
    expect(body.copies[1]).toMatchObject({
      id: 22,
      is_primary: false,
      note: "Travel copy",
    });
  });

  it("forwards upstream engine errors with mapped status code", async () => {
    mockedEngine.mockReset();
    mockedEngineStatus.mockReturnValueOnce(404);
    mockedEngine.mockRejectedValueOnce(new Error("Candidate not found"));

    const response = await PUT(makeEvent("999", { owned: true }));
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Candidate not found" });
  });
});
