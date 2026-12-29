import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { POST } from "./+server";
import { DELETE, PUT } from "./[completionId]/+server";

const mockedEngine = vi.mocked(engine);

function makePostEvent(id: string, body: Record<string, unknown>) {
  return {
    params: { id },
    request: new Request(
      `http://bookward.test/api/reading-history/${id}/completions`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      },
    ),
  } as unknown as Parameters<typeof POST>[0];
}

function makePutEvent(
  id: string,
  completionId: string,
  body: Record<string, unknown>,
) {
  return {
    params: { id, completionId },
    request: new Request(
      `http://bookward.test/api/reading-history/${id}/completions/${completionId}`,
      {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
      },
    ),
  } as unknown as Parameters<typeof PUT>[0];
}

function makeDeleteEvent(id: string, completionId: string) {
  return {
    params: { id, completionId },
    request: new Request(
      `http://bookward.test/api/reading-history/${id}/completions/${completionId}`,
      {
        method: "DELETE",
      },
    ),
  } as unknown as Parameters<typeof DELETE>[0];
}

describe("reading-history completions proxy routes", () => {
  it("POST validates inputs and forwards new readthrough payloads", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      item: {
        id: 7,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 5,
        read_at: "2026-02-14",
        source: "manual",
        created_at: "2026-02-14T00:00:00Z",
        review: "Even better on reread.",
        completions: [
          {
            id: 22,
            read_at: "2026-02-14",
            rating: 5,
            review: "Even better on reread.",
            created_at: "2026-02-14T12:00:00Z",
          },
        ],
      },
      completion: {
        id: 22,
        read_at: "2026-02-14",
        rating: 5,
        review: "Even better on reread.",
        created_at: "2026-02-14T12:00:00Z",
      },
      job_id: "job-123",
    });

    const response = await POST(
      makePostEvent("7", {
        read_at: "2026-02-14",
        rating: 5,
        review: "  Even better on reread. ",
      }),
    );
    expect(response.status).toBe(201);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reading-history/7/completions",
      {
        method: "POST",
        body: JSON.stringify({
          read_at: "2026-02-14",
          rating: 5,
          review: "Even better on reread.",
        }),
      },
    );
    const body = await response.json();
    expect(body.job_id).toBe("job-123");
    expect(body.item.completions).toHaveLength(1);
    expect(body.completion.id).toBe(22);
  });

  it("POST rejects invalid read IDs and invalid ratings with HTTP 400", async () => {
    mockedEngine.mockReset();

    const badId = await POST(makePostEvent("abc", { read_at: "2026-02-14" }));
    expect(badId.status).toBe(400);

    const badRating = await POST(
      makePostEvent("7", { read_at: "2026-02-14", rating: 4.3 }),
    );
    expect(badRating.status).toBe(400);

    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("PUT validates and forwards completion updates", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      item: {
        id: 7,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 4.5,
        read_at: "2024-06-08",
        source: "manual",
        created_at: "2024-06-08T00:00:00Z",
        review: "Updated note",
        completions: [
          {
            id: 11,
            read_at: "2024-06-08",
            rating: 4.5,
            review: "Updated note",
            created_at: "2024-06-08T00:00:00Z",
          },
        ],
      },
      completion: {
        id: 11,
        read_at: "2024-06-08",
        rating: 4.5,
        review: "Updated note",
        created_at: "2024-06-08T00:00:00Z",
      },
      job_id: null,
    });

    const response = await PUT(
      makePutEvent("7", "11", {
        read_at: "2024-06-08",
        rating: 4.5,
        review: "Updated note",
      }),
    );
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reading-history/7/completions/11",
      {
        method: "PUT",
        body: JSON.stringify({
          read_at: "2024-06-08",
          rating: 4.5,
          review: "Updated note",
        }),
      },
    );
  });

  it("PUT rejects empty payloads and invalid completion IDs with HTTP 400", async () => {
    mockedEngine.mockReset();

    const emptyBody = await PUT(makePutEvent("7", "11", {}));
    expect(emptyBody.status).toBe(400);

    const badCompletionId = await PUT(
      makePutEvent("7", "0", { read_at: "2024-06-08" }),
    );
    expect(badCompletionId.status).toBe(400);

    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("DELETE forwards valid deletion requests and rejects invalid IDs", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      item: {
        id: 7,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 4,
        read_at: "2021-10-03",
        source: "manual",
        created_at: "2021-10-03T00:00:00Z",
        review: "First read",
        completions: [
          {
            id: 10,
            read_at: "2021-10-03",
            rating: 4,
            review: "First read",
            created_at: "2021-10-03T00:00:00Z",
          },
        ],
      },
      deleted_id: 11,
      job_id: "job-del",
    });

    const badDelete = await DELETE(makeDeleteEvent("7", "nope"));
    expect(badDelete.status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    const response = await DELETE(makeDeleteEvent("7", "11"));
    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reading-history/7/completions/11",
      {
        method: "DELETE",
      },
    );
    const body = await response.json();
    expect(body.deleted_id).toBe(11);
    expect(body.job_id).toBe("job-del");
  });

  it("POST and PUT validate and forward format, narrator, audio_minutes, and review_dimensions", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      item: {
        id: 7,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 5,
        read_at: "2026-02-14",
        source: "manual",
        created_at: "2026-02-14T00:00:00Z",
        book_format: "audiobook",
        narrator: "Chiwetel Ejiofor",
        audio_minutes: 418,
        review_dimensions: { atmosphere: 5, writing: 4.5 },
        completions: [],
      },
      completion: {
        id: 23,
        read_id: 7,
        read_at: "2026-02-14",
        rating: 5,
        review: "",
        source: "manual",
        created_at: "2026-02-14T12:00:00Z",
        book_format: "audiobook",
        narrator: "Chiwetel Ejiofor",
        audio_minutes: 418,
        review_dimensions: { atmosphere: 5, writing: 4.5 },
      },
      job_id: null,
    });

    const postResp = await POST(
      makePostEvent("7", {
        read_at: "2026-02-14",
        rating: 5,
        book_format: "audiobook",
        narrator: "  Chiwetel Ejiofor ",
        audio_minutes: 418,
        review_dimensions: { atmosphere: 5, writing: 4.5 },
      }),
    );
    expect(postResp.status).toBe(201);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reading-history/7/completions",
      {
        method: "POST",
        body: JSON.stringify({
          read_at: "2026-02-14",
          rating: 5,
          book_format: "audiobook",
          narrator: "Chiwetel Ejiofor",
          audio_minutes: 418,
          review_dimensions: { writing: 4.5, atmosphere: 5 },
        }),
      },
    );

    mockedEngine.mockResolvedValueOnce({
      item: { id: 7, completions: [] },
      completion: { id: 23, book_format: "print", narrator: null, audio_minutes: null, review_dimensions: null },
      job_id: null,
    });

    const putResp = await PUT(
      makePutEvent("7", "23", {
        book_format: "print",
        narrator: null,
        audio_minutes: null,
        review_dimensions: null,
      }),
    );
    expect(putResp.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/reading-history/7/completions/23",
      {
        method: "PUT",
        body: JSON.stringify({
          book_format: "print",
          narrator: null,
          audio_minutes: null,
          review_dimensions: null,
        }),
      },
    );

    const badFormat = await POST(
      makePostEvent("7", { read_at: "2026-02-14", book_format: "vinyl" }),
    );
    expect(badFormat.status).toBe(400);

    const badRubric = await PUT(
      makePutEvent("7", "23", { review_dimensions: { unknown_key: 4 } }),
    );
    expect(badRubric.status).toBe(400);
  });
});
