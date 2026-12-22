import { describe, expect, it } from "vitest";
import {
  buildMonthlyCoverCalendar,
  getDaysInMonth,
  getTitleInitials,
  normalizeCalendarCoverUrl,
  selectDefaultCalendarMonth,
} from "./reading-calendar.js";
import type { WrapUpSourceItem } from "./reading-year-wrap-up.js";

function makeItem(
  overrides: Partial<WrapUpSourceItem> & { title: string; author: string },
): WrapUpSourceItem {
  return {
    rating: null,
    read_at: null,
    page_count: null,
    genres: [],
    ...overrides,
  };
}

describe("reading-calendar", () => {
  it("computes leap-year and non-leap-year February day counts and grid padding", () => {
    expect(getDaysInMonth(2024, 2)).toBe(29);
    expect(getDaysInMonth(2026, 2)).toBe(28);
    expect(getDaysInMonth(2000, 2)).toBe(29);
    expect(getDaysInMonth(1900, 2)).toBe(28);

    const feb2024 = buildMonthlyCoverCalendar(
      [
        makeItem({
          id: 1,
          title: "Leap Day Novel",
          author: "A. Writer",
          read_at: "2024-02-29",
          cover_url: "https://covers.openlibrary.org/b/id/100-M.jpg",
        }),
      ],
      "2024",
      2,
    );

    expect(feb2024.daysInMonth).toBe(29);
    expect(feb2024.cells.length % 7).toBe(0);
    // 2024-02-01 is a Thursday (index 4: Sun, Mon, Tue, Wed are padding)
    expect(feb2024.cells.slice(0, 4).every((cell) => !cell.inMonth)).toBe(true);
    expect(feb2024.cells[4].dayOfMonth).toBe(1);
    expect(feb2024.cells[4].date).toBe("2024-02-01");

    const leapCell = feb2024.cells.find((cell) => cell.date === "2024-02-29");
    expect(leapCell).toBeDefined();
    expect(leapCell?.books).toHaveLength(1);
    expect(leapCell?.books[0].title).toBe("Leap Day Novel");
    expect(leapCell?.books[0].coverUrl).toBe(
      "https://covers.openlibrary.org/b/id/100-M.jpg",
    );

    const feb2026 = buildMonthlyCoverCalendar([], "2026", 2);
    expect(feb2026.daysInMonth).toBe(28);
    expect(feb2026.cells.length).toBe(28); // 2026-02-01 is Sunday, 28 days = exact 4 weeks
  });

  it("handles month boundaries without leaking adjacent months or years", () => {
    const items: WrapUpSourceItem[] = [
      makeItem({ id: 1, title: "New Year Eve", author: "Author A", read_at: "2025-12-31" }),
      makeItem({ id: 2, title: "New Year Day", author: "Author B", read_at: "2026-01-01" }),
      makeItem({ id: 3, title: "End of Jan", author: "Author C", read_at: "2026-01-31" }),
      makeItem({ id: 4, title: "Start of Feb", author: "Author D", read_at: "2026-02-01" }),
    ];

    const jan2026 = buildMonthlyCoverCalendar(items, "2026", 1);
    expect(jan2026.daysInMonth).toBe(31);
    expect(jan2026.dayDatedCount).toBe(2);
    expect(
      jan2026.cells.find((cell) => cell.date === "2026-01-01")?.books.map((b) => b.title),
    ).toEqual(["New Year Day"]);
    expect(
      jan2026.cells.find((cell) => cell.date === "2026-01-31")?.books.map((b) => b.title),
    ).toEqual(["End of Jan"]);
  });

  it("groups multiple books on the same day and computes overflowCount", () => {
    const items: WrapUpSourceItem[] = [
      makeItem({
        id: 10,
        title: "Zeta Novella",
        author: "Author Z",
        rating: 4,
        read_at: "2026-03-14",
        cover_url: "https://covers.openlibrary.org/b/id/10-M.jpg",
      }),
      makeItem({
        id: 11,
        title: "Alpha Short",
        author: "Author A",
        rating: 5,
        read_at: "2026-03-14T22:15:00Z",
        cover_url: null,
      }),
      makeItem({
        id: 12,
        title: "Beta Story",
        author: "Author B",
        rating: 4.5,
        read_at: "2026/03/14",
        cover_url: "https://covers.openlibrary.org/b/id/12-M.jpg",
      }),
    ];

    const march = buildMonthlyCoverCalendar(items, "2026", 3);
    const day14 = march.cells.find((cell) => cell.date === "2026-03-14");
    expect(day14).toBeDefined();
    expect(day14?.books.map((book) => book.title)).toEqual([
      "Alpha Short",
      "Beta Story",
      "Zeta Novella",
    ]);
    expect(day14?.overflowCount).toBe(2);
    expect(march.dayDatedCount).toBe(3);
  });

  it("marks chronological rereads accurately across years and within the same month", () => {
    const items: WrapUpSourceItem[] = [
      makeItem({
        id: 1,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-03-20",
        completions: [
          { id: 101, read_at: "2024-05-01", rating: 4.5 },
          { id: 102, read_at: "2026-03-02", rating: 5 },
          { id: 103, read_at: "2026-03-20", rating: 5 },
        ],
      }),
      makeItem({
        id: 2,
        title: "Dune",
        author: "Frank Herbert",
        rating: 4,
        read_at: "2026-03-10",
        completions: [
          { id: 201, read_at: "2026-03-01", rating: 4 },
          { id: 202, read_at: "2026-03-10", rating: 4.5 },
        ],
      }),
    ];

    const march = buildMonthlyCoverCalendar(items, "2026", 3);
    const day1 = march.cells.find((c) => c.date === "2026-03-01")?.books[0];
    const day2 = march.cells.find((c) => c.date === "2026-03-02")?.books[0];
    const day10 = march.cells.find((c) => c.date === "2026-03-10")?.books[0];
    const day20 = march.cells.find((c) => c.date === "2026-03-20")?.books[0];

    expect(day1?.title).toBe("Dune");
    expect(day1?.isReread).toBe(false);
    expect(day1?.rating).toBe(4);

    expect(day10?.title).toBe("Dune");
    expect(day10?.isReread).toBe(true);
    expect(day10?.rating).toBe(4.5);

    expect(day2?.title).toBe("The Left Hand of Darkness");
    expect(day2?.isReread).toBe(true);
    expect(day20?.title).toBe("The Left Hand of Darkness");
    expect(day20?.isReread).toBe(true);
  });

  it("separates month-only and year-only completions without inventing fake days", () => {
    const items: WrapUpSourceItem[] = [
      makeItem({
        id: 1,
        title: "Day Book",
        author: "Author 1",
        read_at: "2026-03-15",
      }),
      makeItem({
        id: 2,
        title: "Month Only March",
        author: "Author 2",
        read_at: "2026-03",
        rating: 4,
      }),
      makeItem({
        id: 3,
        title: "Month Only April",
        author: "Author 3",
        read_at: "2026-04",
      }),
      makeItem({
        id: 4,
        title: "Year Only 2026",
        author: "Author 4",
        read_at: "2026",
      }),
    ];

    const march = buildMonthlyCoverCalendar(items, "2026", 3);
    expect(march.dayDatedCount).toBe(1);
    expect(march.totalMonthCompletions).toBe(2);
    expect(march.cells.find((c) => c.date === "2026-03-01")?.books).toEqual([]);
    expect(march.monthOnlyCompletions.map((b) => b.title)).toEqual([
      "Month Only March",
    ]);
    expect(march.monthOnlyCompletions[0].readAt).toBe("2026-03");
    expect(march.yearOnlyCompletions.map((b) => b.title)).toEqual([
      "Year Only 2026",
    ]);
    expect(march.yearOnlyCompletions[0].readAt).toBe("2026");
  });

  it("derives title initials, normalizes cover URLs, and selects default month", () => {
    expect(getTitleInitials("The Left Hand of Darkness")).toBe("TL");
    expect(getTitleInitials("Piranesi")).toBe("PI");
    expect(getTitleInitials("  \"A\"  ")).toBe("A");
    expect(getTitleInitials("   ")).toBe("?");

    expect(normalizeCalendarCoverUrl("https://example.com/a.jpg")).toBe(
      "https://example.com/a.jpg",
    );
    expect(normalizeCalendarCoverUrl("http://example.com/a.jpg")).toBe(
      "http://example.com/a.jpg",
    );
    expect(normalizeCalendarCoverUrl("javascript:alert(1)")).toBeNull();
    expect(normalizeCalendarCoverUrl("   ")).toBeNull();

    expect(
      selectDefaultCalendarMonth(
        [
          makeItem({ title: "A", author: "X", read_at: "2026-02-10" }),
          makeItem({ title: "B", author: "Y", read_at: "2026-09-04" }),
          makeItem({ title: "C", author: "Z", read_at: "2026-11" }),
        ],
        "2026",
      ),
    ).toBe(9);

    expect(
      selectDefaultCalendarMonth(
        [makeItem({ title: "C", author: "Z", read_at: "2026-11" })],
        "2026",
      ),
    ).toBe(11);

    expect(
      selectDefaultCalendarMonth(
        [makeItem({ title: "D", author: "W", read_at: "2026" })],
        "2026",
      ),
    ).toBe(1);
  });
});
