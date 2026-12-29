import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { GET } from "./preview/+server";

afterEach(() => vi.clearAllMocks());

describe("GET /api/digest/preview", () => {
  it("projects safe matching book summaries without leaking extra engine fields", async () => {
    engineMock.mockResolvedValue({
      period: "2026-W48",
      count: 2,
      channels: ["discord"],
      minimum_score: 75,
      maximum_books: 5,
      discord_webhook_url: "https://discord.com/api/webhooks/secret",
      items: [
        {
          id: 42,
          title: "Piranesi",
          author: "Susanna Clarke",
          score: 91.4,
          source_name: "Booker Archive",
          normalized_key: "piranesi::susanna-clarke",
        },
        {
          id: 43,
          title: "The Spear Cuts Through Water",
          author: "Simon Jimenez",
          score: 88,
        },
      ],
    });

    const res = await GET({} as never);
    expect(res.status).toBe(200);
    expect(engineMock).toHaveBeenCalledTimes(1);
    expect(engineMock).toHaveBeenCalledWith("/api/digest/preview");

    const body = await res.json();
    expect(body).toEqual({
      period: "2026-W48",
      count: 2,
      channels: ["discord"],
      minimum_score: 75,
      maximum_books: 5,
      filter_preset_id: "",
      filter_preset_name: null,
      filter_preset_missing: false,
      include_quote_resurface: false,
      resurfaced_quote: null,
      include_deadlines: false,
      deadline_lookahead_days: 14,
      upcoming_deadlines: [],
      include_reading_anniversaries: false,
      reading_anniversaries: [],
      items: [
        {
          id: 42,
          title: "Piranesi",
          author: "Susanna Clarke",
          score: 91.4,
          source_name: "Booker Archive",
        },
        {
          id: 43,
          title: "The Spear Cuts Through Water",
          author: "Simon Jimenez",
          score: 88,
        },
      ],
    });
    expect(JSON.stringify(body)).not.toContain("webhooks/secret");
    expect(JSON.stringify(body)).not.toContain("normalized_key");
  });

  it("projects resurfaced_quote when include_quote_resurface is enabled", async () => {
    engineMock.mockResolvedValue({
      period: "2026-W48",
      count: 0,
      channels: ["email"],
      minimum_score: 80,
      maximum_books: 5,
      include_quote_resurface: true,
      resurfaced_quote: {
        id: 7,
        read_id: 3,
        quote_text: "The Beauty of the House is immeasurable.",
        book_title: "Piranesi",
        book_author: "Susanna Clarke",
        location_type: "page",
        location_value: "19",
        note: "Opening mood",
        internal_secret: "should-not-leak",
      },
      items: [],
    });

    const res = await GET({} as never);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.include_quote_resurface).toBe(true);
    expect(body.resurfaced_quote).toEqual({
      id: 7,
      read_id: 3,
      quote_text: "The Beauty of the House is immeasurable.",
      book_title: "Piranesi",
      book_author: "Susanna Clarke",
      location_type: "page",
      location_value: "19",
      note: "Opening mood",
    });
    expect(JSON.stringify(body)).not.toContain("should-not-leak");
  });

  it("projects upcoming_deadlines safely without leaking extra fields", async () => {
    engineMock.mockResolvedValue({
      period: "2026-W48",
      count: 0,
      channels: ["email"],
      minimum_score: 80,
      maximum_books: 5,
      include_deadlines: true,
      deadline_lookahead_days: 21,
      upcoming_deadlines: [
        {
          kind: "hold_pickup",
          id: 9,
          title: "The Left Hand of Darkness",
          author: "Ursula K. Le Guin",
          date: "2026-12-01",
          days_until: -1,
          overdue: true,
          counterparty: "City Library",
          direction: "hold",
          hold_status: "ready",
          private_note: "do-not-leak",
        },
      ],
      items: [],
    });

    const res = await GET({} as never);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.include_deadlines).toBe(true);
    expect(body.deadline_lookahead_days).toBe(21);
    expect(body.upcoming_deadlines).toEqual([
      {
        kind: "hold_pickup",
        id: 9,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        date: "2026-12-01",
        days_until: -1,
        overdue: true,
        counterparty: "City Library",
        direction: "hold",
        hold_status: "ready",
      },
    ]);
    expect(JSON.stringify(body)).not.toContain("do-not-leak");
  });

  it("projects reading_anniversaries safely without leaking extra fields", async () => {
    engineMock.mockResolvedValue({
      period: "2026-W48",
      count: 0,
      channels: ["email"],
      minimum_score: 80,
      maximum_books: 5,
      include_reading_anniversaries: true,
      reading_anniversaries: [
        {
          completion_id: 4,
          read_id: 11,
          title: "Piranesi",
          author: "Susanna Clarke",
          read_at: "2023-12-01",
          anniversary_date: "2026-12-01",
          day_offset: 0,
          years_ago: 3,
          rating: 5,
          review_excerpt: "Labyrinthine and serene.",
          private_secret: "do-not-leak-anniv",
        },
      ],
      items: [],
    });

    const res = await GET({} as never);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.include_reading_anniversaries).toBe(true);
    expect(body.reading_anniversaries).toEqual([
      {
        completion_id: 4,
        read_id: 11,
        title: "Piranesi",
        author: "Susanna Clarke",
        read_at: "2023-12-01",
        anniversary_date: "2026-12-01",
        day_offset: 0,
        years_ago: 3,
        rating: 5,
        review_excerpt: "Labyrinthine and serene.",
      },
    ]);
    expect(JSON.stringify(body)).not.toContain("do-not-leak-anniv");
  });

  it("forwards saved Discover view metadata and missing-preset fallback flags", async () => {
    engineMock.mockResolvedValue({
      period: "2026-W48",
      count: 1,
      channels: ["email"],
      minimum_score: 80,
      maximum_books: 5,
      filter_preset_id: "upcoming-by-read-authors",
      filter_preset_name: "Upcoming by read authors",
      filter_preset_missing: false,
      items: [
        {
          id: 101,
          title: "The Mercy of Gods",
          author: "James S. A. Corey",
          score: 92,
        },
      ],
    });

    const res = await GET({} as never);
    expect(res.status).toBe(200);
    await expect(res.json()).resolves.toMatchObject({
      filter_preset_id: "upcoming-by-read-authors",
      filter_preset_name: "Upcoming by read authors",
      filter_preset_missing: false,
      count: 1,
    });
  });

  it("maps upstream EngineError status codes cleanly", async () => {
    engineMock.mockRejectedValue(new EngineError("Recommendation engine unavailable.", 503));

    const res = await GET({} as never);
    expect(res.status).toBe(503);
    await expect(res.json()).resolves.toEqual({
      message: "Recommendation engine unavailable.",
    });
  });
});
