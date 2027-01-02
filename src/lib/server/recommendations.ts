import { normalizeAudioMinutes } from "#lib/audio-duration.js";
import { normalizeBookFormat, type BookFormat } from "#lib/book-format.js";
import {
  normalizeMuteRuleLabelText,
  type PersonalRuleLabel,
} from "#lib/muted-authors.js";
import { isSafePreviewUrl } from "#lib/openlibrary-availability.js";
import { normalizeContributorCredit } from "#lib/reading-history-metadata.js";
import {
  normalizeCountry,
  normalizeOriginalLanguage,
} from "#lib/world-coverage.js";
import {
  normalizeImprint,
  normalizePublisher,
} from "#lib/publisher-metadata.js";
import {
  MAX_SETTING_PERIODS,
  MAX_SETTING_PLACES,
  normalizeSettingFacets,
} from "#lib/setting-facets.js";
import {
  normalizeAcquiredAt,
  normalizeAcquisitionSource,
  normalizeCopyCondition,
  normalizeDeaccessionedAt,
  normalizeDisposalProceeds,
  normalizeDispositionStatus,
  normalizeInventoryStatus,
  normalizeLastVerifiedAt,
  normalizePurchasePrice,
  normalizeRecommendedBy,
  normalizeReplacementValue,
  normalizeShelfLocation,
  type CopyCondition,
  type DispositionStatus,
  type InventoryStatus,
} from "#lib/shelf-acquisition.js";
import {
  normalizeDnfAffectsTaste,
  normalizeDnfReason,
  normalizeDnfStoppedAt,
  type DnfReason,
} from "#lib/dnf-reasons.js";
import {
  normalizeDeferReason,
  normalizeDeferReturnStatus,
  normalizeDeferUntil,
  type DeferReason,
  type DeferReturnStatus,
} from "#lib/deferrals.js";
import { normalizeBookLoan, type BookLoan } from "#lib/book-loans.js";
import { normalizeLibrarrProblem, type LibrarrProblem } from "#lib/librarr.js";
import { normalizeBookAwards, type BookAward } from "#lib/book-awards.js";
import {
  normalizeBookCompanionLinks,
  type BookCompanionLink,
} from "#lib/book-companion-links.js";
import {
  normalizeBookComponents,
  type BookComponent,
} from "#lib/book-components.js";
import { normalizeBookCopies, type BookCopy } from "#lib/book-copies.js";
import {
  normalizeCallNumber,
  normalizeDdc,
  normalizeLcc,
} from "#lib/call-numbers.js";
import {
  normalizeMoods,
  normalizePace,
  type BookMood,
  type BookPace,
} from "#lib/mood-pace.js";
import { normalizePersonalTags } from "#lib/personal-tags.js";
import {
  normalizeCandidateChallengePrompts,
  type CandidateChallengePrompt,
} from "#lib/reading-challenges.js";
import { normalizeShortlistPosition } from "#lib/shortlist-picker.js";
import {
  parseSemanticSearchMeta,
  type SemanticSearchMeta,
} from "#lib/semantic-search.js";

export type {
  SearchMode,
  SemanticSearchFallbackReason,
  SemanticSearchMeta,
} from "#lib/semantic-search.js";
export { parseSemanticSearchMeta };

export type Recommendation = {
  id: number;
  recommendation_run_id?: string | null;
  title: string;
  author: string;
  description: string;
  cover_url: string;
  source_url: string;
  release_date: string | null;
  date_kind: string;
  first_publication_year?: number | null;
  page_count?: number | null;
  genres: string[];
  genre_groups?: string[];
  series_label?: string | null;
  series_name?: string | null;
  series_volume?: string | null;
  is_standalone?: boolean;
  is_series_starter?: boolean;
  series_continuation?: boolean;
  series_context?: string | null;
  known_author?: boolean;
  score: number;
  metadata_confidence?: number | null;
  explanation: string[];
  status: string;
  saved_at?: string | null;
  source_id?: number | null;
  source_name: string | null;
  source_enabled?: boolean;
  source_filter_eligible?: boolean;
  quality_status?: string | null;
  isbn13?: string | null;
  isbn10?: string | null;
  note?: string;
  content_warnings?: string | null;
  matched_content_warnings?: string[];
  matched_personal_labels?: PersonalRuleLabel[];
  tags?: string[];
  owned?: boolean;
  book_format?: BookFormat | null;
  narrator?: string | null;
  translator?: string | null;
  original_language?: string | null;
  country?: string | null;
  publisher?: string | null;
  imprint?: string | null;
  setting_places?: string[];
  setting_periods?: string[];
  opening_sentence?: string | null;
  preview_url?: string | null;
  audio_minutes?: number | null;
  shelf_location?: string | null;
  work_ddc?: string | null;
  work_lcc?: string | null;
  ddc?: string | null;
  lcc?: string | null;
  call_number?: string | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
  replacement_value?: string | null;
  copy_condition?: CopyCondition | null;
  inventory_status?: InventoryStatus | null;
  last_verified_at?: string | null;
  disposition_status?: DispositionStatus | null;
  deaccessioned_at?: string | null;
  disposal_proceeds?: string | null;
  recommended_by?: string | null;
  moods?: BookMood[];
  pace?: BookPace | null;
  active_loan?: BookLoan | null;
  librarr_problem?: LibrarrProblem | null;
  awards?: BookAward[];
  copies?: BookCopy[];
  copy_count?: number;
  components?: BookComponent[];
  companion_links?: BookCompanionLink[];
  shortlist_position?: number | null;
  dnf_reason?: DnfReason | null;
  affects_taste?: boolean | null;
  dnf_stopped_at?: string | null;
  defer_until?: string | null;
  defer_reason?: DeferReason | null;
  defer_return_status?: DeferReturnStatus | null;
  series_held?: boolean;
  held_series_key?: string;
  challenge_prompts?: CandidateChallengePrompt[];
};

export type PageBook = {
  id: number;
  recommendation_run_id: string;
  title: string;
  author: string;
  cover_url: string;
  source_url: string;
  source_id: number | null;
  source_name: string | null;
  source_enabled: boolean;
  source_filter_eligible?: boolean;
  quality_status: string | null;
  published_on: string | null;
  published_kind: string;
  first_publication_year: number | null;
  page_count: number | null;
  genres: string[];
  genre_groups?: string[];
  series_label: string | null;
  series_name: string | null;
  series_volume: string | null;
  is_standalone: boolean;
  is_series_starter?: boolean;
  series_continuation: boolean;
  series_context: string | null;
  known_author: boolean;
  score: number;
  metadata_confidence: number | null;
  synopsis: string;
  explanation: string[];
  reason: string;
  status: string;
  isbn13?: string | null;
  isbn10?: string | null;
  note: string;
  content_warnings: string | null;
  matched_content_warnings: string[];
  matched_personal_labels: PersonalRuleLabel[];
  tags: string[];
  owned: boolean;
  book_format: BookFormat | null;
  narrator: string | null;
  translator: string | null;
  original_language: string | null;
  country: string | null;
  publisher: string | null;
  imprint: string | null;
  setting_places: string[];
  setting_periods: string[];
  opening_sentence?: string | null;
  preview_url?: string | null;
  audio_minutes: number | null;
  shelf_location: string | null;
  work_ddc?: string | null;
  work_lcc?: string | null;
  ddc?: string | null;
  lcc?: string | null;
  call_number?: string | null;
  acquisition_source: string | null;
  acquired_at: string | null;
  purchase_price: string | null;
  replacement_value?: string | null;
  copy_condition: CopyCondition | null;
  inventory_status: InventoryStatus | null;
  last_verified_at: string | null;
  disposition_status?: DispositionStatus | null;
  deaccessioned_at?: string | null;
  disposal_proceeds?: string | null;
  recommended_by: string | null;
  moods: BookMood[];
  pace: BookPace | null;
  active_loan: BookLoan | null;
  librarr_problem?: LibrarrProblem | null;
  awards: BookAward[];
  copies?: BookCopy[];
  copy_count?: number;
  components?: BookComponent[];
  companion_links?: BookCompanionLink[];
  saved_at?: string | null;
  shortlist_position?: number | null;
  dnf_reason?: DnfReason | null;
  affects_taste?: boolean | null;
  dnf_stopped_at?: string | null;
  defer_until?: string | null;
  defer_reason?: DeferReason | null;
  defer_return_status?: DeferReturnStatus | null;
  series_held?: boolean;
  held_series_key?: string;
  challenge_prompts?: CandidateChallengePrompt[];
};

const SERIES_TAG_PREFIX = /^series\s*:\s*/i;
const NYT_TAG_PREFIX = /^nyt\s*:/i;
const UNABRIDGED_SUFFIX = /\s*\(\s*unabridged\s*\)\s*$/i;
const SERIES_WORD_TO_NUMBER: Record<string, string> = {
  one: "1",
  first: "1",
  i: "1",
  two: "2",
  second: "2",
  ii: "2",
  three: "3",
  third: "3",
  iii: "3",
  four: "4",
  fourth: "4",
  iv: "4",
  five: "5",
  fifth: "5",
  v: "5",
  six: "6",
  sixth: "6",
  vi: "6",
  seven: "7",
  seventh: "7",
  vii: "7",
  eight: "8",
  eighth: "8",
  viii: "8",
  nine: "9",
  ninth: "9",
  ix: "9",
  ten: "10",
  tenth: "10",
  x: "10",
  eleven: "11",
  twelve: "12",
  thirteen: "13",
  fourteen: "14",
  fifteen: "15",
  sixteen: "16",
  seventeen: "17",
  eighteen: "18",
  nineteen: "19",
  twenty: "20",
  "twenty one": "21",
  "twenty two": "22",
  "twenty three": "23",
  "twenty four": "24",
  "twenty five": "25",
  "twenty six": "26",
  "twenty seven": "27",
  "twenty eight": "28",
  "twenty nine": "29",
};
const SERIES_NOUNS = new Set([
  "series",
  "saga",
  "trilogy",
  "duology",
  "quartet",
  "quintet",
  "cycle",
  "chronicles",
  "chronicle",
  "sequence",
]);
const GENERIC_SERIES_PLACEHOLDERS = new Set([
  ...SERIES_NOUNS,
  "book",
  "books",
  "vol",
  "vols",
  "volume",
  "volumes",
]);
const SMALL_TITLE_WORDS = new Set([
  "a",
  "an",
  "and",
  "as",
  "at",
  "by",
  "for",
  "from",
  "in",
  "into",
  "nor",
  "of",
  "on",
  "or",
  "the",
  "to",
  "with",
]);
const SERIES_NUMBER_SOURCE =
  "(?:\\d+(?:\\.\\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty(?:\\s*-\\s*(?:one|two|three|four|five|six|seven|eight|nine))?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|i{1,3}|iv|vi{0,3}|ix|x)";

const PARENTHETICAL_SERIES_RE = new RegExp(
  `^(?<base>.+?)\\s*\\(\\s*(?:(?<series>[^()]*?)(?:\\s*[,;:\\-–—]\\s*|\\s+))?(?:#\\s*(?<hashNum>\\d+(?:\\.\\d+)?)|\\b(?<unit>book|vol(?:ume)?\\.?)\\s+#?\\s*(?<unitNum>${SERIES_NUMBER_SOURCE}))\\s*\\)\\s*$`,
  "i",
);
const AUDIO_SERIES_RE = new RegExp(
  `^(?<base>.+?)(?:\\s*:\\s*|\\s+(?:-|–|—)\\s+)(?<series>[^:]+?),\\s*(?<unit>book|vol(?:ume)?\\.?)\\s+#?\\s*(?<num>${SERIES_NUMBER_SOURCE})\\s*$`,
  "i",
);
const COLON_BOOK_OF_SERIES_RE = new RegExp(
  `^(?<base>.+?)(?:\\s*:\\s*|\\s+(?:-|–|—)\\s+)(?<unit>book|vol(?:ume)?\\.?)\\s+#?\\s*(?<num>${SERIES_NUMBER_SOURCE})\\s+of\\s+(?<series>[^:()]+?)\\s*$`,
  "i",
);
const BARE_TRAILING_VOLUME_RE = new RegExp(
  `^(?<base>.+?)(?:\\s*[,;:\\-–—]\\s*|\\s+)(?:#\\s*(?<hashNum>\\d+(?:\\.\\d+)?)|\\b(?<unit>book|vol(?:ume)?\\.?)\\s+#?\\s*(?<unitNum>${SERIES_NUMBER_SOURCE}))\\s*$`,
  "i",
);
const TRAILING_PAREN_RE = /^(.*?)\s*\(([^()]+)\)\s*$/;

function canonicalPart(value: string): string {
  return value
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[^a-z0-9\s]+/gi, " ")
    .trim()
    .replace(/\s+/g, " ");
}

function withoutLeadingArticle(value: string): string {
  const words = value.split(" ").filter(Boolean);
  if (words.length >= 2 && (words[0] === "a" || words[0] === "an" || words[0] === "the")) {
    return words.slice(1).join(" ");
  }
  return value;
}

function normalizeSeriesNumber(raw: string | undefined): string | null {
  const text = (raw ?? "").normalize("NFKC").trim().toLowerCase();
  if (!text) return null;
  if (/^\d+$/.test(text)) return String(Number.parseInt(text, 10));
  if (/^\d+\.\d+$/.test(text)) {
    const [intPart, fracPart] = text.split(".");
    const trimmedFrac = fracPart.replace(/0+$/, "");
    return trimmedFrac
      ? `${Number.parseInt(intPart, 10)}.${trimmedFrac}`
      : String(Number.parseInt(intPart, 10));
  }
  return SERIES_WORD_TO_NUMBER[canonicalPart(text)] ?? null;
}

export function formatSeriesLabelText(rawName: string): string {
  let text = rawName
    .normalize("NFKC")
    .trim()
    .replace(SERIES_TAG_PREFIX, "")
    .replace(/_/g, " ")
    .replace(/\s+/g, " ")
    .replace(/^[\s,;|_/-]+|[\s,;|_/-]+$/g, "");
  if (!text) return "";
  let words = text.split(" ");
  if (words.length >= 2 && words[words.length - 1].toLowerCase() === "series") {
    words = words.slice(0, -1);
    text = words.join(" ");
  }
  const hasAlpha = /[A-Za-zÀ-ÖØ-öø-ÿ]/.test(text);
  if (hasAlpha && (text === text.toLowerCase() || text === text.toUpperCase())) {
    text = words
      .map((word, idx) => {
        const lower = word.toLowerCase();
        if (idx > 0 && idx < words.length - 1 && SMALL_TITLE_WORDS.has(lower)) {
          return lower;
        }
        return word.replace(
          /[A-Za-zÀ-ÖØ-öø-ÿ]+/g,
          (segment) => segment.slice(0, 1).toUpperCase() + segment.slice(1).toLowerCase(),
        );
      })
      .join(" ");
  }
  return text.slice(0, 96).trim();
}

function parseTitleSeriesInfo(rawTitle: string): {
  seriesName: string;
  volume: string | null;
  volumeUnit: "vol" | "book" | "#";
} {
  let cleaned = (rawTitle ?? "").normalize("NFKC").trim();
  while (cleaned) {
    const next = cleaned.replace(UNABRIDGED_SUFFIX, "").trim();
    if (next === cleaned) break;
    cleaned = next;
  }
  if (!cleaned) {
    return { seriesName: "", volume: null, volumeUnit: "#" };
  }

  for (const pattern of [
    PARENTHETICAL_SERIES_RE,
    AUDIO_SERIES_RE,
    COLON_BOOK_OF_SERIES_RE,
    BARE_TRAILING_VOLUME_RE,
  ]) {
    const match = pattern.exec(cleaned);
    if (!match?.groups) continue;
    const baseRaw = (match.groups.base ?? "").trim();
    const seriesRaw = (match.groups.series ?? "").trim();
    const volume = normalizeSeriesNumber(
      match.groups.hashNum ?? match.groups.unitNum ?? match.groups.num,
    );
    if (!baseRaw || !volume) continue;
    const rawUnit = (match.groups.unit ?? "#").trim().toLowerCase().replace(/\.$/, "");
    const volumeUnit: "vol" | "book" | "#" = rawUnit.startsWith("vol")
      ? "vol"
      : rawUnit === "book"
        ? "book"
        : "#";
    const seriesClean = GENERIC_SERIES_PLACEHOLDERS.has(canonicalPart(seriesRaw))
      ? ""
      : seriesRaw;
    return { seriesName: seriesClean, volume, volumeUnit };
  }

  const parenMatch = TRAILING_PAREN_RE.exec(cleaned);
  if (parenMatch) {
    const baseCore = withoutLeadingArticle(canonicalPart(parenMatch[1]));
    const parenRaw = parenMatch[2].trim();
    const parenCore = withoutLeadingArticle(canonicalPart(parenRaw));
    const parenWords = parenCore.split(" ").filter(Boolean);
    const repeatedBase =
      Boolean(baseCore && parenCore) &&
      (parenCore === baseCore ||
        (parenWords.length >= 2 &&
          SERIES_NOUNS.has(parenWords[parenWords.length - 1]) &&
          parenWords.slice(0, -1).join(" ") === baseCore));
    const explicitSeriesNoun =
      parenWords.length >= 2 &&
      SERIES_NOUNS.has(parenWords[parenWords.length - 1]) &&
      !/\b(?:edition|collector|archive|classics?|translation|translated|novel|memoir|stories)\b/i.test(
        parenRaw,
      );
    if (repeatedBase || explicitSeriesNoun) {
      return { seriesName: parenRaw, volume: null, volumeUnit: "#" };
    }
  }

  return { seriesName: "", volume: null, volumeUnit: "#" };
}

function normalizeGenresAndSeries(
  title: string,
  rawGenres: readonly string[] | undefined,
  explicitLabel?: string | null,
  explicitSeriesName?: string | null,
  explicitSeriesVolume?: string | null,
  explicitIsStandalone?: boolean,
): {
  genres: string[];
  series_label: string | null;
  series_name: string | null;
  series_volume: string | null;
  is_standalone: boolean;
} {
  const genres: string[] = [];
  const rawSeriesTags: string[] = [];
  for (const entry of rawGenres ?? []) {
    const text = String(entry ?? "").trim();
    if (!text) continue;
    if (SERIES_TAG_PREFIX.test(text)) {
      rawSeriesTags.push(text);
      continue;
    }
    if (NYT_TAG_PREFIX.test(text)) {
      continue;
    }
    genres.push(text);
  }

  const titleInfo = parseTitleSeriesInfo(title);
  let tagSeriesName = "";
  let tagVolume: string | null = null;
  for (const rawTag of rawSeriesTags) {
    const body = rawTag.replace(SERIES_TAG_PREFIX, "").trim();
    const tagInfo = parseTitleSeriesInfo(body);
    if (tagInfo.volume && (tagInfo.seriesName || body)) {
      tagSeriesName = formatSeriesLabelText(tagInfo.seriesName || body.replace(/(?:[,;:\-–—]|\s)+(?:#\s*\d+|(?:book|vol(?:ume)?\.?)\s+#?\s*\S+)\s*$/i, ""));
      tagVolume = tagInfo.volume;
      break;
    }
    const formatted = formatSeriesLabelText(body);
    if (formatted) {
      tagSeriesName = formatted;
      break;
    }
  }

  const parsedSeriesDisplay = formatSeriesLabelText(titleInfo.seriesName) || tagSeriesName;
  const parsedVolume = titleInfo.volume ?? tagVolume;
  const trimmedExplicitLabel =
    typeof explicitLabel === "string" ? explicitLabel.trim() : "";
  const trimmedExplicitName =
    typeof explicitSeriesName === "string" ? explicitSeriesName.trim() : "";
  const trimmedExplicitVolume =
    typeof explicitSeriesVolume === "string" ? explicitSeriesVolume.trim() : "";

  let fallbackNameFromExplicitLabel: string | null = null;
  let fallbackVolumeFromExplicitLabel: string | null = null;
  if (trimmedExplicitLabel && !trimmedExplicitName && !parsedSeriesDisplay) {
    const labelVolumeMatch = trimmedExplicitLabel.match(/^(.+?)\s+#\s*([0-9]+(?:\.[0-9]+)?)$/);
    if (labelVolumeMatch) {
      fallbackNameFromExplicitLabel = labelVolumeMatch[1].trim() || null;
      fallbackVolumeFromExplicitLabel = labelVolumeMatch[2].trim() || null;
    } else if (!/^(?:book|vol\.?|volume|part)\s+[0-9ivxlcdm]+(?:\.[0-9]+)?$/i.test(trimmedExplicitLabel)) {
      fallbackNameFromExplicitLabel = trimmedExplicitLabel;
    }
  }

  const series_name =
    trimmedExplicitName ||
    parsedSeriesDisplay ||
    fallbackNameFromExplicitLabel ||
    null;
  const series_volume =
    trimmedExplicitVolume ||
    parsedVolume ||
    fallbackVolumeFromExplicitLabel ||
    null;

  let series_label: string | null = trimmedExplicitLabel || null;
  if (!series_label) {
    if (series_name && series_volume) {
      series_label = `${series_name} #${series_volume}`;
    } else if (series_volume) {
      const prefix = titleInfo.volumeUnit === "vol" ? "Vol." : "Book";
      series_label = `${prefix} ${series_volume}`;
    } else if (series_name) {
      series_label = series_name;
    }
  }

  const is_standalone =
    typeof explicitIsStandalone === "boolean"
      ? explicitIsStandalone
      : series_label === null && series_name === null && series_volume === null;

  return { genres, series_label, series_name, series_volume, is_standalone };
}

const publicUrl = (value: string) => {
  try {
    const parsed = new URL(value);
    return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : "";
  } catch {
    return "";
  }
};

const MIN_PUBLICATION_YEAR = 1000;
const MAX_PUBLICATION_YEAR = 2100;

const normalizeFirstPublicationYear = (value: unknown): number | null =>
  typeof value === "number" &&
  Number.isSafeInteger(value) &&
  value >= MIN_PUBLICATION_YEAR &&
  value <= MAX_PUBLICATION_YEAR
    ? value
    : null;

const normalizePageCount = (value: unknown): number | null =>
  typeof value === "number" && Number.isInteger(value) && value > 0
    ? value
    : null;

export function toPageBook(book: Recommendation): PageBook {
  const { genres, series_label, series_name, series_volume, is_standalone } =
    normalizeGenresAndSeries(
      book.title,
      book.genres,
      book.series_label,
      book.series_name,
      book.series_volume,
      book.is_standalone,
    );
  const series_context =
    typeof book.series_context === "string" && book.series_context.trim()
      ? book.series_context.trim()
      : null;
  return {
    id: book.id,
    recommendation_run_id: book.recommendation_run_id ?? "",
    title: book.title,
    author: book.author,
    cover_url: publicUrl(book.cover_url),
    source_url: publicUrl(book.source_url),
    source_id: book.source_id ?? null,
    source_name: book.source_name ?? null,
    source_enabled: book.source_enabled !== false,
    ...(typeof book.source_filter_eligible === "boolean"
      ? { source_filter_eligible: book.source_filter_eligible }
      : {}),
    quality_status: book.quality_status ?? null,
    published_on: book.release_date,
    published_kind: book.date_kind,
    first_publication_year: normalizeFirstPublicationYear(
      book.first_publication_year,
    ),
    page_count: normalizePageCount(book.page_count),
    genres,
    genre_groups: book.genre_groups ?? [],
    series_label,
    series_name,
    series_volume,
    is_standalone,
    ...(typeof book.is_series_starter === "boolean"
      ? { is_series_starter: book.is_series_starter }
      : {}),
    series_continuation: book.series_continuation === true,
    series_context,
    known_author: book.known_author === true,
    score: book.score,
    metadata_confidence: book.metadata_confidence ?? null,
    synopsis: book.description,
    explanation: [...book.explanation],
    reason: book.explanation.join(" · "),
    status: book.status,
    ...(typeof book.isbn13 === "string"
      ? { isbn13: book.isbn13.trim() || null }
      : book.isbn13 === null
        ? { isbn13: null }
        : {}),
    ...(typeof book.isbn10 === "string"
      ? { isbn10: book.isbn10.trim() || null }
      : book.isbn10 === null
        ? { isbn10: null }
        : {}),
    note: typeof book.note === "string" ? book.note : "",
    content_warnings:
      typeof book.content_warnings === "string" && book.content_warnings.trim()
        ? book.content_warnings.trim()
        : null,
    matched_content_warnings: Array.isArray(book.matched_content_warnings)
      ? book.matched_content_warnings.filter(
          (entry): entry is string => typeof entry === "string" && entry.trim().length > 0,
        )
      : [],
    matched_personal_labels: Array.isArray(book.matched_personal_labels)
      ? book.matched_personal_labels
          .filter(
            (entry): entry is PersonalRuleLabel =>
              Boolean(
                entry &&
                  typeof entry === "object" &&
                  (entry.kind === "author" ||
                    entry.kind === "series" ||
                    entry.kind === "genre") &&
                  typeof entry.key === "string" &&
                  entry.key.trim().length > 0 &&
                  typeof entry.name === "string" &&
                  typeof entry.label === "string",
              ),
          )
          .map((entry) => ({
            kind: entry.kind,
            key: entry.key.trim(),
            name: entry.name.trim() || entry.key.trim(),
            label:
              normalizeMuteRuleLabelText(entry.label) ||
              entry.name.trim() ||
              entry.key.trim(),
          }))
      : [],
    tags: normalizePersonalTags(book.tags),
    owned: book.owned === true,
    book_format: normalizeBookFormat(book.book_format),
    narrator: normalizeContributorCredit(book.narrator),
    translator: normalizeContributorCredit(book.translator),
    original_language: normalizeOriginalLanguage(book.original_language),
    country: normalizeCountry(book.country),
    publisher: normalizePublisher(book.publisher),
    imprint: normalizeImprint(book.imprint),
    setting_places: normalizeSettingFacets(book.setting_places, MAX_SETTING_PLACES),
    setting_periods: normalizeSettingFacets(book.setting_periods, MAX_SETTING_PERIODS),
    opening_sentence:
      typeof book.opening_sentence === "string" && book.opening_sentence.trim()
        ? book.opening_sentence.trim().slice(0, 1500)
        : null,
    preview_url: isSafePreviewUrl(book.preview_url)
      ? book.preview_url.trim()
      : null,
    audio_minutes: normalizeAudioMinutes(book.audio_minutes),
    shelf_location: normalizeShelfLocation(book.shelf_location),
    work_ddc: normalizeDdc(book.work_ddc),
    work_lcc: normalizeLcc(book.work_lcc),
    ddc: normalizeDdc(book.ddc),
    lcc: normalizeLcc(book.lcc),
    call_number: normalizeCallNumber(book.call_number),
    acquisition_source: normalizeAcquisitionSource(book.acquisition_source),
    acquired_at: normalizeAcquiredAt(book.acquired_at),
    purchase_price: normalizePurchasePrice(book.purchase_price),
    replacement_value: normalizeReplacementValue(book.replacement_value),
    copy_condition: normalizeCopyCondition(book.copy_condition),
    inventory_status: normalizeInventoryStatus(book.inventory_status),
    last_verified_at: normalizeLastVerifiedAt(book.last_verified_at),
    disposition_status: normalizeDispositionStatus(book.disposition_status),
    deaccessioned_at: normalizeDeaccessionedAt(book.deaccessioned_at),
    disposal_proceeds: normalizeDisposalProceeds(book.disposal_proceeds),
    recommended_by: normalizeRecommendedBy(book.recommended_by),
    moods: normalizeMoods(book.moods),
    pace: normalizePace(book.pace),
    active_loan: normalizeBookLoan(book.active_loan),
    ...(book.librarr_problem
      ? { librarr_problem: normalizeLibrarrProblem(book.librarr_problem) }
      : {}),
    awards: normalizeBookAwards(book.awards),
    copies: normalizeBookCopies(book.copies),
    copy_count: normalizeBookCopies(book.copies).length,
    components: normalizeBookComponents(book.components),
    companion_links: normalizeBookCompanionLinks(book.companion_links),
    ...(book.shortlist_position !== undefined
      ? { shortlist_position: normalizeShortlistPosition(book.shortlist_position) }
      : {}),
    ...(typeof book.saved_at === "string"
      ? { saved_at: book.saved_at.trim() || null }
      : book.saved_at === null
        ? { saved_at: null }
        : {}),
    ...(book.dnf_reason !== undefined
      ? { dnf_reason: normalizeDnfReason(book.dnf_reason) }
      : {}),
    ...(book.affects_taste !== undefined
      ? { affects_taste: normalizeDnfAffectsTaste(book.affects_taste) }
      : {}),
    ...(book.dnf_stopped_at !== undefined
      ? { dnf_stopped_at: normalizeDnfStoppedAt(book.dnf_stopped_at) }
      : {}),
    ...(book.defer_until !== undefined
      ? { defer_until: normalizeDeferUntil(book.defer_until) }
      : {}),
    ...(book.defer_reason !== undefined
      ? { defer_reason: normalizeDeferReason(book.defer_reason) }
      : {}),
    ...(book.defer_return_status !== undefined
      ? { defer_return_status: normalizeDeferReturnStatus(book.defer_return_status) }
      : {}),
    ...(book.series_held === true ? { series_held: true } : {}),
    ...(book.held_series_key ? { held_series_key: book.held_series_key } : {}),
    ...(book.challenge_prompts !== undefined
      ? {
          challenge_prompts: normalizeCandidateChallengePrompts(
            book.challenge_prompts,
          ),
        }
      : {}),
  };
}

export type SimilarAnchorSeed = {
  entity_type: "read" | "candidate";
  entity_id: number;
  title: string;
  author: string;
  cache_status: "cached" | "uncached" | "not_found";
};

export type SimilarAnchor = {
  entity_type: "read" | "candidate" | "list" | "blend" | "favorites";
  entity_id: number;
  title: string;
  author: string;
  cache_status: "cached" | "uncached" | "not_found";
  seed_count?: number;
  total_seed_count?: number;
  positive_anchors?: SimilarAnchorSeed[];
  negative_anchors?: SimilarAnchorSeed[];
};

export type RecommendationsPagePayload = {
  items: PageBook[];
  has_more: boolean;
  recommendation_run_id: string;
  similar_anchor?: SimilarAnchor | null;
  semantic_search?: SemanticSearchMeta | null;
};

export type UpstreamRecommendationsPage =
  | Recommendation[]
  | {
      items?: Recommendation[];
      has_more?: boolean;
      recommendation_run_id?: string;
      similar_anchor?: SimilarAnchor | null;
      semantic_search?: SemanticSearchMeta | null;
    };

function parseSimilarAnchorSeedList(raw: unknown): SimilarAnchorSeed[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const parsed: SimilarAnchorSeed[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const obj = entry as Record<string, unknown>;
    const entityType =
      obj.entity_type === "read" || obj.entity_type === "candidate"
        ? obj.entity_type
        : null;
    const entityId =
      typeof obj.entity_id === "number" &&
      Number.isSafeInteger(obj.entity_id) &&
      obj.entity_id > 0
        ? obj.entity_id
        : null;
    const cacheStatus =
      obj.cache_status === "cached" ||
      obj.cache_status === "uncached" ||
      obj.cache_status === "not_found"
        ? obj.cache_status
        : null;
    if (!entityType || entityId === null || !cacheStatus) continue;
    parsed.push({
      entity_type: entityType,
      entity_id: entityId,
      title: typeof obj.title === "string" ? obj.title : "",
      author: typeof obj.author === "string" ? obj.author : "",
      cache_status: cacheStatus,
    });
  }
  return parsed;
}

export function parseSimilarAnchor(raw: unknown): SimilarAnchor | null {
  let candidate: unknown = raw;
  if (typeof candidate === "string") {
    const trimmed = candidate.trim();
    if (!trimmed) return null;
    try {
      candidate = JSON.parse(trimmed);
    } catch {
      return null;
    }
  }
  if (!candidate || typeof candidate !== "object") return null;
  const obj = candidate as Record<string, unknown>;
  const entityType =
    obj.entity_type === "read" ||
    obj.entity_type === "candidate" ||
    obj.entity_type === "list" ||
    obj.entity_type === "blend" ||
    obj.entity_type === "favorites"
      ? obj.entity_type
      : null;
  const entityId =
    typeof obj.entity_id === "number" &&
    Number.isSafeInteger(obj.entity_id) &&
    (entityType === "favorites" ? obj.entity_id >= 0 : obj.entity_id > 0)
      ? obj.entity_id
      : null;
  const cacheStatus =
    obj.cache_status === "cached" ||
    obj.cache_status === "uncached" ||
    obj.cache_status === "not_found"
      ? obj.cache_status
      : null;
  if (!entityType || entityId === null || !cacheStatus) return null;
  const seedCount =
    typeof obj.seed_count === "number" &&
    Number.isSafeInteger(obj.seed_count) &&
    obj.seed_count >= 0
      ? obj.seed_count
      : undefined;
  const totalSeedCount =
    typeof obj.total_seed_count === "number" &&
    Number.isSafeInteger(obj.total_seed_count) &&
    obj.total_seed_count >= 0
      ? obj.total_seed_count
      : undefined;
  const positiveAnchors = parseSimilarAnchorSeedList(obj.positive_anchors);
  const negativeAnchors = parseSimilarAnchorSeedList(obj.negative_anchors);
  return {
    entity_type: entityType,
    entity_id: entityId,
    title: typeof obj.title === "string" ? obj.title : "",
    author: typeof obj.author === "string" ? obj.author : "",
    cache_status: cacheStatus,
    ...(seedCount !== undefined ? { seed_count: seedCount } : {}),
    ...(totalSeedCount !== undefined
      ? { total_seed_count: totalSeedCount }
      : {}),
    ...(positiveAnchors !== undefined
      ? { positive_anchors: positiveAnchors }
      : {}),
    ...(negativeAnchors !== undefined
      ? { negative_anchors: negativeAnchors }
      : {}),
  };
}

export function toRecommendationsPage(options: {
  data: UpstreamRecommendationsPage;
  headers: Pick<Headers, "get">;
  limit: number;
}): RecommendationsPagePayload {
  const { data, headers, limit } = options;
  const isEnvelope = !Array.isArray(data);
  const rawItems = Array.isArray(data)
    ? data
    : Array.isArray(data.items)
      ? data.items
      : [];
  const headerHasMore = headers.get("x-bookward-has-more")?.trim().toLowerCase();
  const hasMore =
    headerHasMore === "true"
      ? true
      : headerHasMore === "false"
        ? false
        : isEnvelope && typeof data.has_more === "boolean"
          ? data.has_more
          : rawItems.length >= limit;
  const headerRunId = headers.get("x-bookward-recommendation-run")?.trim() ?? "";
  const envelopeRunId = isEnvelope ? (data.recommendation_run_id?.trim() ?? "") : "";
  const similarAnchor =
    parseSimilarAnchor(headers.get("x-bookward-similar-anchor")) ??
    (isEnvelope ? parseSimilarAnchor(data.similar_anchor) : null);
  const semanticSearch =
    parseSemanticSearchMeta(headers.get("x-bookward-semantic-search")) ??
    (isEnvelope ? parseSemanticSearchMeta(data.semantic_search) : null);
  const sliced = rawItems.slice(0, limit);
  const hasEligibleExposure = sliced.some((item) => item.status === "recommended");
  const fallbackRunId = hasEligibleExposure ? headerRunId || envelopeRunId : "";
  const items = sliced.map((item) => {
    const recommendationRunId =
      item.status === "recommended"
        ? item.recommendation_run_id?.trim() || fallbackRunId
        : item.status === "saved" || item.status === "imported"
          ? item.recommendation_run_id?.trim() || ""
          : "";
    return toPageBook({ ...item, recommendation_run_id: recommendationRunId });
  });
  const recommendationRunId = hasEligibleExposure
    ? fallbackRunId ||
      items.find((item) => item.status === "recommended" && item.recommendation_run_id)
        ?.recommendation_run_id ||
      ""
    : "";
  return {
    items,
    has_more: hasMore,
    recommendation_run_id: recommendationRunId,
    ...(similarAnchor ? { similar_anchor: similarAnchor } : {}),
    ...(semanticSearch ? { semantic_search: semanticSearch } : {}),
  };
}
