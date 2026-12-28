import type { BookFormat } from "#lib/book-format.js";
import type { ReadCompletion } from "#lib/components/reader/types.js";
import { canonicalIsbn } from "#lib/reading-history-metadata.js";

export type DuplicateMatchReason =
  | "isbn"
  | "verified_work_id"
  | "exact_identity"
  | "subtitle_variant";

export type DuplicateReadCounts = {
  completions: number;
  quotes: number;
  custom_lists: number;
  loans: number;
  active_loans: number;
  active_holds?: number;
  challenge_prompts: number;
  recommendation_outcomes: number;
};

export type DuplicateReadCandidate = {
  id: number;
  title: string;
  author: string;
  additional_authors: string;
  isbn: string | null;
  rating: number | null;
  read_at: string | null;
  source: string;
  created_at: string | null;
  review: string;
  page_count: number | null;
  tags: string[];
  owned: boolean;
  book_format: BookFormat | null;
  narrator?: string | null;
  translator?: string | null;
  content_warnings: string | null;
  exclude_from_recommendations: boolean;
  verified_work_id: string | null;
  has_verified_metadata: boolean;
  counts: DuplicateReadCounts;
};

export type DuplicateGroup = {
  cluster_id: string;
  match_reason: DuplicateMatchReason;
  match_reasons: DuplicateMatchReason[];
  default_keeper_id: number;
  has_active_loan_conflict: boolean;
  reads: DuplicateReadCandidate[];
};

export type DuplicateScanResponse = {
  groups: DuplicateGroup[];
  total_groups: number;
  dismissed_pairs_count: number;
};

export type MergeReadOverrides = {
  title?: string;
  author?: string;
  rating?: number | null;
  review?: string;
  page_count?: number | null;
  isbn?: string | null;
  book_format?: BookFormat | null;
  owned?: boolean;
  exclude_from_recommendations?: boolean;
  content_warnings?: string | null;
  narrator?: string | null;
  translator?: string | null;
  audio_minutes?: number | null;
};

export type MergeReadRequest = MergeReadOverrides & {
  keeper_id: number;
  absorbed_ids: number[];
};

export type MergeReadSummary = {
  completions_moved: number;
  completions_deduplicated: number;
  quotes_moved: number;
  quotes_deduplicated: number;
  custom_lists_moved: number;
  custom_lists_merged: number;
  loans_moved: number;
  challenge_prompts_moved: number;
  recommendation_outcomes_moved: number;
  association_evidence_moved: number;
};

export type MergeReadResponse = {
  merged: {
    id: number;
    title: string;
    author: string;
    additional_authors: string;
    isbn: string | null;
    rating: number | null;
    read_at: string | null;
    source: string;
    created_at: string;
    review: string;
    exclude_from_recommendations: boolean;
    tags: string[];
    owned: boolean;
    book_format: BookFormat | null;
    narrator?: string | null;
    translator?: string | null;
    audio_minutes?: number | null;
    content_warnings: string | null;
    completions: ReadCompletion[];
  };
  absorbed_ids: number[];
  summary: MergeReadSummary;
  job_id: string | null;
};

export type CombinedMergePreview = {
  title: string;
  author: string;
  rating: number | null;
  isbn: string | null;
  page_count: number | null;
  book_format: BookFormat | null;
  owned: boolean;
  exclude_from_recommendations: boolean;
  tags: string[];
  review: string;
  totalCompletions: number;
  totalQuotes: number;
  totalCustomLists: number;
  totalLoans: number;
  activeLoanCount: number;
  totalChallengePrompts: number;
  hasActiveLoanConflict: boolean;
};

const MATCH_REASON_LABELS: Record<DuplicateMatchReason, string> = {
  isbn: "Matching ISBN",
  verified_work_id: "Same verified work",
  exact_identity: "Matching title & author",
  subtitle_variant: "Subtitle variant",
};

export function duplicateMatchReasonLabel(reason: DuplicateMatchReason): string {
  return MATCH_REASON_LABELS[reason] ?? "Possible duplicate";
}

function selectMergedPageCount(
  ordered: readonly DuplicateReadCandidate[],
  targetIsbn: string | null,
): number | null {
  if (ordered.length === 0) return null;
  const targetCanonical = canonicalIsbn(targetIsbn);
  if (targetCanonical) {
    for (const entry of ordered) {
      if (
        entry.page_count !== null &&
        canonicalIsbn(entry.isbn) === targetCanonical
      ) {
        return entry.page_count;
      }
    }
    const keeper = ordered[0];
    if (!canonicalIsbn(keeper.isbn) && keeper.page_count !== null) {
      return keeper.page_count;
    }
    return null;
  }
  if (ordered.every((entry) => !canonicalIsbn(entry.isbn))) {
    return (
      ordered.find((entry) => entry.page_count !== null)?.page_count ?? null
    );
  }
  const keeper = ordered[0];
  if (!canonicalIsbn(keeper.isbn) && keeper.page_count !== null) {
    return keeper.page_count;
  }
  return null;
}

export function computeCombinedMergePreview(
  group: DuplicateGroup,
  keeperId: number,
): CombinedMergePreview {
  const keeper =
    group.reads.find((entry) => entry.id === keeperId) ?? group.reads[0];
  const absorbed = group.reads.filter((entry) => entry.id !== keeper.id);
  const ordered = [keeper, ...absorbed];

  const seenTags = new Set<string>();
  const combinedTags: string[] = [];
  for (const entry of ordered) {
    for (const tag of entry.tags ?? []) {
      const key = tag.trim().toLowerCase();
      if (!key || seenTags.has(key)) continue;
      seenTags.add(key);
      combinedTags.push(tag.trim());
    }
  }

  const bestRating =
    ordered.find((entry) => entry.rating !== null)?.rating ?? null;
  const bestIsbn =
    ordered.find((entry) => Boolean(entry.isbn?.trim()))?.isbn ?? null;
  const bestPageCount = selectMergedPageCount(ordered, bestIsbn);
  const bestFormat =
    ordered.find((entry) => entry.book_format !== null)?.book_format ?? null;
  const bestReview =
    ordered.find((entry) => Boolean(entry.review?.trim()))?.review ?? "";

  let totalCompletions = 0;
  let totalQuotes = 0;
  let totalCustomLists = 0;
  let totalLoans = 0;
  let activeLoanCount = 0;
  let totalChallengePrompts = 0;

  for (const entry of ordered) {
    totalCompletions += entry.counts.completions;
    totalQuotes += entry.counts.quotes;
    totalCustomLists += entry.counts.custom_lists;
    totalLoans += entry.counts.loans;
    activeLoanCount += entry.counts.active_loans;
    totalChallengePrompts += entry.counts.challenge_prompts;
  }

  return {
    title: keeper.title,
    author: keeper.author,
    rating: bestRating,
    isbn: bestIsbn,
    page_count: bestPageCount,
    book_format: bestFormat,
    owned: ordered.some((entry) => entry.owned),
    exclude_from_recommendations: keeper.exclude_from_recommendations,
    tags: combinedTags,
    review: bestReview,
    totalCompletions,
    totalQuotes,
    totalCustomLists,
    totalLoans,
    activeLoanCount,
    totalChallengePrompts,
    hasActiveLoanConflict: activeLoanCount > 1,
  };
}
