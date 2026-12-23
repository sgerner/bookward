import { formatAudioDuration } from "./audio-duration.js";
import { formatBookFormatLabel, type BookFormat } from "./book-format.js";
import {
  formatLoanBadgeText,
  formatLoanDueText,
  getLoanUrgency,
  type BookLoan,
  type LoanUrgency,
} from "./book-loans.js";
import {
  formatMoodLabel,
  formatPaceLabel,
  normalizeMoods,
  normalizePace,
  type BookMood,
  type BookPace,
} from "./mood-pace.js";
import {
  estimateBookFinishTime,
  formatEstimatedDuration,
  formatPlaybackSpeed,
  normalizeReadingSpeedPreferences,
  type ReadingSpeedPreferences,
} from "./reading-time.js";

export const MIN_COMPARE_BOOKS = 2;
export const MAX_COMPARE_BOOKS = 4;

export type ComparableBook = {
  id: number;
  title: string;
  author: string;
  cover_url?: string | null;
  score?: number | null;
  explanation?: readonly string[] | null;
  reason?: string | null;
  page_count?: number | null;
  audio_minutes?: number | null;
  book_format?: BookFormat | null;
  genres?: readonly string[] | null;
  moods?: readonly BookMood[] | null;
  pace?: BookPace | null;
  series_label?: string | null;
  series_name?: string | null;
  series_volume?: string | null;
  is_standalone?: boolean | null;
  series_continuation?: boolean | null;
  series_context?: string | null;
  content_warnings?: string | null;
  matched_content_warnings?: readonly string[] | null;
  owned?: boolean | null;
  active_loan?: Pick<BookLoan, "direction" | "counterparty" | "due_at"> | null;
  recommended_by?: string | null;
  shortlist_position?: number | null;
};

export type BookComparisonEntry = {
  id: number;
  title: string;
  author: string;
  coverUrl: string;
  shortlistPosition: number | null;
  isPinnedFirst: boolean;
  fitScoreLabel: string;
  fitScoreValue: number | null;
  explanationItems: string[];
  explanationFallback: string | null;
  pageCountLabel: string | null;
  audioDurationLabel: string | null;
  estimatedReadTimeLabel: string | null;
  estimatedListenTimeLabel: string | null;
  estimatedFinishMinutes: number | null;
  formatLabel: string | null;
  lengthFallback: string | null;
  moodLabels: string[];
  paceLabel: string | null;
  moodPaceFallback: string | null;
  genres: string[];
  genresFallback: string | null;
  matchedContentWarnings: string[];
  contentWarningsText: string | null;
  contentWarningsFallback: string | null;
  seriesStatusLabel: string;
  seriesContext: string | null;
  isSeriesContinuation: boolean;
  ownershipLabel: string;
  loanBadgeText: string | null;
  loanDueText: string | null;
  loanUrgency: LoanUrgency;
  recommenderLabel: string;
  hasRecommender: boolean;
};

export function canCompareBookCount(count: number): boolean {
  return (
    Number.isInteger(count) &&
    count >= MIN_COMPARE_BOOKS &&
    count <= MAX_COMPARE_BOOKS
  );
}

/**
 * Resolves selected book entries in shortlist order, deduplicated and capped
 * at MAX_COMPARE_BOOKS.
 */
export function resolveComparedBooks<T extends { id: number }>(
  shortlistBooks: readonly T[],
  selectedIds: ReadonlySet<number> | readonly number[],
): T[] {
  const idSet =
    selectedIds instanceof Set ? selectedIds : new Set<number>(selectedIds);
  if (idSet.size === 0) return [];
  const resolved: T[] = [];
  const seen = new Set<number>();
  for (const book of shortlistBooks) {
    if (!idSet.has(book.id) || seen.has(book.id)) continue;
    seen.add(book.id);
    resolved.push(book);
    if (resolved.length >= MAX_COMPARE_BOOKS) break;
  }
  return resolved;
}

/**
 * Filters compared book IDs down to books still present in the shortlist,
 * preserving shortlist order.
 */
export function pruneComparedBookIds(
  comparedIds: readonly number[],
  shortlistBooks: ReadonlyArray<{ id: number }>,
): number[] {
  return resolveComparedBooks(shortlistBooks, comparedIds).map(
    (book) => book.id,
  );
}

export function formatFitScore(score: number | null | undefined): {
  value: number | null;
  label: string;
} {
  if (typeof score !== "number" || !Number.isFinite(score)) {
    return { value: null, label: "Not scored" };
  }
  const rounded = Math.round(score);
  return { value: rounded, label: `${rounded} / 100` };
}

export function formatMatchExplanation(
  explanation: readonly string[] | null | undefined,
  reason: string | null | undefined,
): { items: string[]; fallback: string | null } {
  const cleaned = (explanation ?? [])
    .map((entry) => (typeof entry === "string" ? entry.trim() : ""))
    .filter(Boolean);
  if (cleaned.length > 0) {
    return { items: cleaned, fallback: null };
  }
  const trimmedReason = typeof reason === "string" ? reason.trim() : "";
  if (trimmedReason) {
    return { items: [trimmedReason], fallback: null };
  }
  return { items: [], fallback: "No match notes yet" };
}

export function formatLengthAndFormat(
  book: Pick<ComparableBook, "page_count" | "audio_minutes" | "book_format">,
  speedPreferences?: Partial<ReadingSpeedPreferences> | null,
): {
  pageCountLabel: string | null;
  audioDurationLabel: string | null;
  estimatedReadTimeLabel: string | null;
  estimatedListenTimeLabel: string | null;
  estimatedFinishMinutes: number | null;
  formatLabel: string | null;
  fallback: string | null;
} {
  const normalizedSpeed = normalizeReadingSpeedPreferences(speedPreferences);
  const estimate = estimateBookFinishTime(book, normalizedSpeed);
  const pageCount =
    typeof book.page_count === "number" &&
    Number.isFinite(book.page_count) &&
    book.page_count > 0
      ? Math.round(book.page_count)
      : null;
  const pageCountLabel =
    pageCount !== null
      ? `${pageCount.toLocaleString("en-US")} ${pageCount === 1 ? "page" : "pages"}`
      : null;
  const audioFormatted = formatAudioDuration(book.audio_minutes);
  const audioDurationLabel = audioFormatted ? `${audioFormatted} audio` : null;
  const estimatedReadFormatted = formatEstimatedDuration(
    estimate.readingMinutes,
  );
  const estimatedReadTimeLabel = estimatedReadFormatted
    ? `~${estimatedReadFormatted} read`
    : null;
  const estimatedListenFormatted = formatEstimatedDuration(
    estimate.listeningMinutes,
  );
  const estimatedListenTimeLabel = estimatedListenFormatted
    ? `~${estimatedListenFormatted} at ${formatPlaybackSpeed(normalizedSpeed.audioPlaybackSpeed)}`
    : null;
  const formatFormatted = formatBookFormatLabel(book.book_format);
  const formatLabel = formatFormatted || null;
  const fallback =
    !pageCountLabel && !audioDurationLabel && !formatLabel
      ? "Length and format not listed"
      : null;
  return {
    pageCountLabel,
    audioDurationLabel,
    estimatedReadTimeLabel,
    estimatedListenTimeLabel,
    estimatedFinishMinutes: estimate.effectiveMinutes,
    formatLabel,
    fallback,
  };
}

export function formatMoodsAndPace(
  book: Pick<ComparableBook, "moods" | "pace">,
): {
  moodLabels: string[];
  paceLabel: string | null;
  fallback: string | null;
} {
  const moodLabels = normalizeMoods(book.moods)
    .map((mood) => formatMoodLabel(mood))
    .filter(Boolean);
  const paceFormatted = formatPaceLabel(normalizePace(book.pace));
  const paceLabel = paceFormatted || null;
  const fallback =
    moodLabels.length === 0 && !paceLabel ? "Moods and pace not set" : null;
  return { moodLabels, paceLabel, fallback };
}

export function formatGenres(genres: readonly string[] | null | undefined): {
  items: string[];
  fallback: string | null;
} {
  const seen = new Set<string>();
  const items: string[] = [];
  for (const raw of genres ?? []) {
    if (typeof raw !== "string") continue;
    const trimmed = raw.trim();
    if (!trimmed) continue;
    const key = trimmed.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    items.push(trimmed);
  }
  return {
    items,
    fallback: items.length === 0 ? "No genres listed" : null,
  };
}

export function formatContentWarnings(
  book: Pick<ComparableBook, "content_warnings" | "matched_content_warnings">,
): {
  matched: string[];
  text: string | null;
  fallback: string | null;
} {
  const seen = new Set<string>();
  const matched: string[] = [];
  for (const raw of book.matched_content_warnings ?? []) {
    if (typeof raw !== "string") continue;
    const trimmed = raw.trim();
    if (!trimmed) continue;
    const key = trimmed.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    matched.push(trimmed);
  }
  const text =
    typeof book.content_warnings === "string" && book.content_warnings.trim()
      ? book.content_warnings.trim()
      : null;
  const fallback =
    matched.length === 0 && !text ? "None listed" : null;
  return { matched, text, fallback };
}

export function formatSeriesStatus(
  book: Pick<
    ComparableBook,
    | "series_label"
    | "series_name"
    | "series_volume"
    | "is_standalone"
    | "series_continuation"
    | "series_context"
  >,
): {
  label: string;
  context: string | null;
  isContinuation: boolean;
} {
  const labelFromField =
    typeof book.series_label === "string" ? book.series_label.trim() : "";
  const seriesName =
    typeof book.series_name === "string" ? book.series_name.trim() : "";
  const seriesVolume =
    typeof book.series_volume === "string" ? book.series_volume.trim() : "";
  const context =
    typeof book.series_context === "string" && book.series_context.trim()
      ? book.series_context.trim()
      : null;
  const isContinuation = Boolean(book.series_continuation);

  if (labelFromField) {
    return { label: labelFromField, context, isContinuation };
  }
  if (seriesName) {
    return {
      label: seriesVolume ? `${seriesName} #${seriesVolume}` : seriesName,
      context,
      isContinuation,
    };
  }
  if (book.is_standalone) {
    return { label: "Standalone", context, isContinuation: false };
  }
  return { label: "Standalone / not in a series", context, isContinuation: false };
}

export function formatOwnershipAndLoan(
  book: Pick<ComparableBook, "owned" | "active_loan">,
  today?: string,
): {
  ownershipLabel: string;
  loanBadgeText: string | null;
  loanDueText: string | null;
  loanUrgency: LoanUrgency;
} {
  const ownershipLabel = book.owned ? "Owned" : "Not owned";
  if (!book.active_loan) {
    return {
      ownershipLabel,
      loanBadgeText: null,
      loanDueText: null,
      loanUrgency: "normal",
    };
  }
  const loanBadgeText = formatLoanBadgeText(book.active_loan);
  const dueRaw = formatLoanDueText(book.active_loan, today);
  const loanDueText = dueRaw || null;
  const loanUrgency = getLoanUrgency(book.active_loan, today);
  return {
    ownershipLabel,
    loanBadgeText,
    loanDueText,
    loanUrgency,
  };
}

export function formatRecommender(
  recommendedBy: string | null | undefined,
): { label: string; hasRecommender: boolean } {
  const trimmed =
    typeof recommendedBy === "string" ? recommendedBy.trim() : "";
  if (!trimmed) {
    return { label: "Not specified", hasRecommender: false };
  }
  return { label: trimmed, hasRecommender: true };
}

export function formatBookComparison(
  book: ComparableBook,
  options: {
    shortlistPosition?: number | null;
    today?: string;
    speedPreferences?: Partial<ReadingSpeedPreferences> | null;
  } = {},
): BookComparisonEntry {
  const score = formatFitScore(book.score);
  const explanation = formatMatchExplanation(book.explanation, book.reason);
  const length = formatLengthAndFormat(book, options.speedPreferences);
  const moodPace = formatMoodsAndPace(book);
  const genres = formatGenres(book.genres);
  const warnings = formatContentWarnings(book);
  const series = formatSeriesStatus(book);
  const ownership = formatOwnershipAndLoan(book, options.today);
  const recommender = formatRecommender(book.recommended_by);

  const explicitPosition =
    typeof book.shortlist_position === "number" &&
    Number.isInteger(book.shortlist_position) &&
    book.shortlist_position >= 1
      ? book.shortlist_position
      : null;
  const resolvedPosition =
    typeof options.shortlistPosition === "number" &&
    Number.isInteger(options.shortlistPosition) &&
    options.shortlistPosition >= 1
      ? options.shortlistPosition
      : explicitPosition;

  return {
    id: book.id,
    title: book.title,
    author: book.author,
    coverUrl: typeof book.cover_url === "string" ? book.cover_url.trim() : "",
    shortlistPosition: resolvedPosition,
    isPinnedFirst: resolvedPosition === 1 && explicitPosition === 1,
    fitScoreLabel: score.label,
    fitScoreValue: score.value,
    explanationItems: explanation.items,
    explanationFallback: explanation.fallback,
    pageCountLabel: length.pageCountLabel,
    audioDurationLabel: length.audioDurationLabel,
    estimatedReadTimeLabel: length.estimatedReadTimeLabel,
    estimatedListenTimeLabel: length.estimatedListenTimeLabel,
    estimatedFinishMinutes: length.estimatedFinishMinutes,
    formatLabel: length.formatLabel,
    lengthFallback: length.fallback,
    moodLabels: moodPace.moodLabels,
    paceLabel: moodPace.paceLabel,
    moodPaceFallback: moodPace.fallback,
    genres: genres.items,
    genresFallback: genres.fallback,
    matchedContentWarnings: warnings.matched,
    contentWarningsText: warnings.text,
    contentWarningsFallback: warnings.fallback,
    seriesStatusLabel: series.label,
    seriesContext: series.context,
    isSeriesContinuation: series.isContinuation,
    ownershipLabel: ownership.ownershipLabel,
    loanBadgeText: ownership.loanBadgeText,
    loanDueText: ownership.loanDueText,
    loanUrgency: ownership.loanUrgency,
    recommenderLabel: recommender.label,
    hasRecommender: recommender.hasRecommender,
  };
}
