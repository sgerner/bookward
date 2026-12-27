import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { POST as commitPost } from "./+server";
import { POST as previewPost } from "./preview/+server";

const mockedEngine = vi.mocked(engine);

function makeUploadEvent<T = Parameters<typeof previewPost>[0]>(
  urlStr: string,
  file?: File | null,
): T {
  const formData = new FormData();
  if (file) {
    formData.set("file", file, file.name);
  }
  const request = {
    signal: new AbortController().signal,
    formData: async () => formData,
  } as unknown as Request;
  return {
    url: new URL(urlStr),
    request,
  } as unknown as T;
}

describe("/api/quotes/import proxy routes", () => {
  it("rejects missing, empty, and oversized files before calling the engine", async () => {
    mockedEngine.mockReset();

    const missing = await previewPost(
      makeUploadEvent("http://bookward.test/api/quotes/import/preview"),
    );
    expect(missing.status).toBe(400);

    const empty = await commitPost(
      makeUploadEvent<Parameters<typeof commitPost>[0]>(
        "http://bookward.test/api/quotes/import",
        new File([], "empty.txt", { type: "text/plain" }),
      ),
    );
    expect(empty.status).toBe(400);

    const oversizedFile = new File(["x"], "huge.txt", { type: "text/plain" });
    Object.defineProperty(oversizedFile, "size", { value: 10_000_001 });
    const oversized = await previewPost(
      makeUploadEvent(
        "http://bookward.test/api/quotes/import/preview",
        oversizedFile,
      ),
    );
    expect(oversized.status).toBe(413);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("forwards valid uploads to engine preview and commit routes", async () => {
    mockedEngine.mockReset();

    const sampleFile = new File(
      ["Piranesi (Susanna Clarke)\n- Your Highlight on page 19\n\nQuote\n=========="],
      "My Clippings.txt",
      { type: "text/plain" },
    );

    mockedEngine.mockResolvedValueOnce({
      source: "kindle_clippings",
      total_entries: 1,
      matched_books: 1,
      ready_to_import: 1,
      duplicates: 0,
      notes_merged: 0,
      skipped_bookmarks: 0,
      skipped_invalid: 0,
      unmatched_quotes: 0,
      unmatched_books: [],
      truncated_unmatched_books: 0,
      items: [],
      truncated_items: 0,
    });

    const previewRes = await previewPost(
      makeUploadEvent(
        "http://bookward.test/api/quotes/import/preview",
        sampleFile,
      ),
    );
    expect(previewRes.status).toBe(200);
    expect(await previewRes.json()).toMatchObject({
      source: "kindle_clippings",
      ready_to_import: 1,
    });
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/quotes/import/preview",
      expect.objectContaining({ method: "POST", body: expect.any(FormData) }),
      120_000,
    );

    mockedEngine.mockResolvedValueOnce({
      source: "kindle_clippings",
      total_entries: 1,
      matched_books: 1,
      imported: 1,
      notes_merged: 0,
      duplicates: 0,
      skipped_bookmarks: 0,
      skipped_invalid: 0,
      unmatched_quotes: 0,
      unmatched_books: [],
      truncated_unmatched_books: 0,
      updated_read_ids: [1],
    });

    const commitRes = await commitPost(
      makeUploadEvent<Parameters<typeof commitPost>[0]>(
        "http://bookward.test/api/quotes/import",
        sampleFile,
      ),
    );
    expect(commitRes.status).toBe(200);
    expect(await commitRes.json()).toMatchObject({
      imported: 1,
      updated_read_ids: [1],
    });
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/quotes/import",
      expect.objectContaining({ method: "POST", body: expect.any(FormData) }),
      120_000,
    );
  });

  it("forwards Kobo SQLite and JSON uploads to engine preview and commit routes", async () => {
    mockedEngine.mockReset();

    const sqliteHeader = new TextEncoder().encode("SQLite format 3\0");
    const koboFile = new File([sqliteHeader], "KoboReader.sqlite", {
      type: "application/x-sqlite3",
    });

    mockedEngine.mockResolvedValueOnce({
      source: "kobo_sqlite",
      total_entries: 1,
      matched_books: 1,
      ready_to_import: 1,
      duplicates: 0,
      notes_merged: 0,
      skipped_bookmarks: 0,
      skipped_invalid: 0,
      unmatched_quotes: 0,
      unmatched_books: [],
      truncated_unmatched_books: 0,
      items: [
        {
          read_id: 1,
          book_title: "Piranesi",
          book_author: "Susanna Clarke",
          quote_text: "The tides rose.",
          location_type: "chapter",
          location_value: "Hall 1",
          note: "",
          tags: ["wonder"],
          action: "import",
        },
      ],
      truncated_items: 0,
    });

    const previewRes = await previewPost(
      makeUploadEvent(
        "http://bookward.test/api/quotes/import/preview",
        koboFile,
      ),
    );
    expect(previewRes.status).toBe(200);
    expect(await previewRes.json()).toMatchObject({
      source: "kobo_sqlite",
      ready_to_import: 1,
    });
  });
});
