import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as collectionRoute from "./reading-history/+server";
import { DELETE, PUT } from "./reading-history/[id]/+server";

afterEach(() => vi.clearAllMocks());

describe("reading-history endpoints", () => {
  it("loads reading history items via GET on /api/reading-history and exposes no collection write route", async () => {
    expect("PUT" in collectionRoute).toBe(false);

    engineMock.mockResolvedValue([
      {
        id: 3,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        rating: null,
        read_at: "2026-10-01",
        source: "manual",
        created_at: "2026-10-01T12:00:00Z",
        rank_score: 88.2,
        algorithm_score: null,
        algorithm_explanation: [],
        metadata_confidence: null,
      },
    ]);

    const response = await collectionRoute.GET({} as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history");
    expect(await response.json()).toEqual({
      items: [
        expect.objectContaining({
          id: 3,
          title: "The Left Hand of Darkness",
          rating: null,
        }),
      ],
    });
  });

  it("updates and clears ratings via PUT on /api/reading-history/[id]", async () => {
    engineMock.mockResolvedValueOnce({
      id: 3,
      title: "The Left Hand of Darkness",
      author: "Ursula K. Le Guin",
      rating: 5,
      read_at: "2026-10-01",
      source: "manual",
      created_at: "2026-10-01T12:00:00Z",
      job_id: "job-score-1",
    });

    const putResponse = await PUT({
      params: { id: "3" },
      request: new Request("http://bookward.test/api/reading-history/3", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: 5 }),
      }),
    } as never);

    expect(putResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/3", {
      method: "PUT",
      body: JSON.stringify({ rating: 5 }),
    });
    expect(await putResponse.json()).toEqual({
      item: {
        id: 3,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-10-01",
        source: "manual",
        created_at: "2026-10-01T12:00:00Z",
      },
      job_id: "job-score-1",
    });

    engineMock.mockResolvedValueOnce({
      id: 3,
      title: "The Left Hand of Darkness",
      author: "Ursula K. Le Guin",
      rating: null,
      read_at: "2026-10-01",
      source: "manual",
      created_at: "2026-10-01T12:00:00Z",
      job_id: "job-score-1",
    });

    const clearResponse = await PUT({
      params: { id: "3" },
      request: new Request("http://bookward.test/api/reading-history/3", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: null }),
      }),
    } as never);

    expect(clearResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/3", {
      method: "PUT",
      body: JSON.stringify({ rating: null }),
    });
    expect(await clearResponse.json()).toEqual({
      item: expect.objectContaining({ id: 3, rating: null }),
      job_id: "job-score-1",
    });
  });

  it("coerces valid digit strings and rejects invalid IDs, missing rating keys, empty strings, or out-of-range ratings with 400", async () => {
    engineMock.mockResolvedValue({
      id: 12,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 4,
      read_at: null,
      source: "goodreads_csv",
      created_at: "2026-09-10T00:00:00Z",
      job_id: "job-score-2",
    });

    const response = await PUT({
      params: { id: "12" },
      request: new Request("http://bookward.test/api/reading-history/12", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: "4" }),
      }),
    } as never);

    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/12", {
      method: "PUT",
      body: JSON.stringify({ rating: 4 }),
    });

    for (const badBody of [
      {},
      { rating: "" },
      { rating: "   " },
      { rating: 0 },
      { rating: 0.1 },
      { rating: 3.3 },
      { rating: 5.25 },
      { rating: 6 },
      { rating: true },
      { rating: "five" },
    ]) {
      const badRatingResponse = await PUT({
        params: { id: "12" },
        request: new Request("http://bookward.test/api/reading-history/12", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(badBody),
        }),
      } as never);
      expect(badRatingResponse.status).toBe(400);
    }

    for (const badId of ["0", "-3", "abc"]) {
      const badIdResponse = await PUT({
        params: { id: badId },
        request: new Request(`http://bookward.test/api/reading-history/${badId}`, {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ rating: 3 }),
        }),
      } as never);
      expect(badIdResponse.status).toBe(400);
    }

    expect(engineMock).toHaveBeenCalledTimes(1);
  });

  it("accepts quarter-star 0.25-increment ratings via PUT on /api/reading-history/[id]", async () => {
    engineMock.mockResolvedValueOnce({
      id: 12,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 3.75,
      read_at: null,
      source: "storygraph_csv",
      created_at: "2026-09-10T00:00:00Z",
      job_id: "job-score-3",
    });

    const quarterStarResponse = await PUT({
      params: { id: "12" },
      request: new Request("http://bookward.test/api/reading-history/12", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: 3.75 }),
      }),
    } as never);

    expect(quarterStarResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/12", {
      method: "PUT",
      body: JSON.stringify({ rating: 3.75 }),
    });
    expect(await quarterStarResponse.json()).toEqual({
      item: expect.objectContaining({ id: 12, rating: 3.75 }),
      job_id: "job-score-3",
    });
  });

  it("forwards upstream engine errors and statuses for client rollback", async () => {
    engineMock.mockRejectedValue(new EngineError("Read entry not found", 404));

    const response = await PUT({
      params: { id: "999" },
      request: new Request("http://bookward.test/api/reading-history/999", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: 5 }),
      }),
    } as never);

    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Read entry not found" });
  });

  it("updates and clears completion dates via PUT on /api/reading-history/[id] and rejects blank or future dates", async () => {
    engineMock.mockResolvedValueOnce({
      id: 15,
      title: "Station Eleven",
      author: "Emily St. John Mandel",
      rating: 4,
      read_at: "2025-11-04",
      source: "manual",
      created_at: "2025-11-04T00:00:00Z",
      job_id: "job-score-3",
    });

    const updateDateResponse = await PUT({
      params: { id: "15" },
      request: new Request("http://bookward.test/api/reading-history/15", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ read_at: "2025-11-04" }),
      }),
    } as never);

    expect(updateDateResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/15", {
      method: "PUT",
      body: JSON.stringify({ read_at: "2025-11-04" }),
    });
    expect(await updateDateResponse.json()).toEqual({
      item: expect.objectContaining({ id: 15, read_at: "2025-11-04", source: "manual" }),
      job_id: "job-score-3",
    });

    engineMock.mockResolvedValueOnce({
      id: 15,
      title: "Station Eleven",
      author: "Emily St. John Mandel",
      rating: 4,
      read_at: "2024-06",
      source: "manual",
      created_at: "2025-11-04T00:00:00Z",
      job_id: "job-score-3a",
    });
    const partialDateResponse = await PUT({
      params: { id: "15" },
      request: new Request("http://bookward.test/api/reading-history/15", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ read_at: "2024/06", timezone: "UTC" }),
      }),
    } as never);

    expect(partialDateResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/15", {
      method: "PUT",
      body: JSON.stringify({ read_at: "2024-06", timezone: "UTC" }),
    });
    expect(await partialDateResponse.json()).toEqual({
      item: expect.objectContaining({ id: 15, read_at: "2024-06" }),
      job_id: "job-score-3a",
    });

    engineMock.mockResolvedValueOnce({
      id: 15,
      title: "Station Eleven",
      author: "Emily St. John Mandel",
      rating: 4,
      read_at: null,
      source: "manual_history",
      created_at: "2025-11-04T00:00:00Z",
      job_id: "job-score-4",
    });

    const clearDateResponse = await PUT({
      params: { id: "15" },
      request: new Request("http://bookward.test/api/reading-history/15", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ read_at: null }),
      }),
    } as never);

    expect(clearDateResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/15", {
      method: "PUT",
      body: JSON.stringify({ read_at: null }),
    });
    expect(await clearDateResponse.json()).toEqual({
      item: expect.objectContaining({ id: 15, read_at: null, source: "manual_history" }),
      job_id: "job-score-4",
    });

    for (const badDateBody of [
      { read_at: "" },
      { read_at: "   " },
      { read_at: "not-a-date" },
      { read_at: "2025-02-30" },
      { read_at: "2099-01-01" },
      { read_at: "9999-12" },
      { read_at: 12345 },
    ]) {
      const badDateResponse = await PUT({
        params: { id: "15" },
        request: new Request("http://bookward.test/api/reading-history/15", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(badDateBody),
        }),
      } as never);
      expect(badDateResponse.status).toBe(400);
    }

    expect(engineMock).toHaveBeenCalledTimes(3);
  });

  it("deletes a single read entry via DELETE on /api/reading-history/[id] with default, body, or query target_status", async () => {
    expect("DELETE" in collectionRoute).toBe(false);

    engineMock.mockResolvedValueOnce({
      deleted_id: 21,
      id: 21,
      target_status: "discover",
      updated_candidate_ids: [101],
      restored_candidates: [{ id: 101, status: "recommended" }],
      still_suppressed_by_other_read: false,
      job_id: "job-score-del-1",
    });

    const defaultDelete = await DELETE({
      params: { id: "21" },
      request: new Request("http://bookward.test/api/reading-history/21", {
        method: "DELETE",
      }),
      url: new URL("http://bookward.test/api/reading-history/21"),
    } as never);

    expect(defaultDelete.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/21", {
      method: "DELETE",
      body: JSON.stringify({ target_status: "discover" }),
    });
    expect(await defaultDelete.json()).toEqual({
      deleted_id: 21,
      id: 21,
      target_status: "discover",
      updated_candidate_ids: [101],
      restored_candidates: [{ id: 101, status: "recommended" }],
      still_suppressed_by_other_read: false,
      job_id: "job-score-del-1",
    });

    engineMock.mockResolvedValueOnce({
      deleted_id: 22,
      id: 22,
      target_status: "shortlist",
      updated_candidate_ids: [102],
      restored_candidates: [{ id: 102, status: "saved" }],
      still_suppressed_by_other_read: false,
      job_id: "job-score-del-2",
    });

    const shortlistDelete = await DELETE({
      params: { id: "22" },
      request: new Request("http://bookward.test/api/reading-history/22", {
        method: "DELETE",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ target_status: "shortlist" }),
      }),
      url: new URL("http://bookward.test/api/reading-history/22"),
    } as never);

    expect(shortlistDelete.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/22", {
      method: "DELETE",
      body: JSON.stringify({ target_status: "shortlist" }),
    });
    expect(await shortlistDelete.json()).toEqual(
      expect.objectContaining({
        deleted_id: 22,
        target_status: "shortlist",
        restored_candidates: [{ id: 102, status: "saved" }],
      }),
    );

    engineMock.mockResolvedValueOnce({
      deleted_id: 23,
      id: 23,
      target_status: "shortlist",
      updated_candidate_ids: [],
      restored_candidates: [],
      still_suppressed_by_other_read: true,
      job_id: "job-score-del-3",
    });

    const queryDelete = await DELETE({
      params: { id: "23" },
      request: new Request(
        "http://bookward.test/api/reading-history/23?target_status=shortlist",
        { method: "DELETE" },
      ),
      url: new URL(
        "http://bookward.test/api/reading-history/23?target_status=shortlist",
      ),
    } as never);

    expect(queryDelete.status).toBe(200);
    expect(await queryDelete.json()).toEqual(
      expect.objectContaining({
        deleted_id: 23,
        still_suppressed_by_other_read: true,
      }),
    );
  });

  it("validates DELETE IDs, target_status inputs, and 404 upstream errors on /api/reading-history/[id]", async () => {
    for (const badId of ["0", "-7", "abc", "4.5"]) {
      const res = await DELETE({
        params: { id: badId },
        request: new Request(`http://bookward.test/api/reading-history/${badId}`, {
          method: "DELETE",
        }),
        url: new URL(`http://bookward.test/api/reading-history/${badId}`),
      } as never);
      expect(res.status).toBe(400);
    }

    for (const badBody of [
      "not-json",
      JSON.stringify(["discover"]),
      JSON.stringify({ target_status: "read" }),
      JSON.stringify({ target_status: "" }),
      JSON.stringify({ target_status: null }),
    ]) {
      const res = await DELETE({
        params: { id: "10" },
        request: new Request("http://bookward.test/api/reading-history/10", {
          method: "DELETE",
          headers: { "content-type": "application/json" },
          body: badBody,
        }),
        url: new URL("http://bookward.test/api/reading-history/10"),
      } as never);
      expect(res.status).toBe(400);
    }

    const conflictRes = await DELETE({
      params: { id: "10" },
      request: new Request(
        "http://bookward.test/api/reading-history/10?target_status=discover",
        {
          method: "DELETE",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ target_status: "shortlist" }),
        },
      ),
      url: new URL(
        "http://bookward.test/api/reading-history/10?target_status=discover",
      ),
    } as never);
    expect(conflictRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    engineMock.mockRejectedValueOnce(new EngineError("Read entry not found", 404));
    const missingRes = await DELETE({
      params: { id: "404" },
      request: new Request("http://bookward.test/api/reading-history/404", {
        method: "DELETE",
      }),
      url: new URL("http://bookward.test/api/reading-history/404"),
    } as never);
    expect(missingRes.status).toBe(404);
    expect(await missingRes.json()).toEqual({ message: "Read entry not found" });
  });
});
