import { parseSavedAtMs } from "./shortlist-picker.js";

const DAY_MS = 86_400_000;

export const SHORTLIST_AGE_BUCKET_DEFINITIONS = [
  { key: "under_30d", label: "Under 30 days" },
  { key: "1_to_6m", label: "1–6 months" },
  { key: "6_to_12m", label: "6–12 months" },
  { key: "over_1y", label: "Over a year" },
  { key: "unknown", label: "Unknown date" },
] as const;

export type ShortlistAgeBucketKey =
  (typeof SHORTLIST_AGE_BUCKET_DEFINITIONS)[number]["key"];

export type ShortlistAgeBucketFilter = "" | ShortlistAgeBucketKey;

export function classifyShortlistAgeBucket(
  savedAt: string | null | undefined,
  nowMs: number = Date.now(),
): ShortlistAgeBucketKey {
  const savedAtMs = parseSavedAtMs(savedAt);
  if (savedAtMs === null) return "unknown";
  const elapsedDays = (nowMs - savedAtMs) / DAY_MS;
  if (elapsedDays < 30) return "under_30d";
  if (elapsedDays < 180) return "1_to_6m";
  if (elapsedDays < 365) return "6_to_12m";
  return "over_1y";
}

export function matchesShortlistAgeBucket(
  savedAt: string | null | undefined,
  bucket: ShortlistAgeBucketFilter,
  nowMs: number = Date.now(),
): boolean {
  if (!bucket) return true;
  return classifyShortlistAgeBucket(savedAt, nowMs) === bucket;
}
