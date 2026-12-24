export const MAX_SETTING_FACET_LENGTH = 80;
export const MAX_SETTING_PLACES = 8;
export const MAX_SETTING_PERIODS = 8;

export function normalizeSettingFacet(value: unknown): string {
  if (typeof value !== "string") return "";
  const cleaned = value.replace(/\s+/g, " ").trim();
  if (!cleaned) return "";
  return cleaned.slice(0, MAX_SETTING_FACET_LENGTH);
}

export function normalizeSettingFacets(
  value: unknown,
  limit = MAX_SETTING_PLACES,
): string[] {
  if (!Array.isArray(value) || limit <= 0) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of value) {
    const cleaned = normalizeSettingFacet(item);
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(cleaned);
    if (out.length >= limit) break;
  }
  return out;
}

export function matchesSettingPlaceFilter(
  places: readonly string[] | null | undefined,
  selectedPlace: string | null | undefined,
): boolean {
  const needle = normalizeSettingFacet(selectedPlace).toLowerCase();
  if (!needle) return true;
  if (!Array.isArray(places) || places.length === 0) return false;
  return places.some((place) => normalizeSettingFacet(place).toLowerCase() === needle);
}

export function matchesSettingPeriodFilter(
  periods: readonly string[] | null | undefined,
  selectedPeriod: string | null | undefined,
): boolean {
  const needle = normalizeSettingFacet(selectedPeriod).toLowerCase();
  if (!needle) return true;
  if (!Array.isArray(periods) || periods.length === 0) return false;
  return periods.some((period) => normalizeSettingFacet(period).toLowerCase() === needle);
}

export type SettingFacetOption = {
  value: string;
  count: number;
};

export function collectSettingFacetOptions(
  items: readonly (readonly string[] | null | undefined)[],
  { limit = 16 }: { limit?: number } = {},
): SettingFacetOption[] {
  const counts = new Map<string, { value: string; count: number }>();
  for (const list of items) {
    if (!Array.isArray(list) || list.length === 0) continue;
    const seenInBook = new Set<string>();
    for (const raw of list) {
      const cleaned = normalizeSettingFacet(raw);
      if (!cleaned) continue;
      const key = cleaned.toLowerCase();
      if (seenInBook.has(key)) continue;
      seenInBook.add(key);
      const existing = counts.get(key);
      if (existing) {
        existing.count += 1;
      } else {
        counts.set(key, { value: cleaned, count: 1 });
      }
    }
  }
  return [...counts.values()]
    .sort((a, b) => b.count - a.count || a.value.localeCompare(b.value))
    .slice(0, Math.max(0, limit));
}
