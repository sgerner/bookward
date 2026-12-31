import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import {
  PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
  PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
  MAX_PERSONAL_TAG_LENGTH,
} from "#lib/personal-tags.js";
import { engine } from "#lib/server/engine.js";
import { PATCH, PUT } from "./+server";

const mockedEngine = vi.mocked(engine);

function makeEvent(id: string, body: Record<string, unknown>) {
  return {
    params: { id },
    request: new Request(`http://bookward.test/api/reading-history/${id}`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
  } as unknown as Parameters<typeof PUT>[0];
}

describe("PUT /api/reading-history/[id] proxy tags", () => {
  it("normalizes and forwards tags-only updates with job_id null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      review: "",
      tags: ["book-club", "sci-fi"],
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", { tags: ["  book-club ", "BOOK-CLUB", "sci-fi"] }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({ tags: ["book-club", "sci-fi"] }),
    });
    const body = await response.json();
    expect(body.job_id).toBeNull();
    expect(body.item.tags).toEqual(["book-club", "sci-fi"]);
  });

  it("supports PUT and PATCH for publisher and imprint with trimming, clearing, and length validation", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "The Years",
      author: "Annie Ernaux",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      publisher: "Fitzcarraldo Editions",
      imprint: "Fitzcarraldo Essays",
      job_id: null,
    });

    const patchResp = await PATCH(
      makeEvent("7", {
        publisher: "  Fitzcarraldo   Editions ",
        imprint: " Fitzcarraldo\nEssays ",
      }),
    );
    expect(patchResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({
        publisher: "Fitzcarraldo Editions",
        imprint: "Fitzcarraldo Essays",
      }),
    });
    const patchBody = await patchResp.json();
    expect(patchBody.item.publisher).toBe("Fitzcarraldo Editions");
    expect(patchBody.item.imprint).toBe("Fitzcarraldo Essays");

    const tooLongResp = await PUT(
      makeEvent("7", { imprint: "x".repeat(301) }),
    );
    expect(tooLongResp.status).toBe(400);
  });

  it("rejects invalid tags payloads with HTTP 400", async () => {
    mockedEngine.mockReset();

    const badType = await PUT(makeEvent("7", { tags: "book-club" }));
    expect(badType.status).toBe(400);
    expect(await badType.json()).toEqual({
      message: PERSONAL_TAGS_TYPE_VALIDATION_MESSAGE,
    });

    const tooLong = await PUT(
      makeEvent("7", { tags: ["a".repeat(MAX_PERSONAL_TAG_LENGTH + 1)] }),
    );
    expect(tooLong.status).toBe(400);
    expect(await tooLong.json()).toEqual({
      message: PERSONAL_TAG_LENGTH_VALIDATION_MESSAGE,
    });

    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards shelf_location and acquisition metadata updates with job_id null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      shelf_location: "Study – Top Shelf",
      acquisition_source: "Bookshop.org",
      acquired_at: "2025-12-01",
      purchase_price: "€14.99",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", {
        shelf_location: "  Study – Top Shelf ",
        acquisition_source: " Bookshop.org ",
        acquired_at: "2025-12-01",
        purchase_price: " €14.99 ",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({
        shelf_location: "Study – Top Shelf",
        acquisition_source: "Bookshop.org",
        acquired_at: "2025-12-01",
        purchase_price: "€14.99",
      }),
    });
    const body = await response.json();
    expect(body.job_id).toBeNull();
    expect(body.item.shelf_location).toBe("Study – Top Shelf");
    expect(body.item.acquisition_source).toBe("Bookshop.org");
    expect(body.item.acquired_at).toBe("2025-12-01");
    expect(body.item.purchase_price).toBe("€14.99");
  });

  it("rejects invalid shelf and acquisition metadata payloads with HTTP 400", async () => {
    mockedEngine.mockReset();

    expect(
      (await PUT(makeEvent("7", { shelf_location: "a".repeat(121) }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("7", { acquisition_source: "b".repeat(121) })))
        .status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("7", { acquired_at: "2025-13-01" }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("7", { purchase_price: "9".repeat(41) }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("7", { recommended_by: "r".repeat(121) }))).status,
    ).toBe(400);
    expect((await PUT(makeEvent("7", { recommended_by: 42 }))).status).toBe(
      400,
    );
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("normalizes and forwards recommended_by updates and clears blanks to null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      recommended_by: "Book Club",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", { recommended_by: "  Book\tClub  " }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({ recommended_by: "Book Club" }),
    });
    const body = await response.json();
    expect(body.job_id).toBeNull();
    expect(body.item.recommended_by).toBe("Book Club");

    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      recommended_by: null,
      job_id: null,
    });
    const clearResp = await PUT(makeEvent("7", { recommended_by: "  " }));
    expect(clearResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({ recommended_by: null }),
    });
  });

  it("normalizes and forwards moods and pace updates with job_id null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      moods: ["adventurous", "dark"],
      pace: "medium",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", {
        moods: [" Dark ", "adventurous", "dark"],
        pace: " Medium ",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({
        moods: ["adventurous", "dark"],
        pace: "medium",
      }),
    });
    const body = await response.json();
    expect(body.job_id).toBeNull();
    expect(body.item.moods).toEqual(["adventurous", "dark"]);
    expect(body.item.pace).toBe("medium");
  });

  it("rejects invalid moods and pace payloads with HTTP 400", async () => {
    mockedEngine.mockReset();

    expect((await PUT(makeEvent("7", { moods: "dark" }))).status).toBe(400);
    expect((await PUT(makeEvent("7", { moods: ["unknown-mood"] }))).status).toBe(
      400,
    );
    expect((await PUT(makeEvent("7", { pace: "turbo" }))).status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("normalizes and forwards copy_condition, inventory_status, and last_verified_at with job_id null", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      copy_condition: "worn",
      inventory_status: "missing",
      last_verified_at: "2026-12-22",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", {
        copy_condition: " Worn ",
        inventory_status: "MISSING",
        last_verified_at: "2026-12-22",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({
        copy_condition: "worn",
        inventory_status: "missing",
        last_verified_at: "2026-12-22",
      }),
    });
    const body = await response.json();
    expect(body.job_id).toBeNull();
    expect(body.item.copy_condition).toBe("worn");
    expect(body.item.inventory_status).toBe("missing");
    expect(body.item.last_verified_at).toBe("2026-12-22");
  });

  it("rejects invalid copy_condition, inventory_status, and last_verified_at payloads with HTTP 400", async () => {
    mockedEngine.mockReset();

    expect((await PUT(makeEvent("7", { copy_condition: "mint" }))).status).toBe(
      400,
    );
    expect(
      (await PUT(makeEvent("7", { inventory_status: "checked" }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("7", { last_verified_at: "2026" }))).status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("7", { last_verified_at: "2026-02-29" }))).status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards valid cover_url updates, clears blanks to null, and rejects invalid cover URLs", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      cover_url: "https://covers.openlibrary.org/b/id/7777-L.jpg",
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", {
        cover_url: " https://covers.openlibrary.org/b/id/7777-L.jpg ",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({
        cover_url: "https://covers.openlibrary.org/b/id/7777-L.jpg",
      }),
    });
    const body = await response.json();
    expect(body.item.cover_url).toBe(
      "https://covers.openlibrary.org/b/id/7777-L.jpg",
    );

    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      cover_url: null,
      job_id: null,
    });
    const resetResp = await PUT(makeEvent("7", { cover_url: null }));
    expect(resetResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({ cover_url: null }),
    });

    mockedEngine.mockReset();
    expect(
      (await PUT(makeEvent("7", { cover_url: "http://example.org/cover.jpg" })))
        .status,
    ).toBe(400);
    expect(
      (await PUT(makeEvent("7", { cover_url: "https://localhost/cover.jpg" })))
        .status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards normalized copies and copy_count inside item", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Dune",
      author: "Frank Herbert",
      rating: 5,
      read_at: "2026-01-02",
      source: "manual",
      created_at: "2026-01-02T00:00:00Z",
      shelf_location: "Study Shelf C",
      copies: [
        {
          id: 12,
          candidate_id: null,
          read_id: 7,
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
          note: "  Reader copy  ",
          created_at: "2026-01-02T00:00:00Z",
          updated_at: "2026-01-02T00:00:00Z",
        },
        {
          id: 11,
          candidate_id: null,
          read_id: 7,
          is_primary: true,
          book_format: "Audiobook",
          isbn: " 9780441013593 ",
          shelf_location: "  Study Shelf C  ",
          acquisition_source: "Libro.fm",
          acquired_at: "2024-06-15",
          purchase_price: "$24.00",
          copy_condition: "good",
          inventory_status: "present",
          last_verified_at: "2025-01-05",
          note: "",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-03T00:00:00Z",
        },
      ],
      copy_count: 2,
      job_id: null,
    });

    const response = await PUT(
      makeEvent("7", { shelf_location: "Study Shelf C" }),
    );
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.job_id).toBeNull();
    expect(body.item.copy_count).toBe(2);
    expect(body.item.copies).toHaveLength(2);
    expect(body.item.copies[0]).toMatchObject({
      id: 11,
      is_primary: true,
      book_format: "audiobook",
      isbn: "9780441013593",
      shelf_location: "Study Shelf C",
    });
    expect(body.item.copies[1]).toMatchObject({
      id: 12,
      is_primary: false,
      note: "Reader copy",
    });
  });
});
