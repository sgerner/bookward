import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as backlistRoute from "./authors/backlist/+server";
import * as shortlistRoute from "./authors/backlist/shortlist/+server";

afterEach(() => vi.clearAllMocks());

describe("authors backlist endpoint", () => {
  it("proxies GET /api/authors/backlist with pagination parameters", async () => {
    engineMock.mockResolvedValue({
      status: "ok",
      author: "Ursula K. Le Guin",
      canonical_key: "ursula k. le guin",
      ol_author_id: "OL31356A",
      ol_author_name: "Ursula K. Le Guin",
      resolution_source: "verified_work",
      total_works: 42,
      offset: 20,
      limit: 20,
      has_more: true,
      next_offset: 40,
      cached: false,
      unread_count: 1,
      works: [],
    });

    const url = new URL(
      "http://localhost/api/authors/backlist?author=Ursula%20K.%20Le%20Guin&key=ursula%20k.%20le%20guin&offset=20&limit=20",
    );
    const response = await backlistRoute.GET({ url } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/authors/backlist?author=Ursula+K.+Le+Guin&key=ursula+k.+le+guin&offset=20&limit=20",
    );
  });

  it("rejects narrator and translator roles without calling the engine", async () => {
    for (const role of ["narrator", "translator"]) {
      const url = new URL(
        `http://localhost/api/authors/backlist?author=Moira%20Quirk&role=${role}`,
      );
      const response = await backlistRoute.GET({ url } as never);
      expect(response.status).toBe(400);
      expect(engineMock).not.toHaveBeenCalled();
    }
  });

  it("returns 400 when neither author nor key is provided", async () => {
    const url = new URL("http://localhost/api/authors/backlist");
    const response = await backlistRoute.GET({ url } as never);
    expect(response.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("propagates engine error status codes", async () => {
    engineMock.mockRejectedValue(new EngineError("Open Library unavailable", 502));
    const url = new URL("http://localhost/api/authors/backlist?author=Tamsyn%20Muir");
    const response = await backlistRoute.GET({ url } as never);
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ message: "Open Library unavailable" });
  });
});

describe("authors backlist shortlist endpoint", () => {
  it("proxies POST /api/authors/backlist/shortlist to the engine with decision_id and previous_status", async () => {
    engineMock.mockResolvedValue({
      candidate: { id: 901, title: "A Wizard of Earthsea", status: "saved" },
      already_shortlisted: false,
      work_id: "/works/OL59870W",
      decision_id: 42,
      previous_status: "new",
    });

    const request = new Request("http://localhost/api/authors/backlist/shortlist", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        title: "A Wizard of Earthsea",
        author: "Ursula K. Le Guin",
        work_id: "/works/OL59870W",
        first_publication_year: 1968,
      }),
    });
    const response = await shortlistRoute.POST({ request } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/authors/backlist/shortlist",
      expect.objectContaining({ method: "POST" }),
    );
    expect(await response.json()).toEqual({
      candidate: { id: 901, title: "A Wizard of Earthsea", status: "saved" },
      already_shortlisted: false,
      work_id: "/works/OL59870W",
      decision_id: 42,
      previous_status: "new",
    });
  });

  it("forwards already_shortlisted responses without decision_id", async () => {
    engineMock.mockResolvedValue({
      candidate: { id: 901, title: "A Wizard of Earthsea", status: "saved" },
      already_shortlisted: true,
      work_id: "/works/OL59870W",
    });

    const request = new Request("http://localhost/api/authors/backlist/shortlist", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        title: "A Wizard of Earthsea",
        author: "Ursula K. Le Guin",
        work_id: "/works/OL59870W",
      }),
    });
    const response = await shortlistRoute.POST({ request } as never);
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body).toEqual({
      candidate: { id: 901, title: "A Wizard of Earthsea", status: "saved" },
      already_shortlisted: true,
      work_id: "/works/OL59870W",
    });
    expect("decision_id" in body).toBe(false);
  });

  it("returns 400 when title or author is missing", async () => {
    const request = new Request("http://localhost/api/authors/backlist/shortlist", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ title: "A Wizard of Earthsea", author: "" }),
    });
    const response = await shortlistRoute.POST({ request } as never);
    expect(response.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });
});
