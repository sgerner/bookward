export const MAX_POSITIVE_SIMILAR_SEEDS = 3;
export const MAX_NEGATIVE_SIMILAR_SEEDS = 2;

export type SimilarBookEntityType = "read" | "candidate";

export type SimilarBookSeed = {
  entityType: SimilarBookEntityType;
  entityId: number;
};

export type NormalizedSimilarSeeds = {
  similarToReads: number[];
  similarToCandidates: number[];
  notSimilarToReads: number[];
  notSimilarToCandidates: number[];
  similarToList: number | null;
  similarToFavorites: boolean;
};

export type SimilarSeedsValidationResult =
  | {
      ok: true;
      seeds: NormalizedSimilarSeeds;
    }
  | {
      ok: false;
      message: string;
    };

export function normalizePositiveSeedIdList(
  values: readonly (number | null | undefined)[] | number | null | undefined,
): number[] {
  if (values === null || values === undefined) return [];
  const list = typeof values === "number" ? [values] : values;
  const seen = new Set<number>();
  const normalized: number[] = [];
  for (const value of list) {
    if (
      typeof value !== "number" ||
      !Number.isSafeInteger(value) ||
      value <= 0
    ) {
      continue;
    }
    if (seen.has(value)) continue;
    seen.add(value);
    normalized.push(value);
  }
  return normalized;
}

export function parsePositiveSeedIdStrings(rawValues: readonly string[]): {
  ids: number[];
  hasInvalid: boolean;
} {
  const seen = new Set<number>();
  const ids: number[] = [];
  let hasInvalid = false;
  for (const raw of rawValues) {
    const trimmed = raw.trim();
    if (!/^[1-9]\d*$/.test(trimmed)) {
      hasInvalid = true;
      continue;
    }
    const parsed = Number(trimmed);
    if (!Number.isSafeInteger(parsed) || parsed <= 0) {
      hasInvalid = true;
      continue;
    }
    if (seen.has(parsed)) continue;
    seen.add(parsed);
    ids.push(parsed);
  }
  return { ids, hasInvalid };
}

function parseFavoritesFlagStrings(rawValues: readonly string[]): {
  value: boolean;
  hasInvalid: boolean;
} {
  let seenTrue = false;
  let seenFalse = false;
  for (const raw of rawValues) {
    const cleaned = raw.trim().toLowerCase();
    if (cleaned === "1" || cleaned === "true" || cleaned === "yes" || cleaned === "on") {
      seenTrue = true;
    } else if (cleaned === "0" || cleaned === "false" || cleaned === "no" || cleaned === "off") {
      seenFalse = true;
    } else {
      return { value: false, hasInvalid: true };
    }
  }
  if (seenTrue && seenFalse) {
    return { value: false, hasInvalid: true };
  }
  return { value: seenTrue, hasInvalid: false };
}

export function validateSimilarSeeds(input: {
  similarToReads?: readonly number[];
  similarToCandidates?: readonly number[];
  notSimilarToReads?: readonly number[];
  notSimilarToCandidates?: readonly number[];
  similarToList?: number | null;
  similarToFavorites?: boolean;
}): SimilarSeedsValidationResult {
  const similarToReads = normalizePositiveSeedIdList(input.similarToReads);
  const similarToCandidates = normalizePositiveSeedIdList(
    input.similarToCandidates,
  );
  const notSimilarToReads = normalizePositiveSeedIdList(
    input.notSimilarToReads,
  );
  const notSimilarToCandidates = normalizePositiveSeedIdList(
    input.notSimilarToCandidates,
  );
  const similarToList =
    typeof input.similarToList === "number" &&
    Number.isSafeInteger(input.similarToList) &&
    input.similarToList > 0
      ? input.similarToList
      : null;
  const similarToFavorites = input.similarToFavorites === true;

  const posCount = similarToReads.length + similarToCandidates.length;
  const negCount = notSimilarToReads.length + notSimilarToCandidates.length;

  if (similarToFavorites && (similarToList !== null || posCount > 0 || negCount > 0)) {
    return {
      ok: false,
      message:
        "Choose either similar_to_favorites or other similarity seeds, not both.",
    };
  }
  if (similarToList !== null && (posCount > 0 || negCount > 0)) {
    return {
      ok: false,
      message:
        "Choose either similar_to_list or book similarity seeds, not both.",
    };
  }
  if (negCount > 0 && posCount === 0) {
    return {
      ok: false,
      message:
        "Provide at least one positive similarity book before adding contrastive seeds.",
    };
  }
  if (posCount > MAX_POSITIVE_SIMILAR_SEEDS) {
    return {
      ok: false,
      message: `Choose up to ${MAX_POSITIVE_SIMILAR_SEEDS} positive similarity books.`,
    };
  }
  if (negCount > MAX_NEGATIVE_SIMILAR_SEEDS) {
    return {
      ok: false,
      message: `Choose up to ${MAX_NEGATIVE_SIMILAR_SEEDS} contrastive similarity books.`,
    };
  }
  const posReadSet = new Set(similarToReads);
  const posCandidateSet = new Set(similarToCandidates);
  if (
    notSimilarToReads.some((id) => posReadSet.has(id)) ||
    notSimilarToCandidates.some((id) => posCandidateSet.has(id))
  ) {
    return {
      ok: false,
      message:
        "A book cannot be both a positive and a contrastive similarity seed.",
    };
  }
  return {
    ok: true,
    seeds: {
      similarToReads,
      similarToCandidates,
      notSimilarToReads,
      notSimilarToCandidates,
      similarToList,
      similarToFavorites,
    },
  };
}

export function readUrlSimilarSeeds(searchParams: {
  get(name: string): string | null;
  getAll?(name: string): string[];
}): NormalizedSimilarSeeds {
  const getAll = (key: string): string[] =>
    typeof searchParams.getAll === "function"
      ? searchParams.getAll(key)
      : (() => {
          const single = searchParams.get(key);
          return single !== null ? [single] : [];
        })();

  const rawListValues = getAll("similar_to_list");
  const parsedList = parsePositiveSeedIdStrings(rawListValues);
  const parsedFavorites = parseFavoritesFlagStrings(
    getAll("similar_to_favorites"),
  );
  const parsedPosReads = parsePositiveSeedIdStrings(getAll("similar_to_read"));
  const parsedPosCandidates = parsePositiveSeedIdStrings(
    getAll("similar_to_candidate"),
  );
  const parsedNegReads = parsePositiveSeedIdStrings(
    getAll("not_similar_to_read"),
  );
  const parsedNegCandidates = parsePositiveSeedIdStrings(
    getAll("not_similar_to_candidate"),
  );

  const empty: NormalizedSimilarSeeds = {
    similarToReads: [],
    similarToCandidates: [],
    notSimilarToReads: [],
    notSimilarToCandidates: [],
    similarToList: null,
    similarToFavorites: false,
  };

  if (
    parsedList.hasInvalid ||
    parsedList.ids.length > 1 ||
    parsedFavorites.hasInvalid ||
    parsedPosReads.hasInvalid ||
    parsedPosCandidates.hasInvalid ||
    parsedNegReads.hasInvalid ||
    parsedNegCandidates.hasInvalid
  ) {
    return empty;
  }

  const validated = validateSimilarSeeds({
    similarToReads: parsedPosReads.ids,
    similarToCandidates: parsedPosCandidates.ids,
    notSimilarToReads: parsedNegReads.ids,
    notSimilarToCandidates: parsedNegCandidates.ids,
    similarToList: parsedList.ids[0] ?? null,
    similarToFavorites: parsedFavorites.value,
  });
  return validated.ok ? validated.seeds : empty;
}

export function resolveNormalizedSimilarSeeds(input: {
  similarToRead?: number | null;
  similarToCandidate?: number | null;
  similarToList?: number | null;
  similarToFavorites?: boolean;
  similarToReads?: readonly number[];
  similarToCandidates?: readonly number[];
  notSimilarToReads?: readonly number[];
  notSimilarToCandidates?: readonly number[];
}): NormalizedSimilarSeeds {
  const posReads = normalizePositiveSeedIdList(
    input.similarToReads !== undefined
      ? input.similarToReads
      : input.similarToRead,
  );
  const posCandidates = normalizePositiveSeedIdList(
    input.similarToCandidates !== undefined
      ? input.similarToCandidates
      : input.similarToCandidate,
  );
  const negReads = normalizePositiveSeedIdList(input.notSimilarToReads);
  const negCandidates = normalizePositiveSeedIdList(
    input.notSimilarToCandidates,
  );
  const listId =
    typeof input.similarToList === "number" &&
    Number.isSafeInteger(input.similarToList) &&
    input.similarToList > 0
      ? input.similarToList
      : null;
  const favorites = input.similarToFavorites === true;

  if (posReads.length > 0 || posCandidates.length > 0) {
    const validated = validateSimilarSeeds({
      similarToReads: posReads.slice(0, MAX_POSITIVE_SIMILAR_SEEDS),
      similarToCandidates: posCandidates.slice(
        0,
        Math.max(0, MAX_POSITIVE_SIMILAR_SEEDS - posReads.length),
      ),
      notSimilarToReads: negReads,
      notSimilarToCandidates: negCandidates,
      similarToList: null,
      similarToFavorites: false,
    });
    if (validated.ok) return validated.seeds;
    return {
      similarToReads: posReads.slice(0, MAX_POSITIVE_SIMILAR_SEEDS),
      similarToCandidates: posCandidates.slice(
        0,
        Math.max(0, MAX_POSITIVE_SIMILAR_SEEDS - posReads.length),
      ),
      notSimilarToReads: [],
      notSimilarToCandidates: [],
      similarToList: null,
      similarToFavorites: false,
    };
  }
  if (listId !== null) {
    return {
      similarToReads: [],
      similarToCandidates: [],
      notSimilarToReads: [],
      notSimilarToCandidates: [],
      similarToList: listId,
      similarToFavorites: false,
    };
  }
  if (favorites) {
    return {
      similarToReads: [],
      similarToCandidates: [],
      notSimilarToReads: [],
      notSimilarToCandidates: [],
      similarToList: null,
      similarToFavorites: true,
    };
  }
  return {
    similarToReads: [],
    similarToCandidates: [],
    notSimilarToReads: [],
    notSimilarToCandidates: [],
    similarToList: null,
    similarToFavorites: false,
  };
}

export function hasAnySimilarSeeds(seeds: NormalizedSimilarSeeds): boolean {
  return (
    seeds.similarToFavorites ||
    seeds.similarToList !== null ||
    seeds.similarToReads.length > 0 ||
    seeds.similarToCandidates.length > 0 ||
    seeds.notSimilarToReads.length > 0 ||
    seeds.notSimilarToCandidates.length > 0
  );
}

export function isMultiSeedSimilar(seeds: NormalizedSimilarSeeds): boolean {
  return (
    seeds.similarToReads.length + seeds.similarToCandidates.length > 1 ||
    seeds.notSimilarToReads.length + seeds.notSimilarToCandidates.length > 0
  );
}

export function formatSimilarSeedsKey(seeds: NormalizedSimilarSeeds): string {
  if (seeds.similarToFavorites) {
    return "favorites";
  }
  if (seeds.similarToList !== null) {
    return `list:${seeds.similarToList}`;
  }
  if (isMultiSeedSimilar(seeds)) {
    return `blend:r=${seeds.similarToReads.join(",")};c=${seeds.similarToCandidates.join(",")};nr=${seeds.notSimilarToReads.join(",")};nc=${seeds.notSimilarToCandidates.join(",")}`;
  }
  if (seeds.similarToReads.length === 1) {
    return `read:${seeds.similarToReads[0]}`;
  }
  if (seeds.similarToCandidates.length === 1) {
    return `candidate:${seeds.similarToCandidates[0]}`;
  }
  return "";
}
