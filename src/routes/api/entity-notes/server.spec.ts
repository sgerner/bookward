import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { DELETE, GET, PUT } from "./+server";

const mockedEngine = vi.mocked(engine);

describe("/api/entity-notes proxy route", () => {
  beforeEach(() => {
    mockedEngine.mockReset();
  });

  it("proxies GET /api/entity-notes with optional entity_type and entity_key", async () => {
    mockedEngine.mockResolvedValueOnce({
      notes: [
        {
          entity_type: "author",
          entity_key: "tamsyn muir",
          display_name: "Tamsyn Muir",
          note: "Read in order",
          updated_at: "2026-12-23 12:00:00",
        },
      ],
      total: 1,
    });

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/entity-notes?entity_type=author&entity_key=tamsyn%20muir",
      ),
    } as Parameters<typeof GET>[0]);

    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/entity-notes?entity_type=author&entity_key=tamsyn+muir",
    );
  });

  it("rejects invalid entity_type on GET and PUT", async () => {
    const getRes = await GET({
      url: new URL("http://bookward.test/api/entity-notes?entity_type=publisher"),
    } as Parameters<typeof GET>[0]);
    expect(getRes.status).toBe(400);

    const putRes = await PUT({
      request: new Request("http://bookward.test/api/entity-notes", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          entity_type: "publisher",
          entity_key: "tor",
          note: "Great SFF",
        }),
      }),
    } as Parameters<typeof PUT>[0]);
    expect(putRes.status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();
  });

  it("validates and forwards PUT /api/entity-notes", async () => {
    mockedEngine.mockResolvedValueOnce({
      entity_type: "series",
      entity_key: "locked tomb",
      display_name: "The Locked Tomb",
      note: "Reread Harrow first",
      updated_at: "2026-12-23 12:00:00",
    });

    const response = await PUT({
      request: new Request("http://bookward.test/api/entity-notes", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          entity_type: "series",
          entity_key: "locked tomb",
          display_name: "The Locked Tomb",
          note: "  Reread Harrow first  ",
        }),
      }),
    } as Parameters<typeof PUT>[0]);

    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/entity-notes", {
      method: "PUT",
      body: JSON.stringify({
        entity_type: "series",
        entity_key: "locked tomb",
        display_name: "The Locked Tomb",
        note: "Reread Harrow first",
      }),
    });
  });

  it("validates and forwards DELETE /api/entity-notes", async () => {
    mockedEngine.mockResolvedValueOnce({
      entity_type: "author",
      entity_key: "tamsyn muir",
      display_name: "",
      note: "",
      updated_at: null,
      deleted: true,
    });

    const response = await DELETE({
      url: new URL(
        "http://bookward.test/api/entity-notes?entity_type=author&entity_key=tamsyn%20muir",
      ),
    } as Parameters<typeof DELETE>[0]);

    expect(response.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/entity-notes?entity_type=author&entity_key=tamsyn+muir",
      { method: "DELETE" },
    );
  });

  it("supports narrator and translator entity_type on GET, PUT, and DELETE", async () => {
    mockedEngine.mockResolvedValueOnce({
      entity_type: "narrator",
      entity_key: "moira quirk",
      display_name: "Moira Quirk",
      note: "Brilliant comedic timing",
      updated_at: "2026-12-26 12:00:00",
    });

    const putRes = await PUT({
      request: new Request("http://bookward.test/api/entity-notes", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          entity_type: "narrator",
          entity_key: "Moira Quirk",
          display_name: "Moira Quirk",
          note: "Brilliant comedic timing",
        }),
      }),
    } as Parameters<typeof PUT>[0]);
    expect(putRes.status).toBe(200);

    mockedEngine.mockResolvedValueOnce({
      note: {
        entity_type: "translator",
        entity_key: "emily wilson",
        display_name: "Emily Wilson",
        note: "Crisp verse",
        updated_at: "2026-12-26 12:00:00",
      },
    });
    const getRes = await GET({
      url: new URL(
        "http://bookward.test/api/entity-notes?entity_type=translator&entity_key=Emily%20Wilson",
      ),
    } as Parameters<typeof GET>[0]);
    expect(getRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/entity-notes?entity_type=translator&entity_key=Emily+Wilson",
    );

    mockedEngine.mockResolvedValueOnce({
      entity_type: "narrator",
      entity_key: "moira quirk",
      display_name: "",
      note: "",
      updated_at: null,
      deleted: true,
    });
    const delRes = await DELETE({
      url: new URL(
        "http://bookward.test/api/entity-notes?entity_type=narrator&entity_key=moira%20quirk",
      ),
    } as Parameters<typeof DELETE>[0]);
    expect(delRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/entity-notes?entity_type=narrator&entity_key=moira+quirk",
      { method: "DELETE" },
    );
  });
});
