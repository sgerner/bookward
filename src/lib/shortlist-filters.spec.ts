import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { loadShortlistFilters, saveShortlistFilters } from "./shortlist-filters.js";

describe("shortlist filter preferences", () => {
  let store: Map<string, string>;

  beforeEach(() => {
    store = new Map();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("remembers the chosen filters separately for each profile", () => {
    saveShortlistFilters(["year", "moods"], "a");
    expect(loadShortlistFilters("a")).toEqual(["year", "moods"]);
    expect(loadShortlistFilters("b")).toEqual([]);
  });

  it("ignores unknown ids and unreadable storage", () => {
    store.set("bookward-shortlist-filters:a", '["gone","series"]');
    store.set("bookward-shortlist-filters:b", "{broken");
    expect(loadShortlistFilters("a")).toEqual(["series"]);
    expect(loadShortlistFilters("b")).toEqual([]);

    vi.stubGlobal("localStorage", {
      getItem: () => { throw new Error("blocked"); },
      setItem: () => { throw new Error("blocked"); },
    });
    expect(() => saveShortlistFilters(["year"], "a")).not.toThrow();
    expect(loadShortlistFilters("a")).toEqual([]);
  });
});
