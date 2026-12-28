import { describe, expect, it } from "vitest";
import {
  canOpenQuickJumpShortcut,
  parseLibrarySearchLimit,
  parseLibrarySearchTypes,
  splitHighlightSegments,
} from "./library-search.js";

describe("library-search helpers", () => {
  it("validates types and limit parameters", () => {
    expect(parseLibrarySearchTypes(null)).toEqual({
      ok: true,
      value: ["books", "quotes", "notes", "lists"],
    });
    expect(parseLibrarySearchTypes("quotes, books, quotes")).toEqual({
      ok: true,
      value: ["quotes", "books"],
    });
    expect(parseLibrarySearchTypes("invalid").ok).toBe(false);
    expect(parseLibrarySearchTypes("books,").ok).toBe(false);

    expect(parseLibrarySearchLimit(null)).toEqual({ ok: true, value: null });
    expect(parseLibrarySearchLimit("25")).toEqual({ ok: true, value: 25 });
    expect(parseLibrarySearchLimit("0").ok).toBe(false);
    expect(parseLibrarySearchLimit("51").ok).toBe(false);
    expect(parseLibrarySearchLimit("abc").ok).toBe(false);
  });

  it("splits text into case-insensitive highlight segments safely", () => {
    expect(
      splitHighlightSegments(
        "Captures quiet Solitude and more solitude.",
        "solitude",
      ),
    ).toEqual([
      { text: "Captures quiet ", match: false },
      { text: "Solitude", match: true },
      { text: " and more ", match: false },
      { text: "solitude", match: true },
      { text: ".", match: false },
    ]);
  });

  it("guards Cmd+K / Ctrl+K shortcut against restoreFenced and open dialogs", () => {
    const emptyRoot = { querySelector: () => null };
    const openDialogRoot = {
      querySelector: (selector: string) =>
        selector === "dialog[open]" ? ({} as Element) : null,
    };
    const baseEvent = {
      key: "k",
      metaKey: true,
      ctrlKey: false,
      altKey: false,
      shiftKey: false,
      defaultPrevented: false,
      isComposing: false,
    };

    expect(canOpenQuickJumpShortcut(baseEvent, { root: emptyRoot })).toBe(true);
    expect(
      canOpenQuickJumpShortcut(
        { ...baseEvent, metaKey: false, ctrlKey: true, key: "K" },
        { root: emptyRoot },
      ),
    ).toBe(true);
    // Text controls keep the shortcut; other focused elements do not.
    const focused = (inside: boolean) =>
      ({
        closest: (selector: string) =>
          inside && selector.includes("textarea") ? {} : null,
      }) as unknown as EventTarget;
    expect(
      canOpenQuickJumpShortcut(
        { ...baseEvent, target: focused(true) },
        { root: emptyRoot },
      ),
    ).toBe(false);
    expect(
      canOpenQuickJumpShortcut(
        { ...baseEvent, target: focused(false) },
        { root: emptyRoot },
      ),
    ).toBe(true);
    expect(
      canOpenQuickJumpShortcut(baseEvent, {
        restoreFenced: true,
        root: emptyRoot,
      }),
    ).toBe(false);
    expect(
      canOpenQuickJumpShortcut(baseEvent, {
        isOpen: true,
        root: emptyRoot,
      }),
    ).toBe(false);
    expect(canOpenQuickJumpShortcut(baseEvent, { root: openDialogRoot })).toBe(
      false,
    );
    expect(
      canOpenQuickJumpShortcut(
        { ...baseEvent, shiftKey: true },
        { root: emptyRoot },
      ),
    ).toBe(false);
  });
});
