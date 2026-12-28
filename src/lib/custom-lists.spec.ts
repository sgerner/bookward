import { describe, expect, it } from "vitest";
import {
  findMemberInList,
  formatSmartListRuleChips,
  isSmartList,
  normalizeCustomListDetail,
  normalizeCustomLists,
  normalizeSmartListRules,
  parseListPositionInput,
  parsePositiveRouteId,
  parseTagInput,
} from "./custom-lists";

describe("custom-lists helpers", () => {
  it("validates positive route IDs strictly", () => {
    expect(parsePositiveRouteId("42", "List ID")).toEqual({
      ok: true,
      value: 42,
    });
    expect(parsePositiveRouteId("0", "List ID").ok).toBe(false);
    expect(parsePositiveRouteId("-3", "List ID").ok).toBe(false);
    expect(parsePositiveRouteId("abc", "List ID").ok).toBe(false);
    expect(parsePositiveRouteId("", "List ID").ok).toBe(false);
  });

  it("parses keyboard position inputs with or without leading #", () => {
    expect(parseListPositionInput("#1")).toBe(1);
    expect(parseListPositionInput(" 3 ")).toBe(3);
    expect(parseListPositionInput("#12")).toBe(12);
    expect(parseListPositionInput("#0")).toBeNull();
    expect(parseListPositionInput("-2")).toBeNull();
    expect(parseListPositionInput("abc")).toBeNull();
    expect(parseListPositionInput("")).toBeNull();
  });

  it("normalizes custom list summaries and finds candidate/read memberships", () => {
    const normalized = normalizeCustomLists([
      {
        id: 1,
        name: "  2026 Favorite Sci-Fi ",
        description: "Mixed shortlist and reads",
        item_count: 2,
        members: [
          {
            id: 10,
            candidate_id: 55,
            read_id: null,
            position: 1,
            note: "Read next",
          },
          {
            id: 11,
            candidate_id: null,
            read_id: 99,
            position: 2,
            note: "Five stars",
          },
          // Invalid member with both IDs set is dropped
          {
            id: 12,
            candidate_id: 1,
            read_id: 2,
            position: 3,
            note: "",
          },
        ],
      },
      { id: 0, name: "Invalid ID" },
    ]);

    expect(normalized).toHaveLength(1);
    expect(normalized[0].name).toBe("2026 Favorite Sci-Fi");
    expect(normalized[0].members).toHaveLength(2);

    const candMember = findMemberInList(normalized[0], {
      kind: "candidate",
      id: 55,
      title: "The Dispossessed",
    });
    expect(candMember?.position).toBe(1);
    expect(candMember?.note).toBe("Read next");

    const readMember = findMemberInList(normalized[0], {
      kind: "read",
      id: 99,
      title: "The Left Hand of Darkness",
    });
    expect(readMember?.position).toBe(2);
    expect(readMember?.note).toBe("Five stars");

    expect(
      findMemberInList(normalized[0], {
        kind: "read",
        id: 123,
        title: "Missing",
      }),
    ).toBeNull();
  });

  it("normalizes custom list detail payloads", () => {
    const detail = normalizeCustomListDetail({
      id: 7,
      name: "Winter Reads",
      description: "Cozy picks",
      items: [
        {
          id: 100,
          list_id: 7,
          book_type: "read",
          candidate_id: null,
          read_id: 4,
          position: 1,
          note: "Loved the ending",
          title: "Piranesi",
          author: "Susanna Clarke",
          status: "read",
          rating: 5,
        },
        {
          id: 101,
          list_id: 7,
          book_type: "candidate",
          candidate_id: 9,
          read_id: null,
          position: 2,
          note: "",
          title: "The Dispossessed",
          author: "Ursula K. Le Guin",
          status: "saved",
          rating: null,
        },
      ],
    });

    expect(detail).not.toBeNull();
    expect(detail?.item_count).toBe(2);
    expect(detail?.items[0].book_type).toBe("read");
    expect(detail?.items[0].rating).toBe(5);
    expect(detail?.items[1].book_type).toBe("candidate");
    expect(detail?.items[1].status).toBe("saved");
    expect(detail?.list_kind).toBe("manual");
    expect(detail?.rules).toBeNull();
  });

  it("normalizes smart lists, parses tags, and formats rule summary chips", () => {
    expect(parseTagInput(" sci-fi , Essays, SCI-FI, , autumn  reads ")).toEqual([
      "sci-fi",
      "Essays",
      "autumn reads",
    ]);

    const rules = normalizeSmartListRules({
      scope: "shortlist",
      book_format: "ebook",
      owned: true,
      include_tags: ["sci-fi", "essays"],
      exclude_tags: ["dnf"],
      min_rating: 4,
      year_min: 2010,
      year_max: 2025,
      sort: "score_high",
    });

    expect(formatSmartListRuleChips(rules)).toEqual([
      "Scope: Shortlist",
      "Format: Ebook",
      "Owned only",
      "Tags: sci-fi, essays",
      "Exclude: dnf",
      "Rating: 4.0+",
      "Years: 2010–2025",
      "Sort: Highest score",
    ]);

    const summaries = normalizeCustomLists([
      {
        id: 5,
        name: "Unread Owned Ebooks",
        description: "Owned ebooks on shortlist",
        list_kind: "smart",
        rules,
        item_count: 14,
        members: [],
      },
    ]);
    expect(summaries).toHaveLength(1);
    expect(isSmartList(summaries[0])).toBe(true);
    expect(summaries[0].item_count).toBe(14);
    expect(summaries[0].rules?.scope).toBe("shortlist");
  });
});
