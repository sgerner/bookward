/** Optional shortlist filters. Search, genre, length and sort are always visible. */
export const SHORTLIST_FILTER_GROUPS = [
  {
    label: "Book details",
    filters: [
      { id: "exclude_genre", label: "Exclude genre" },
      { id: "tags", label: "Tags" },
      { id: "year", label: "Publication year" },
      { id: "series", label: "Series" },
      { id: "author", label: "Author" },
      { id: "release", label: "Release" },
      { id: "awards", label: "Awards" },
      { id: "origin", label: "Language and country" },
      { id: "setting", label: "Setting and era" },
      { id: "pace", label: "Pace" },
      { id: "moods", label: "Moods" },
    ],
  },
  {
    label: "Time",
    filters: [
      { id: "waiting", label: "Time on shortlist" },
      { id: "finish", label: "Time to finish" },
    ],
  },
  {
    label: "Your copies",
    filters: [
      { id: "format", label: "Format" },
      { id: "availability", label: "Owned, loans and holds" },
      { id: "shelf", label: "Shelf and condition" },
      { id: "acquired", label: "Acquired from" },
      { id: "recommended", label: "Recommended by" },
      { id: "challenge", label: "Reading challenge" },
      { id: "missing", label: "Missing details" },
    ],
  },
] as const;

export type ShortlistFilterId =
  (typeof SHORTLIST_FILTER_GROUPS)[number]["filters"][number]["id"];

export const SHORTLIST_FILTER_IDS: readonly ShortlistFilterId[] =
  SHORTLIST_FILTER_GROUPS.flatMap((group) => group.filters.map(({ id }) => id));

const STORAGE_KEY = "bookward-shortlist-filters";

// Each profile on a shared browser keeps its own choice.
function storageKey(profileId: string | undefined): string {
  return profileId ? `${STORAGE_KEY}:${profileId}` : STORAGE_KEY;
}

export function loadShortlistFilters(profileId?: string): ShortlistFilterId[] {
  try {
    const stored: unknown = JSON.parse(
      globalThis.localStorage?.getItem(storageKey(profileId)) ?? "[]",
    );
    if (!Array.isArray(stored)) return [];
    return SHORTLIST_FILTER_IDS.filter((id) => stored.includes(id));
  } catch {
    return [];
  }
}

export function saveShortlistFilters(
  ids: readonly ShortlistFilterId[],
  profileId?: string,
): void {
  try {
    globalThis.localStorage?.setItem(storageKey(profileId), JSON.stringify(ids));
  } catch {
    // Blocked or full storage: the choice still applies until the page reloads.
  }
}
