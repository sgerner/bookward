<script lang="ts">
  import { enhance } from "$app/forms";
  import { goto } from "$app/navigation";
  import { page } from "$app/state";
  import { onDestroy, onMount, tick, untrack } from "svelte";
  import { fade, fly, slide } from "svelte/transition";
  import {
    ArrowRight,
    Bell,
    Bookmark,
    BookOpen,
    Check,
    Clock,
    Compass,
    Copy,
    Database,
    Download,
    ExternalLink,
    KeyRound,
    Library,
    Link2,
    Mail,
    MessageCircle,
    RefreshCw,
    Rss,
    Search,
    Send,
    Settings2,
    Sparkles,
    Tag,
    Trash,
    TriangleAlert,
    Upload,
    UserCheck,
    VolumeX,
    X,
    AlarmClock,
  } from "@lucide/svelte";
  import { SNOOZE_MONTHS_CHOICES, normalizeSnoozeMonths, snoozeLengthLabel } from "#lib/deferrals.js";
  import {
    MAX_MUTE_RULE_LABEL_TEXT_LENGTH,
    getMuteRuleMode,
    normalizeMuteRuleLabelText,
    type MuteRuleMode,
  } from "#lib/muted-authors.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import SegmentedTabs from "#lib/components/SegmentedTabs.svelte";
  import StarRating from "#lib/components/StarRating.svelte";
  import StarRatingBadge from "#lib/components/StarRatingBadge.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import SwitchControl from "#lib/components/SwitchControl.svelte";
  import CustomFieldsManager from "./CustomFieldsManager.svelte";
  import type { CustomFieldDefinition } from "#lib/custom-fields.js";
  import {
    formatQuoteLocationBadge,
  } from "#lib/reading-history-quotes.js";
  import type { BookQuoteLocationType } from "./types.js";
  import {
    copyApiTokenText,
    type ApiTokenCopyStatus,
  } from "#lib/api-token-clipboard.js";
  import {
    DEFAULT_API_TOKEN_EXPIRATION,
    DEFAULT_API_TOKEN_SCOPE,
    formatApiTokenTimestamp,
    isApiTokenExpired,
    utcDateInputOffset,
    type ApiTokenExpirationPreset,
    type ApiTokenScope,
  } from "#lib/api-tokens.js";
  import {
    fallbackBackupStatus,
    type BackupStatus,
  } from "#lib/backup-status.js";
  import {
    buildEpubMetadataUploadFile,
    extractEpubOpfBatch,
    isEpubOrOpfFile,
  } from "#lib/epub-opf-extractor.js";
  import {
    buildCheckBookBookmarklet,
    normalizeBookmarkletOrigin,
  } from "#lib/bookmarklet.js";
  import {
    createCatalogQualityPoller,
    EMPTY_CATALOG_QUALITY,
    getQuarantinedOutageCount,
    normalizeCatalogQuality,
    shouldPollCatalogAudit,
    type CatalogQuality,
  } from "#lib/catalog-quality.js";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import {
    METADATA_TAXONOMY_CATEGORIES,
    filterAndSortTaxonomyEntries,
    findTaxonomyMergeTarget,
    formatTaxonomyImpactList,
    formatTaxonomyRenameSummary,
    formatTaxonomyUsageCounts,
    getTaxonomyCategoryConfig,
    normalizeMetadataTaxonomySummaries,
    normalizeTaxonomyValue,
    type MetadataTaxonomyEntry,
    type MetadataTaxonomyField,
    type MetadataTaxonomyRenameResult,
    type MetadataTaxonomySort,
  } from "#lib/metadata-taxonomy.js";
  import { downloadCsvTemplate } from "#lib/csv-template.js";
  import {
    canRunDigestNow,
    canTestDigestChannel,
    digestSupportedDiscoverPresets,
    formatDigestPresetSummary,
    hasSavedDigestChannelCredentials,
    hasUnsavedDigestChanges,
    isDigestSupportedPreset,
    sentDigestEditions,
    shouldShowDigestTestButton,
    visibleDigestDeliveries,
    type DigestDeliverySummary,
  } from "#lib/digest-ui.js";
  import { normalizeSavedFilterPresets } from "#lib/filter-presets.js";
  import {
    applyLlmRerankFormOverrides,
    llmCardStatus,
    llmScoringCardStatus,
    pairwiseSettingsIssue,
    resetLlmRerankOverrides,
    selectLlmCatalogProvider,
  } from "#lib/llm-rerank-ui.js";
  import {
    checkLlmRerankOfflineCompatibility,
    normalizedLlmEndpointKey,
    parseLlmRerankMode,
    type LlmRerankMode,
  } from "#lib/llm-rerank.js";
  import {
    checkEmbeddingHostGuidance,
    DEFAULT_EMBEDDING_MODELS,
    FASTEMBED_MODEL_PRESETS,
    isInProcessEmbeddingBackend,
    normalizedEmbeddingEndpointKey,
  } from "#lib/embeddings.js";
  import {
    checkLibrarrHostGuidance,
    normalizedLibrarrEndpointKey,
  } from "#lib/librarr.js";
  import {
    EXTERNAL_LINK_STARTERS,
    MAX_EXTERNAL_LINK_LABEL_LENGTH,
    MAX_EXTERNAL_LINK_TEMPLATES,
    MAX_EXTERNAL_LINK_URL_LENGTH,
    type ExternalLinkStarter,
    type ExternalLinkTemplate,
  } from "#lib/external-links.js";
  import { formatLlmCatalogStatus } from "#lib/live-status.js";
  import {
    MAX_PERSONAL_TAG_LENGTH,
    normalizePersonalTag,
    normalizePersonalTagSummaries,
    type PersonalTagSummary,
    type TagDeleteResult,
    type TagRenameResult,
  } from "#lib/personal-tags.js";
  import type { DecisionFilter, View } from "#lib/page-state.js";
  import { SETTINGS_TABS, type SettingsTab } from "#lib/settings-tabs.js";
  import type RemoveReadModalType from "./RemoveReadModal.svelte";
  import {
    deriveRecentReads,
    type DateOverridePatch,
  } from "#lib/reading-history-dates.js";
  import { formatReadContributors } from "#lib/reading-history-metadata.js";
  import {
    getOrCreateReadingHistoryCacheEntry,
    getSharedDateSession,
    getSharedRatingSession,
    subscribeCachedReadingHistoryItems,
  } from "./shared-rating-session.js";
  import type {
    FormState,
    MediaType,
    OptimisticFactory,
    PageHistoryItem,
    PageProfile,
    ReaderPageData,
    RemoveReadBookItem,
    ReadingHistoryItem,
    SetPendingFn,
  } from "./types.js";

  type LlmModelItem = {
    id: string;
    name: string;
  };

  type LlmCatalogProvider = {
    id: string;
    name: string;
    api: string;
    npm: string;
    models: Array<LlmModelItem>;
  };

  let {
    data,
    profile,
    history,
    formState = null,
    backupStatus = $bindable<BackupStatus | null>(null),
    catalogQuality = $bindable<CatalogQuality>(EMPTY_CATALOG_QUALITY),
    hasLoadedCatalogQuality = $bindable<boolean>(false),
    digestDeliveries = $bindable<DigestDeliverySummary[] | null>(null),
    historyHydrated = true,
    historyHydrationError = "",
    onRetryHistoryHydration,
    activeView,
    activeTab = $bindable("library"),
    sessionKey,
    readingHistoryCacheKey,
    profileHeaders,
    librarrUrl,
    librarrConnected,
    configuredLibrarrMediaType,
    optimisticLibrarr,
    revealedApiToken,
    apiTokenCopyStatus = $bindable<ApiTokenCopyStatus | null>(null),
    revealedFeedToken = null,
    feedTokenCopyStatus = $bindable<ApiTokenCopyStatus | null>(null),
    setPending,
    isPending,
    onOptimisticMuteAuthor,
    onOptimisticUnmuteAuthor,
    onOptimisticMuteSeries,
    onOptimisticUnmuteSeries,
    onOptimisticMuteGenre,
    onOptimisticUnmuteGenre,
    onOptimisticAddContentWarning,
    onOptimisticRemoveContentWarning,
    onOptimisticSetContentWarningMode,
    go,
    announceActionSuccess,
    announceActionError,
    onHistoryItemRated,
    onRequestRemoveRead,
    onPersonalTagsMutated,
    onMetadataTaxonomyMutated,
    onCustomFieldDefinitionsChange,
    onOpenFindDuplicates,
    beginScoreMutation,
    onScoreJobQueued,
    catalogAuditJobRunning = false,
    onCatalogAuditCompleted,
    restoreFenced = false,
    restoreFenceDetail = "",
    backupRecoverySection = $bindable<HTMLElement | null>(null),
    onRegisterCatalogPoller,
    motionDuration,
    motionDelay,
  }: {
    data: ReaderPageData;
    profile: PageProfile;
    history: PageHistoryItem[];
    formState?: FormState;
    backupStatus?: BackupStatus | null;
    catalogQuality?: CatalogQuality;
    hasLoadedCatalogQuality?: boolean;
    digestDeliveries?: DigestDeliverySummary[] | null;
    historyHydrated?: boolean;
    historyHydrationError?: string;
    onRetryHistoryHydration?: () => void;
    activeView: View;
    activeTab?: SettingsTab;
    sessionKey: object;
    readingHistoryCacheKey: object;
    profileHeaders: Record<string, string>;
    librarrUrl: string;
    librarrConnected: boolean;
    configuredLibrarrMediaType: MediaType;
    optimisticLibrarr: OptimisticFactory;
    revealedApiToken: string | null;
    apiTokenCopyStatus?: ApiTokenCopyStatus | null;
    revealedFeedToken?: string | null;
    feedTokenCopyStatus?: ApiTokenCopyStatus | null;
    setPending: SetPendingFn;
    isPending: (key: string) => boolean;
    onOptimisticMuteAuthor?: (
      author: string,
      closeMenu?: () => void,
      options?: { mode?: MuteRuleMode; label_text?: string | null },
    ) => OptimisticFactory;
    onOptimisticUnmuteAuthor?: (key: string, bannerKey?: string) => OptimisticFactory;
    onOptimisticMuteSeries?: (
      series: string,
      author?: string | null,
      closeMenu?: () => void,
      options?: { mode?: MuteRuleMode; label_text?: string | null },
    ) => OptimisticFactory;
    onOptimisticUnmuteSeries?: (key: string, bannerKey?: string) => OptimisticFactory;
    onOptimisticMuteGenre?: (
      genre: string,
      onApplied?: () => void,
      options?: { mode?: MuteRuleMode; label_text?: string | null },
    ) => OptimisticFactory;
    onOptimisticUnmuteGenre?: (key: string, bannerKey?: string) => OptimisticFactory;
    onOptimisticAddContentWarning?: (term: string, onApplied?: () => void) => OptimisticFactory;
    onOptimisticRemoveContentWarning?: (key: string) => OptimisticFactory;
    onOptimisticSetContentWarningMode?: (mode: "flag" | "hide") => OptimisticFactory;
    go: (view: View, nextDecisionFilter?: DecisionFilter) => void;
    announceActionSuccess: (message: string) => void;
    announceActionError: (message: string) => void;
    onHistoryItemRated?: (id: number, rating: number | null) => void;
    onRequestRemoveRead?: (request: {
      item: RemoveReadBookItem;
      surface: "recent";
      listIds: number[];
      opener: HTMLElement;
      modalComponent: typeof RemoveReadModalType;
    }) => void;
    onPersonalTagsMutated?: (
      mutation:
        | { kind: "rename"; result: TagRenameResult }
        | { kind: "delete"; result: TagDeleteResult },
    ) => void;
    onMetadataTaxonomyMutated?: (result: MetadataTaxonomyRenameResult) => void;
    onCustomFieldDefinitionsChange?: (
      definitions: CustomFieldDefinition[],
    ) => void;
    onOpenFindDuplicates?: () => void;
    beginScoreMutation?: (actionKey: string) => {
      seq: number;
      finish: () => void;
    };
    onScoreJobQueued?: (
      actionKey: string,
      payload: unknown,
      trackedSeq?: number,
    ) => void;
    catalogAuditJobRunning?: boolean;
    onCatalogAuditCompleted: () => Promise<void> | void;
    restoreFenced?: boolean;
    restoreFenceDetail?: string;
    backupRecoverySection?: HTMLElement | null;
    onRegisterCatalogPoller?: (
      controls: { reset: () => void; abortInFlight: () => void } | null,
    ) => void;
    motionDuration: (duration: number) => number;
    motionDelay: (index: number, step?: number) => number;
  } = $props();

  // A restore in progress locks everything except Backup.
  const visibleTab = $derived<SettingsTab>(restoreFenced ? "backup" : activeTab);

  const ratingSession = untrack(() => getSharedRatingSession(sessionKey));

  type PersonalTagSort = "most-books" | "alphabetical" | "least-books";
  let personalTags = $state<PersonalTagSummary[]>([]);
  let personalTagsState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let personalTagsError = $state("");
  let personalTagsStatus = $state("");
  let personalTagFilterQuery = $state("");
  let personalTagSort = $state<PersonalTagSort>("most-books");
  let editingTagKey = $state<string | null>(null);
  let renameTagDraft = $state("");
  let renameTagError = $state("");
  let deletingTagKey = $state<string | null>(null);
  let deleteTagError = $state("");
  let personalTagMutating = $state(false);
  let personalTagsLoadGeneration = 0;
  let personalTagsLoadedSession: object | null = null;
  let lastCsvImportForTags: unknown = null;

  const filteredPersonalTags = $derived.by(() => {
    const query = personalTagFilterQuery.trim().toLowerCase();
    const matching = query
      ? personalTags.filter((entry) => entry.tag.toLowerCase().includes(query))
      : personalTags.slice();
    matching.sort((left, right) => {
      if (personalTagSort === "alphabetical") {
        return left.tag.localeCompare(right.tag, undefined, {
          sensitivity: "base",
        });
      }
      if (personalTagSort === "least-books") {
        if (left.total_count !== right.total_count) {
          return left.total_count - right.total_count;
        }
        return left.tag.localeCompare(right.tag, undefined, {
          sensitivity: "base",
        });
      }
      if (left.total_count !== right.total_count) {
        return right.total_count - left.total_count;
      }
      if (left.preset_count !== right.preset_count) {
        return right.preset_count - left.preset_count;
      }
      if (left.smart_list_count !== right.smart_list_count) {
        return right.smart_list_count - left.smart_list_count;
      }
      return left.tag.localeCompare(right.tag, undefined, {
        sensitivity: "base",
      });
    });
    return matching;
  });

  function findMergeTarget(
    sourceTag: string,
    draftValue: string,
  ): PersonalTagSummary | null {
    const cleaned = normalizePersonalTag(draftValue);
    if (!cleaned) return null;
    const targetKey = cleaned.toLowerCase();
    const sourceKey = sourceTag.toLowerCase();
    if (targetKey === sourceKey) return null;
    return (
      personalTags.find((entry) => entry.tag.toLowerCase() === targetKey) ??
      null
    );
  }

  function formatTagUsageCounts(entry: PersonalTagSummary): string {
    const parts = [
      `${entry.read_count} ${entry.read_count === 1 ? "read" : "reads"}`,
      `${entry.shortlist_count} shortlist`,
    ];
    if (entry.preset_count > 0) {
      parts.push(
        `${entry.preset_count} ${entry.preset_count === 1 ? "saved view" : "saved views"}`,
      );
    }
    if (entry.smart_list_count > 0) {
      parts.push(
        `${entry.smart_list_count} ${entry.smart_list_count === 1 ? "smart list" : "smart lists"}`,
      );
    }
    return parts.join(" · ");
  }

  function formatTagImpactList(entry: PersonalTagSummary): string {
    const parts: string[] = [];
    if (entry.read_count > 0) {
      parts.push(
        `${entry.read_count} ${entry.read_count === 1 ? "read" : "reads"}`,
      );
    }
    if (entry.shortlist_count > 0) {
      parts.push(
        `${entry.shortlist_count} ${entry.shortlist_count === 1 ? "shortlist book" : "shortlist books"}`,
      );
    }
    if (entry.preset_count > 0) {
      parts.push(
        `${entry.preset_count} ${entry.preset_count === 1 ? "saved view" : "saved views"}`,
      );
    }
    if (entry.smart_list_count > 0) {
      parts.push(
        `${entry.smart_list_count} ${entry.smart_list_count === 1 ? "smart list" : "smart lists"}`,
      );
    }
    if (parts.length === 0) return "0 books";
    if (parts.length === 1) return parts[0];
    if (parts.length === 2) return `${parts[0]} and ${parts[1]}`;
    return `${parts.slice(0, -1).join(", ")}, and ${parts.at(-1)}`;
  }

  let libraryExportFormat = $state<
    "csv" | "json" | "html" | "markdown_zip" | "ics" | "reading_calendar" | null
  >(null);
  let libraryExportError = $state("");
  let markdownPkmPreset = $state<"obsidian" | "logseq" | "minimal">("obsidian");
  let markdownFilenamePattern = $state<"title" | "author_title" | "year_title">("title");
  let markdownFolderLayout = $state<"status" | "flat">("status");

  async function downloadLibraryExport(
    format: "csv" | "json" | "html" | "markdown_zip" | "ics" | "reading_calendar",
  ) {
    if (typeof window === "undefined" || libraryExportFormat !== null) return;
    libraryExportFormat = format;
    libraryExportError = "";
    const endpoint =
      format === "reading_calendar"
        ? "/api/export/reading-calendar"
        : format === "ics"
          ? "/api/export/upcoming-releases?scope=all"
          : format === "markdown_zip"
            ? `/api/export/library?format=markdown_zip&pkm_preset=${encodeURIComponent(markdownPkmPreset)}&filename_pattern=${encodeURIComponent(markdownFilenamePattern)}&folder_layout=${encodeURIComponent(markdownFolderLayout)}`
            : `/api/export/library?format=${format}`;
    const fallbackErrorMessage =
      format === "reading_calendar"
        ? "Could not export your reading calendar as an iCalendar (.ics) file. Please try again in a moment."
        : format === "ics"
          ? "Could not export upcoming releases as an iCalendar (.ics) file. Please try again in a moment."
          : format === "html"
            ? "Could not export your library as an offline HTML catalog. Please try again in a moment."
            : format === "markdown_zip"
              ? "Could not export your library as a Markdown vault (.zip). Please try again in a moment."
              : `Could not export your library as ${format.toUpperCase()}. Please try again in a moment.`;
    try {
      const response = await fetch(endpoint, {
        headers: { ...profileHeaders },
      });
      if (!response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          message?: unknown;
          detail?: unknown;
        };
        throw new Error(payloadErrorMessage(payload, fallbackErrorMessage));
      }
      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") ?? "";
      const filenameMatch = /filename="?([^";]+)"?/i.exec(disposition);
      const fallbackDate = new Date().toISOString().slice(0, 10);
      const fallbackFilename =
        format === "reading_calendar"
          ? `bookward-reading-calendar-${fallbackDate}.ics`
          : format === "ics"
            ? `bookward-upcoming-releases-${fallbackDate}.ics`
            : format === "markdown_zip"
              ? `bookward-library-${fallbackDate}.zip`
              : `bookward-library-${fallbackDate}.${format}`;
      const filename = filenameMatch?.[1]?.trim() || fallbackFilename;
      if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
        const objectUrl = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = objectUrl;
        link.download = filename;
        link.style.display = "none";
        document.body.appendChild(link);
        try {
          link.click();
        } finally {
          link.remove();
          URL.revokeObjectURL(objectUrl);
        }
      }
    } catch (error) {
      libraryExportError = clientFetchErrorMessage(error, fallbackErrorMessage);
    } finally {
      libraryExportFormat = null;
    }
  }

  async function loadPersonalTags(options: { force?: boolean } = {}) {
    if (typeof window === "undefined") return;
    if (
      !options.force &&
      personalTagsLoadedSession === sessionKey &&
      (personalTagsState === "ready" || personalTagsState === "loading")
    ) {
      return;
    }
    const generation = ++personalTagsLoadGeneration;
    const capturedSession = sessionKey;
    personalTagsLoadedSession = capturedSession;
    personalTagsState = "loading";
    personalTagsError = "";
    try {
      const response = await fetch("/api/tags", {
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as {
        tags?: PersonalTagSummary[];
        message?: string;
        detail?: string;
      };
      if (
        generation !== personalTagsLoadGeneration ||
        capturedSession !== sessionKey
      ) {
        return;
      }
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Personal tags could not be loaded."),
        );
      }
      personalTags = normalizePersonalTagSummaries(payload.tags);
      personalTagsState = "ready";
    } catch (error) {
      if (
        generation !== personalTagsLoadGeneration ||
        capturedSession !== sessionKey
      ) {
        return;
      }
      personalTagsError = clientFetchErrorMessage(
        error,
        "Personal tags could not be loaded.",
      );
      personalTagsState = "error";
    }
  }

  $effect(() => {
    const currentSession = sessionKey;
    if (activeView === "settings") {
      if (personalTagsLoadedSession !== currentSession) {
        editingTagKey = null;
        deletingTagKey = null;
        renameTagDraft = "";
        renameTagError = "";
        deleteTagError = "";
        personalTagFilterQuery = "";
        void loadPersonalTags({ force: true });
      }
    }
  });

  $effect(() => {
    if (activeCsvImport && activeCsvImport !== lastCsvImportForTags) {
      lastCsvImportForTags = activeCsvImport;
      if (activeView === "settings") {
        void loadPersonalTags({ force: true });
      }
    }
  });

  async function focusPersonalTagsSection() {
    if (typeof document === "undefined") return;
    void loadPersonalTags({ force: true });
    await tick();
    const section = document.getElementById("personal-tags-settings");
    if (section) {
      section.scrollIntoView({ behavior: "smooth", block: "start" });
      const filterEl = document.getElementById("settings-personal-tags-filter");
      if (filterEl instanceof HTMLElement) {
        filterEl.focus({ preventScroll: true });
      } else {
        section.focus({ preventScroll: true });
      }
    }
  }

  async function startTagRename(entry: PersonalTagSummary) {
    if (restoreFenced || personalTagMutating) return;
    deletingTagKey = null;
    deleteTagError = "";
    editingTagKey = entry.tag.toLowerCase();
    renameTagDraft = entry.tag;
    renameTagError = "";
    await tick();
    const input = document.getElementById("personal-tag-rename-input");
    if (input instanceof HTMLInputElement) {
      input.focus();
      input.select();
    }
  }

  async function startTagDelete(entry: PersonalTagSummary) {
    if (restoreFenced || personalTagMutating) return;
    editingTagKey = null;
    renameTagDraft = "";
    renameTagError = "";
    deletingTagKey = entry.tag.toLowerCase();
    deleteTagError = "";
    await tick();
    const cancelBtn = document.querySelector<HTMLElement>(
      `[data-cancel-delete-tag="${CSS.escape(entry.tag)}"]`,
    );
    cancelBtn?.focus();
  }

  async function restoreTagManagerFocus(
    preferredTag?: string | null,
    preferredAction: "rename" | "delete" = "rename",
  ) {
    await tick();
    if (typeof document === "undefined") return;
    if (preferredTag) {
      const selector =
        preferredAction === "delete"
          ? `[data-delete-tag="${CSS.escape(preferredTag)}"]`
          : `[data-rename-tag="${CSS.escape(preferredTag)}"]`;
      const btn = document.querySelector<HTMLElement>(selector);
      if (btn) {
        btn.focus();
        return;
      }
    }
    const firstRowBtn = document.querySelector<HTMLElement>(
      "#personal-tags-settings [data-rename-tag]",
    );
    if (firstRowBtn) {
      firstRowBtn.focus();
      return;
    }
    const filterEl = document.getElementById("settings-personal-tags-filter");
    if (filterEl instanceof HTMLElement) {
      filterEl.focus();
      return;
    }
    document.getElementById("personal-tags-settings")?.focus();
  }

  function cancelTagEditor(
    tagName: string,
    mode: "rename" | "delete",
  ) {
    if (mode === "rename") {
      editingTagKey = null;
      renameTagDraft = "";
      renameTagError = "";
    } else {
      deletingTagKey = null;
      deleteTagError = "";
    }
    void restoreTagManagerFocus(tagName, mode);
  }

  async function submitTagRename(entry: PersonalTagSummary) {
    if (restoreFenced || personalTagMutating) return;
    const cleanedTo = normalizePersonalTag(renameTagDraft);
    if (!cleanedTo) {
      renameTagError = "Enter a new tag name.";
      return;
    }
    if (cleanedTo.length > MAX_PERSONAL_TAG_LENGTH) {
      renameTagError = `Each personal tag must be ${MAX_PERSONAL_TAG_LENGTH} characters or fewer.`;
      return;
    }
    if (cleanedTo === entry.tag) {
      renameTagError = "Enter a different tag name.";
      return;
    }

    personalTagMutating = true;
    renameTagError = "";
    const capturedSession = sessionKey;
    try {
      const response = await fetch("/api/tags/rename", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          from_tag: entry.tag,
          to_tag: cleanedTo,
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<TagRenameResult> & {
        message?: string;
        detail?: string;
      };
      if (capturedSession !== sessionKey) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Personal tag could not be renamed."),
        );
      }
      const normalizedResult: TagRenameResult = {
        from_tag: payload.from_tag ?? entry.tag,
        to_tag: payload.to_tag ?? cleanedTo,
        merged: Boolean(payload.merged),
        updated_reads: Number(payload.updated_reads ?? 0),
        updated_candidates: Number(payload.updated_candidates ?? 0),
        updated_shortlist: Number(payload.updated_shortlist ?? 0),
        updated_presets: Number(payload.updated_presets ?? 0),
        updated_smart_lists: Number(payload.updated_smart_lists ?? 0),
        saved_filter_presets: Array.isArray(payload.saved_filter_presets)
          ? payload.saved_filter_presets
          : [],
        tags: normalizePersonalTagSummaries(payload.tags),
      };
      personalTags = normalizedResult.tags;
      personalTagsState = "ready";
      editingTagKey = null;
      renameTagDraft = "";
      renameTagError = "";
      const message = normalizedResult.merged
        ? `Merged "${normalizedResult.from_tag}" into "${normalizedResult.to_tag}".`
        : `Renamed "${normalizedResult.from_tag}" to "${normalizedResult.to_tag}".`;
      personalTagsStatus = message;
      announceActionSuccess(message);
      onPersonalTagsMutated?.({ kind: "rename", result: normalizedResult });
      const targetEntry = normalizedResult.tags.find(
        (item) =>
          item.tag.toLowerCase() === normalizedResult.to_tag.toLowerCase(),
      );
      void restoreTagManagerFocus(targetEntry?.tag ?? null, "rename");
    } catch (error) {
      if (capturedSession !== sessionKey) return;
      const message = clientFetchErrorMessage(
        error,
        "Personal tag could not be renamed.",
      );
      renameTagError = message;
      announceActionError(message);
    } finally {
      if (capturedSession === sessionKey) {
        personalTagMutating = false;
      }
    }
  }

  async function submitTagDelete(entry: PersonalTagSummary) {
    if (restoreFenced || personalTagMutating) return;
    personalTagMutating = true;
    deleteTagError = "";
    const capturedSession = sessionKey;
    const currentVisible = filteredPersonalTags;
    const currentIndex = currentVisible.findIndex(
      (item) => item.tag.toLowerCase() === entry.tag.toLowerCase(),
    );
    const nextFocusTag =
      currentVisible[currentIndex + 1]?.tag ??
      currentVisible[currentIndex - 1]?.tag ??
      null;
    try {
      const response = await fetch("/api/tags/delete", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ tag: entry.tag }),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<TagDeleteResult> & {
        message?: string;
        detail?: string;
      };
      if (capturedSession !== sessionKey) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Personal tag could not be deleted."),
        );
      }
      const normalizedResult: TagDeleteResult = {
        tag: payload.tag ?? entry.tag,
        updated_reads: Number(payload.updated_reads ?? 0),
        updated_candidates: Number(payload.updated_candidates ?? 0),
        updated_shortlist: Number(payload.updated_shortlist ?? 0),
        updated_presets: Number(payload.updated_presets ?? 0),
        updated_smart_lists: Number(payload.updated_smart_lists ?? 0),
        saved_filter_presets: Array.isArray(payload.saved_filter_presets)
          ? payload.saved_filter_presets
          : [],
        tags: normalizePersonalTagSummaries(payload.tags),
      };
      personalTags = normalizedResult.tags;
      personalTagsState = "ready";
      deletingTagKey = null;
      deleteTagError = "";
      const message = `Deleted "${normalizedResult.tag}" from your library.`;
      personalTagsStatus = message;
      announceActionSuccess(message);
      onPersonalTagsMutated?.({ kind: "delete", result: normalizedResult });
      void restoreTagManagerFocus(nextFocusTag, "rename");
    } catch (error) {
      if (capturedSession !== sessionKey) return;
      const message = clientFetchErrorMessage(
        error,
        "Personal tag could not be deleted.",
      );
      deleteTagError = message;
      announceActionError(message);
    } finally {
      if (capturedSession === sessionKey) {
        personalTagMutating = false;
      }
    }
  }

  let taxonomyCategory = $state<MetadataTaxonomyField>("publisher");
  let taxonomyEntries = $state<MetadataTaxonomyEntry[]>([]);
  let taxonomyState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let taxonomyError = $state("");
  let taxonomyStatus = $state("");
  let taxonomyFilterQuery = $state("");
  let taxonomySort = $state<MetadataTaxonomySort>("most-books");
  let editingTaxonomyKey = $state<string | null>(null);
  let renameTaxonomyDraft = $state("");
  let renameTaxonomyError = $state("");
  let taxonomyMutating = $state(false);
  let taxonomyLoadGeneration = 0;
  let taxonomyLoadedSession: object | null = null;
  let taxonomyLoadedField: MetadataTaxonomyField | null = null;
  let lastCsvImportForTaxonomy: object | null = null;

  const activeTaxonomyCategory = $derived(
    getTaxonomyCategoryConfig(taxonomyCategory),
  );

  const filteredTaxonomyEntries = $derived.by(() =>
    filterAndSortTaxonomyEntries(
      taxonomyEntries,
      taxonomyFilterQuery,
      taxonomySort,
    ),
  );

  async function loadMetadataTaxonomy(
    field: MetadataTaxonomyField = taxonomyCategory,
    options: { force?: boolean } = {},
  ) {
    if (typeof window === "undefined") return;
    if (
      !options.force &&
      taxonomyLoadedSession === sessionKey &&
      taxonomyLoadedField === field &&
      (taxonomyState === "ready" || taxonomyState === "loading")
    ) {
      return;
    }
    const generation = ++taxonomyLoadGeneration;
    const capturedSession = sessionKey;
    taxonomyLoadedSession = capturedSession;
    taxonomyLoadedField = field;
    taxonomyState = "loading";
    taxonomyError = "";
    try {
      const response = await fetch(
        `/api/taxonomy?field=${encodeURIComponent(field)}`,
        {
          headers: { ...profileHeaders },
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        values?: MetadataTaxonomyEntry[];
        message?: string;
        detail?: string;
      };
      if (
        generation !== taxonomyLoadGeneration ||
        capturedSession !== sessionKey ||
        field !== taxonomyCategory
      ) {
        return;
      }
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Metadata taxonomy values could not be loaded.",
          ),
        );
      }
      taxonomyEntries = normalizeMetadataTaxonomySummaries(payload.values);
      taxonomyState = "ready";
    } catch (error) {
      if (
        generation !== taxonomyLoadGeneration ||
        capturedSession !== sessionKey ||
        field !== taxonomyCategory
      ) {
        return;
      }
      taxonomyError = clientFetchErrorMessage(
        error,
        "Metadata taxonomy values could not be loaded.",
      );
      taxonomyState = "error";
    }
  }

  $effect(() => {
    const currentSession = sessionKey;
    const currentField = taxonomyCategory;
    if (activeView === "settings") {
      if (
        taxonomyLoadedSession !== currentSession ||
        taxonomyLoadedField !== currentField
      ) {
        editingTaxonomyKey = null;
        renameTaxonomyDraft = "";
        renameTaxonomyError = "";
        if (taxonomyLoadedSession !== currentSession) {
          taxonomyFilterQuery = "";
          taxonomyStatus = "";
        }
        void loadMetadataTaxonomy(currentField, { force: true });
      }
    }
  });

  $effect(() => {
    if (activeCsvImport && activeCsvImport !== lastCsvImportForTaxonomy) {
      lastCsvImportForTaxonomy = activeCsvImport;
      if (activeView === "settings") {
        void loadMetadataTaxonomy(taxonomyCategory, { force: true });
      }
    }
  });

  function selectTaxonomyCategory(nextField: MetadataTaxonomyField) {
    if (nextField === taxonomyCategory) return;
    taxonomyCategory = nextField;
    editingTaxonomyKey = null;
    renameTaxonomyDraft = "";
    renameTaxonomyError = "";
    taxonomyFilterQuery = "";
    taxonomyStatus = "";
    taxonomyEntries = [];
    taxonomyState = "loading";
    taxonomyError = "";
    void loadMetadataTaxonomy(nextField, { force: true });
  }

  async function startTaxonomyRename(entry: MetadataTaxonomyEntry) {
    if (restoreFenced || taxonomyMutating) return;
    editingTaxonomyKey = entry.value.toLowerCase();
    renameTaxonomyDraft = entry.value;
    renameTaxonomyError = "";
    await tick();
    const input = document.getElementById("metadata-taxonomy-rename-input");
    if (input instanceof HTMLInputElement) {
      input.focus();
      input.select();
    }
  }

  async function restoreTaxonomyManagerFocus(preferredValue?: string | null) {
    await tick();
    if (typeof document === "undefined") return;
    if (preferredValue) {
      const btn = document.querySelector<HTMLElement>(
        `[data-rename-taxonomy-value="${CSS.escape(preferredValue)}"]`,
      );
      if (btn) {
        btn.focus();
        return;
      }
    }
    const firstRowBtn = document.querySelector<HTMLElement>(
      "#metadata-taxonomy-settings [data-rename-taxonomy-value]",
    );
    if (firstRowBtn) {
      firstRowBtn.focus();
      return;
    }
    const filterEl = document.getElementById("settings-metadata-taxonomy-filter");
    if (filterEl instanceof HTMLElement) {
      filterEl.focus();
      return;
    }
    document.getElementById("metadata-taxonomy-settings")?.focus();
  }

  function cancelTaxonomyEditor(valueName: string) {
    editingTaxonomyKey = null;
    renameTaxonomyDraft = "";
    renameTaxonomyError = "";
    void restoreTaxonomyManagerFocus(valueName);
  }

  async function submitTaxonomyRename(entry: MetadataTaxonomyEntry) {
    if (restoreFenced || taxonomyMutating) return;
    const category = activeTaxonomyCategory;
    const cleanedTo = normalizeTaxonomyValue(category.field, renameTaxonomyDraft);
    if (!cleanedTo) {
      renameTaxonomyError = `Enter a new ${category.singularLabel.toLowerCase()} name.`;
      return;
    }
    if (cleanedTo.length > category.maxLength) {
      renameTaxonomyError = `${category.singularLabel} must be ${category.maxLength} characters or fewer.`;
      return;
    }
    if (cleanedTo === entry.value) {
      renameTaxonomyError = `Enter a different ${category.singularLabel.toLowerCase()} name.`;
      return;
    }

    taxonomyMutating = true;
    renameTaxonomyError = "";
    const capturedSession = sessionKey;
    const capturedField = category.field;
    try {
      const response = await fetch("/api/taxonomy/rename", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          field: capturedField,
          from_value: entry.value,
          to_value: cleanedTo,
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<MetadataTaxonomyRenameResult> & {
        message?: string;
        detail?: string;
      };
      if (capturedSession !== sessionKey || capturedField !== taxonomyCategory) {
        return;
      }
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            `${category.singularLabel} could not be renamed.`,
          ),
        );
      }
      const normalizedResult: MetadataTaxonomyRenameResult = {
        field: payload.field ?? capturedField,
        from_value: payload.from_value ?? entry.value,
        to_value: payload.to_value ?? cleanedTo,
        merged: Boolean(payload.merged),
        updated_reads: Number(payload.updated_reads ?? 0),
        updated_candidates: Number(payload.updated_candidates ?? 0),
        updated_shortlist: Number(payload.updated_shortlist ?? 0),
        updated_copies: Number(payload.updated_copies ?? 0),
        updated_completions: Number(payload.updated_completions ?? 0),
        updated_entity_notes: Number(payload.updated_entity_notes ?? 0),
        updated_held_series: Number(payload.updated_held_series ?? 0),
        updated_muted_series: Number(payload.updated_muted_series ?? 0),
        updated_presets: Number(payload.updated_presets ?? 0),
        total_updated: Number(payload.total_updated ?? 0),
        saved_filter_presets: Array.isArray(payload.saved_filter_presets)
          ? payload.saved_filter_presets
          : undefined,
        held_series: Array.isArray(payload.held_series)
          ? payload.held_series
          : undefined,
        muted_series: Array.isArray(payload.muted_series)
          ? payload.muted_series
          : undefined,
        values: normalizeMetadataTaxonomySummaries(payload.values),
      };
      taxonomyEntries = normalizedResult.values;
      taxonomyState = "ready";
      editingTaxonomyKey = null;
      renameTaxonomyDraft = "";
      renameTaxonomyError = "";
      const summaryMessage = formatTaxonomyRenameSummary(normalizedResult);
      taxonomyStatus = summaryMessage;
      announceActionSuccess(summaryMessage);
      onMetadataTaxonomyMutated?.(normalizedResult);
      const targetEntry = normalizedResult.values.find(
        (item) =>
          item.value.toLowerCase() === normalizedResult.to_value.toLowerCase(),
      );
      void restoreTaxonomyManagerFocus(targetEntry?.value ?? null);
    } catch (error) {
      if (capturedSession !== sessionKey) return;
      const message = clientFetchErrorMessage(
        error,
        `${category.singularLabel} could not be renamed.`,
      );
      renameTaxonomyError = message;
      announceActionError(message);
    } finally {
      if (capturedSession === sessionKey) {
        taxonomyMutating = false;
      }
    }
  }
  const savedExternalLinks = $derived<ExternalLinkTemplate[]>(
    Array.isArray(profile.external_link_templates)
      ? profile.external_link_templates
      : [],
  );
  let externalLinkLabelDraft = $state(
    untrack(() => formState?.externalLinkLabel ?? ""),
  );
  let externalLinkUrlDraft = $state(
    untrack(() => formState?.externalLinkUrl ?? ""),
  );
  let externalLinkFormError = $state(
    untrack(() => formState?.externalLinkFormError ?? ""),
  );
  let lastExternalLinkSessionKey: object | null = untrack(() => sessionKey);

  $effect(() => {
    const currentKey = sessionKey;
    if (lastExternalLinkSessionKey !== currentKey) {
      lastExternalLinkSessionKey = currentKey;
      externalLinkLabelDraft = "";
      externalLinkUrlDraft = "";
      externalLinkFormError = "";
    }
  });

  function applyExternalLinkStarter(starter: ExternalLinkStarter) {
    externalLinkLabelDraft = starter.label;
    externalLinkUrlDraft = starter.url_template;
    externalLinkFormError = "";
  }

  const submitAddExternalLink: Parameters<typeof enhance>[1] = (input) => {
    externalLinkFormError = "";
    const inner = setPending("external-links-add")(input);
    return async (result) => {
      if (typeof inner === "function") {
        await inner(result);
      }
      if (result.result.type === "success") {
        externalLinkLabelDraft = "";
        externalLinkUrlDraft = "";
        externalLinkFormError = "";
      } else if (result.result.type === "failure") {
        const data = result.result.data as
          | { externalLinkFormError?: string; message?: string }
          | undefined;
        externalLinkFormError =
          data?.externalLinkFormError ?? data?.message ?? "";
      }
    };
  };
  let RemoveReadModalComponent = $state<typeof RemoveReadModalType | null>(null);
  let removeReadModalPromise: Promise<typeof RemoveReadModalType> | null = null;
  let removeReadChunkLoadingId = $state<number | null>(null);
  let removeReadChunkError = $state("");
  let removeReadChunkErrorRequest = $state<{
    item: RemoveReadBookItem;
    listIds: number[];
    opener: HTMLElement;
  } | null>(null);
  let removeReadOpenRequestId = 0;

  onDestroy(() => {
    removeReadOpenRequestId += 1;
  });

  function loadRemoveReadModal() {
    if (RemoveReadModalComponent) {
      return Promise.resolve(RemoveReadModalComponent);
    }
    removeReadModalPromise ??= import("./RemoveReadModal.svelte")
      .then((mod) => {
        RemoveReadModalComponent = mod.default;
        return mod.default;
      })
      .catch((error) => {
        removeReadModalPromise = null;
        throw error;
      });
    return removeReadModalPromise;
  }

  function restoreRemoveReadTriggerFocus(
    itemId: number,
    opener: HTMLElement | null,
  ) {
    if (typeof document === "undefined") return;
    const target =
      (opener &&
      opener.isConnected &&
      opener.getAttribute("aria-disabled") !== "true"
        ? opener
        : null) ??
      document.querySelector<HTMLElement>(
        `[data-remove-read-trigger="recent-${itemId}"]`,
      ) ??
      document.getElementById("recent-reads-view-history");
    target?.focus({ preventScroll: true });
  }

  function requestRemoveRead(request: {
    item: RemoveReadBookItem;
    listIds: number[];
    opener: HTMLElement;
  }) {
    if (!onRequestRemoveRead) return;
    removeReadChunkError = "";
    removeReadChunkErrorRequest = null;
    const requestId = ++removeReadOpenRequestId;
    if (RemoveReadModalComponent) {
      removeReadChunkLoadingId = null;
      onRequestRemoveRead({
        item: request.item,
        surface: "recent",
        listIds: request.listIds,
        opener: request.opener,
        modalComponent: RemoveReadModalComponent,
      });
      return;
    }
    removeReadChunkLoadingId = request.item.id;
    void loadRemoveReadModal()
      .then((modalComponent) => {
        if (requestId !== removeReadOpenRequestId) return;
        removeReadChunkLoadingId = null;
        removeReadChunkError = "";
        removeReadChunkErrorRequest = null;
        onRequestRemoveRead({
          item: request.item,
          surface: "recent",
          listIds: request.listIds,
          opener: request.opener,
          modalComponent,
        });
      })
      .catch(async () => {
        if (requestId !== removeReadOpenRequestId) return;
        removeReadChunkLoadingId = null;
        removeReadChunkErrorRequest = request;
        removeReadChunkError = "Remove from read dialog could not be loaded.";
        await tick();
        restoreRemoveReadTriggerFocus(request.item.id, request.opener);
      });
  }

  function retryRemoveRead() {
    if (!removeReadChunkErrorRequest) return;
    const retryRequest = removeReadChunkErrorRequest;
    const freshListIds = recentReads.map((entry) => entry.id);
    const opener = retryRequest.opener.isConnected
      ? retryRequest.opener
      : ((typeof document !== "undefined"
          ? document.querySelector<HTMLElement>(
              `[data-remove-read-trigger="recent-${retryRequest.item.id}"]`,
            )
          : null) ?? retryRequest.opener);
    requestRemoveRead({
      item: retryRequest.item,
      listIds: freshListIds.length > 0 ? freshListIds : retryRequest.listIds,
      opener,
    });
  }
  let historyRatingOverrides = $state<Record<number, number | null>>(
    ratingSession.getOverrides(),
  );
  let pendingRatingIds = $state(ratingSession.getPendingIds());

  const dateSession = untrack(() => getSharedDateSession(sessionKey));
  let historyDateOverrides = $state<Record<number, DateOverridePatch>>(
    dateSession.getOverrides(),
  );
  let cachedReadingHistoryItems = $state<ReadingHistoryItem[]>(
    untrack(() => getOrCreateReadingHistoryCacheEntry(readingHistoryCacheKey).items),
  );

  type CsvPreviewPayload = NonNullable<NonNullable<FormState>["csvPreview"]>;
  type CsvImportPayload = NonNullable<NonNullable<FormState>["csvImport"]>;
  type CsvDiagnosticItem = CsvPreviewPayload["skipReasons"][number];
  type CsvConflictMode = "merge" | "fill_missing" | "replace";

  const CSV_COLUMN_MAP_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
    { value: "title", label: "Title (required)" },
    { value: "author", label: "Author" },
    { value: "bookward_id", label: "Bookward ID" },
    { value: "rating", label: "Rating" },
    { value: "status", label: "Status" },
    { value: "date_read", label: "Date Read" },
    { value: "isbn", label: "ISBN" },
    { value: "tags", label: "Tags" },
    { value: "review", label: "Review" },
    { value: "notes", label: "Notes" },
    { value: "page_count", label: "Page Count" },
    { value: "owned", label: "Owned" },
    { value: "format", label: "Format" },
    { value: "narrator", label: "Narrator" },
    { value: "translator", label: "Translator" },
    { value: "original_language", label: "Original Language" },
    { value: "country", label: "Country" },
    { value: "moods", label: "Moods" },
    { value: "pace", label: "Pace" },
    { value: "shelf_location", label: "Shelf Location" },
    { value: "recommended_by", label: "Recommended By" },
    { value: "publisher", label: "Publisher" },
    { value: "imprint", label: "Imprint" },
  ];

  let dismissedCsvPreview = $state.raw<CsvPreviewPayload | null>(null);
  let dismissedCsvImport = $state.raw<CsvImportPayload | null>(null);
  let lastCsvPreviewRef: CsvPreviewPayload | null = null;
  let csvInvalidRatingMode = $state<"import_unrated" | "skip_row">("import_unrated");
  let csvConflictMode = $state<CsvConflictMode>("merge");
  let csvColumnMapOverrides = $state<Record<string, string> | null>(null);
  const csvColumnMap = $derived.by(() => {
    if (csvColumnMapOverrides !== null) return csvColumnMapOverrides;
    if (
      activeCsvPreview?.appliedColumnMap &&
      Object.keys(activeCsvPreview.appliedColumnMap).length > 0
    ) {
      return activeCsvPreview.appliedColumnMap;
    }
    if (
      activeCsvPreview?.suggestedColumnMap &&
      Object.keys(activeCsvPreview.suggestedColumnMap).length > 0
    ) {
      return activeCsvPreview.suggestedColumnMap;
    }
    return {};
  });
  let epubPickerEnhanced = $state(false);
  let csvFileInputEl = $state<HTMLInputElement | null>(null);
  let epubFileInputEl = $state<HTMLInputElement | null>(null);
  let selectedEpubOpfFiles = $state.raw<File[]>([]);
  let selectedEpubOpfCount = $state(0);
  let extractingEpubMetadata = $state(false);
  let csvFileSelectionError = $state("");
  let cachedEpubSelectionKey = "";
  let cachedEpubUploadFile: File | null = null;

  onMount(() => {
    epubPickerEnhanced = true;
  });

  $effect(() => {
    const current = formState?.csvPreview ?? null;
    if (current && current !== lastCsvPreviewRef) {
      lastCsvPreviewRef = current;
      csvInvalidRatingMode = "import_unrated";
      csvColumnMapOverrides = null;
    }
  });

  const activeCsvPreview = $derived(
    formState?.csvPreview && formState.csvPreview !== dismissedCsvPreview
      ? formState.csvPreview
      : null,
  );
  const activeCsvImport = $derived(
    formState?.csvImport && formState.csvImport !== dismissedCsvImport
      ? formState.csvImport
      : null,
  );
  const hasCsvColumnMapper = $derived(
    Boolean(
      activeCsvPreview &&
        (activeCsvPreview.needsColumnMapping ||
          (activeCsvPreview.sampleColumns && activeCsvPreview.sampleColumns.length > 0)),
    ),
  );
  const csvColumnMapHasTitle = $derived(
    Object.values(csvColumnMap).includes("title"),
  );
  const serializedCsvColumnMap = $derived.by(() => {
    if (!hasCsvColumnMapper) return "";
    const filtered: Record<string, string> = {};
    for (const [header, target] of Object.entries(csvColumnMap)) {
      if (header.trim() && target.trim()) {
        filtered[header.trim()] = target.trim();
      }
    }
    return Object.keys(filtered).length > 0 ? JSON.stringify(filtered) : "";
  });

  function updateCsvColumnMapping(header: string, target: string) {
    const next = { ...csvColumnMap };
    if (!target) {
      delete next[header];
    } else {
      next[header] = target;
    }
    csvColumnMapOverrides = next;
  }

  function buildEpubSelectionKey(files: File[]): string {
    return files
      .map((file) => `${file.name}:${file.size}:${file.lastModified}`)
      .join("|");
  }

  function clearEpubPickerSelection() {
    selectedEpubOpfFiles = [];
    selectedEpubOpfCount = 0;
    cachedEpubSelectionKey = "";
    cachedEpubUploadFile = null;
    if (epubFileInputEl) {
      epubFileInputEl.value = "";
    }
  }

  function handleCsvFormReset() {
    clearEpubPickerSelection();
    csvFileSelectionError = "";
    csvConflictMode = "merge";
    csvColumnMapOverrides = null;
  }

  function handleCsvFileChange(event: Event) {
    dismissedCsvPreview = formState?.csvPreview ?? null;
    dismissedCsvImport = formState?.csvImport ?? null;
    csvInvalidRatingMode = "import_unrated";
    csvConflictMode = "merge";
    csvColumnMapOverrides = null;
    csvFileSelectionError = "";

    const inputEl = event.currentTarget as HTMLInputElement | null;
    const files = Array.from(inputEl?.files ?? []);
    if (files.length === 0) {
      return;
    }
    clearEpubPickerSelection();
    if (files.some((file) => isEpubOrOpfFile(file))) {
      if (inputEl) {
        inputEl.value = "";
      }
      csvFileSelectionError =
        "Use the local EPUB or OPF picker below so metadata is extracted in your browser without uploading ebook files.";
      return;
    }
  }

  function handleEpubFileChange(event: Event) {
    dismissedCsvPreview = formState?.csvPreview ?? null;
    dismissedCsvImport = formState?.csvImport ?? null;
    csvInvalidRatingMode = "import_unrated";
    csvConflictMode = "merge";
    csvColumnMapOverrides = null;
    csvFileSelectionError = "";
    cachedEpubSelectionKey = "";
    cachedEpubUploadFile = null;

    const inputEl = event.currentTarget as HTMLInputElement | null;
    const files = Array.from(inputEl?.files ?? []);
    if (files.length === 0) {
      selectedEpubOpfFiles = [];
      selectedEpubOpfCount = 0;
      return;
    }
    if (csvFileInputEl) {
      csvFileInputEl.value = "";
    }
    if (!files.every((file) => isEpubOrOpfFile(file))) {
      selectedEpubOpfFiles = [];
      selectedEpubOpfCount = 0;
      if (inputEl) {
        inputEl.value = "";
      }
      csvFileSelectionError =
        "Select only .epub or .opf files in the browser metadata picker.";
      return;
    }
    selectedEpubOpfFiles = files;
    selectedEpubOpfCount = files.length;
  }

  const submitLibraryImport: Parameters<typeof enhance>[1] = async (input) => {
    if (extractingEpubMetadata) {
      input.cancel();
      return;
    }
    csvFileSelectionError = "";
    const epubFiles =
      selectedEpubOpfFiles.length > 0
        ? selectedEpubOpfFiles
        : Array.from(epubFileInputEl?.files ?? []);
    if (epubFiles.length > 0) {
      if (!epubFiles.every((file) => isEpubOrOpfFile(file))) {
        csvFileSelectionError =
          "Select only .epub or .opf files in the browser metadata picker.";
        input.cancel();
        return;
      }
      const selectionKey = buildEpubSelectionKey(epubFiles);
      let uploadFile =
        cachedEpubUploadFile && cachedEpubSelectionKey === selectionKey
          ? cachedEpubUploadFile
          : null;
      if (!uploadFile) {
        extractingEpubMetadata = true;
        try {
          const batch = await extractEpubOpfBatch(epubFiles);
          uploadFile = buildEpubMetadataUploadFile(batch);
          cachedEpubSelectionKey = selectionKey;
          cachedEpubUploadFile = uploadFile;
        } catch (error) {
          csvFileSelectionError =
            error instanceof Error && error.message.trim()
              ? error.message.trim()
              : "Could not extract metadata from the selected EPUB/OPF files.";
          input.cancel();
          return;
        } finally {
          extractingEpubMetadata = false;
          await tick();
        }
      }
      input.formData.delete("file");
      input.formData.set("file", uploadFile, uploadFile.name);
      return setPending("csv-import")(input);
    }

    const fileInput =
      csvFileInputEl ??
      input.formElement.querySelector<HTMLInputElement>("#csv-import-file");
    const tabularFiles = Array.from(fileInput?.files ?? []);
    if (tabularFiles.some((file) => isEpubOrOpfFile(file))) {
      csvFileSelectionError =
        "Use the local EPUB or OPF picker below so metadata is extracted in your browser without uploading ebook files.";
      input.cancel();
      return;
    }
    return setPending("csv-import")(input);
  };

  const LIBBY_RETURNED_SKIP_REASON =
    "Returned loan: Libby doesn't record whether it was finished";

  function hasOnlyLibbyReturnedSkips(
    source: string,
    skipped: number,
    skipReasons: CsvDiagnosticItem[],
  ): boolean {
    return (
      source === "libby_timeline" &&
      skipped > 0 &&
      skipReasons.length > 0 &&
      skipReasons.every((item) => item.reason === LIBBY_RETURNED_SKIP_REASON)
    );
  }

  function isCsvPreviewWarning(preview: CsvPreviewPayload): boolean {
    if (preview.needsColumnMapping) return true;
    if (preview.source === "libby_timeline") {
      if (preview.invalidRatings > 0) return true;
      if (
        preview.skipped > 0 &&
        !hasOnlyLibbyReturnedSkips(
          preview.source,
          preview.skipped,
          preview.skipReasons,
        )
      ) {
        return true;
      }
      return (
        preview.readyToImport === 0 &&
        preview.shelfItems === 0 &&
        (preview.activeLoans ?? 0) === 0 &&
        (preview.activeHolds ?? 0) === 0 &&
        !hasOnlyLibbyReturnedSkips(
          preview.source,
          preview.skipped,
          preview.skipReasons,
        ) &&
        preview.totalRows === 0
      );
    }
    const hasStructuredCollections = hasAnyCollectionCounts(preview.collections);
    return (
      preview.readyToImport === 0 &&
      preview.shelfItems === 0 &&
      (preview.activeLoans ?? 0) === 0 &&
      (preview.activeHolds ?? 0) === 0 &&
      !hasStructuredCollections
    );
  }

  function hasAnyCollectionCounts(
    collections?: CsvPreviewPayload["collections"],
  ): boolean {
    if (!collections) return false;
    return Object.values(collections).some(
      (value) => typeof value === "number" && value > 0,
    );
  }

  function formatCollectionCountParts(
    collections?: CsvPreviewPayload["collections"],
  ): string[] {
    if (!collections) return [];
    const entries: Array<[number | undefined, string, string]> = [
      [collections.shortlist, "shortlist book", "shortlist books"],
      [collections.decisions, "decision", "decisions"],
      [collections.lists, "list", "lists"],
      [collections.challenges, "challenge", "challenges"],
      [collections.book_relationships, "relationship", "relationships"],
      [collections.book_components, "component", "components"],
      [collections.custom_field_definitions, "custom field", "custom fields"],
      [collections.quotes, "quote", "quotes"],
      [collections.completions, "completion", "completions"],
      [collections.awards, "award", "awards"],
      [collections.companion_links, "companion link", "companion links"],
    ];
    return entries
      .filter((entry): entry is [number, string, string] => (entry[0] ?? 0) > 0)
      .map(
        ([value, singular, plural]) =>
          `${value} ${value === 1 ? singular : plural}`,
      );
  }

  function isCsvImportWarning(imp: CsvImportPayload): boolean {
    if (imp.source === "libby_timeline") {
      if (imp.invalidRatings > 0) return true;
      if (
        imp.skipped > 0 &&
        !hasOnlyLibbyReturnedSkips(imp.source, imp.skipped, imp.skipReasons)
      ) {
        return true;
      }
      return (
        imp.imported === 0 &&
        imp.shelfItems === 0 &&
        (imp.activeLoans ?? 0) === 0 &&
        (imp.activeHolds ?? 0) === 0 &&
        imp.skipped === 0 &&
        imp.totalRows === 0
      );
    }
    return imp.skipped > 0 || imp.invalidRatings > 0;
  }

  function formatCsvPreviewSummary(preview: CsvPreviewPayload): string {
    if (preview.needsColumnMapping) {
      const colCount =
        preview.sampleColumns?.length ?? preview.detectedHeaders?.length ?? 0;
      return `Unrecognized CSV headers (${colCount} column${colCount === 1 ? "" : "s"} detected) — map your columns below and click Preview import`;
    }
    const matchedExisting = preview.matchedExisting ?? 0;
    const matchedById = preview.matchedById ?? 0;
    const newBooks =
      preview.newBooks ?? Math.max(0, preview.readyToImport - matchedExisting);
    const readyLabel =
      matchedExisting > 0
        ? `${preview.readyToImport} book${preview.readyToImport === 1 ? "" : "s"} ready to import (${matchedById > 0 && matchedById === matchedExisting ? `${matchedExisting} matched by Bookward ID` : `${matchedExisting} matched`}, ${newBooks} new)`
        : `${preview.readyToImport} book${preview.readyToImport === 1 ? "" : "s"} ready`;
    const parts = [`Detected format: ${preview.provider}`];
    if (preview.source !== "libby_timeline" || preview.readyToImport > 0) {
      parts.push(readyLabel);
    }
    if (preview.shelfItems > 0) {
      parts.push(
        `${preview.shelfItems} shelf item${preview.shelfItems === 1 ? "" : "s"}`,
      );
    }
    if ((preview.activeLoans ?? 0) > 0) {
      parts.push(
        `${preview.activeLoans} active loan${preview.activeLoans === 1 ? "" : "s"}`,
      );
    }
    if ((preview.activeHolds ?? 0) > 0) {
      parts.push(
        `${preview.activeHolds} active hold${preview.activeHolds === 1 ? "" : "s"}`,
      );
    }
    parts.push(...formatCollectionCountParts(preview.collections));
    if ((preview.uniqueTags ?? 0) > 0 && (preview.taggedBooks ?? 0) > 0) {
      parts.push(
        `${preview.uniqueTags} custom tag${preview.uniqueTags === 1 ? "" : "s"} across ${preview.taggedBooks} book${preview.taggedBooks === 1 ? "" : "s"}`,
      );
    }
    if (preview.duplicatesMerged > 0) {
      parts.push(
        `${preview.duplicatesMerged} duplicate${preview.duplicatesMerged === 1 ? "" : "s"} merged`,
      );
    }
    if (preview.skipped > 0) {
      parts.push(`${preview.skipped} skipped`);
    }
    if (preview.invalidRatings > 0) {
      parts.push(
        `${preview.invalidRatings} invalid rating${preview.invalidRatings === 1 ? "" : "s"}`,
      );
    }
    return parts.join(" · ");
  }

  function formatCsvImportSummary(imp: CsvImportPayload): string {
    const parts = [
      imp.source === "libby_timeline" && imp.imported === 0
        ? "Synced Libby timeline"
        : `Imported ${imp.imported} book${imp.imported === 1 ? "" : "s"} from ${imp.provider}`,
    ];
    if (imp.shelfItems > 0) {
      parts.push(
        `${imp.shelfItems} shelf item${imp.shelfItems === 1 ? "" : "s"}`,
      );
    }
    if ((imp.activeLoans ?? 0) > 0) {
      parts.push(
        `${imp.activeLoans} active loan${imp.activeLoans === 1 ? "" : "s"}`,
      );
    }
    if ((imp.activeHolds ?? 0) > 0) {
      parts.push(
        `${imp.activeHolds} active hold${imp.activeHolds === 1 ? "" : "s"}`,
      );
    }
    parts.push(...formatCollectionCountParts(imp.collections));
    if ((imp.uniqueTags ?? 0) > 0 && (imp.taggedBooks ?? 0) > 0) {
      parts.push(
        `${imp.uniqueTags} custom tag${imp.uniqueTags === 1 ? "" : "s"} across ${imp.taggedBooks} book${imp.taggedBooks === 1 ? "" : "s"}`,
      );
    }
    if (imp.duplicatesMerged > 0) {
      parts.push(
        `${imp.duplicatesMerged} duplicate${imp.duplicatesMerged === 1 ? "" : "s"} merged`,
      );
    }
    if (imp.skipped > 0) {
      parts.push(`${imp.skipped} skipped`);
    }
    if (imp.invalidRatings > 0) {
      parts.push(
        `${imp.invalidRatings} invalid rating${imp.invalidRatings === 1 ? "" : "s"}`,
      );
    }
    return parts.join(" · ");
  }

  function combineCsvIssueRows(
    skipReasons: CsvDiagnosticItem[],
    invalidRatingRows: CsvDiagnosticItem[],
  ): CsvDiagnosticItem[] {
    const seen = new Set<string>();
    const combined: CsvDiagnosticItem[] = [];
    for (const item of [...invalidRatingRows, ...skipReasons]) {
      const key = `${item.rowNumber}:${item.reason}`;
      if (seen.has(key)) continue;
      seen.add(key);
      combined.push(item);
    }
    combined.sort((a, b) => a.rowNumber - b.rowNumber);
    return combined;
  }

  const csvImportButtonLabel = $derived.by(() => {
    if (!activeCsvPreview) return "Import CSV or TSV";
    const plannedBooks =
      csvInvalidRatingMode === "import_unrated"
        ? activeCsvPreview.readyToImport + activeCsvPreview.importableInvalidRatings
        : activeCsvPreview.readyToImport;
    if (plannedBooks > 0) {
      return `Import ${plannedBooks} book${plannedBooks === 1 ? "" : "s"}`;
    }
    if (activeCsvPreview.source === "libby_timeline") {
      const activeLoans = activeCsvPreview.activeLoans ?? 0;
      const activeHolds = activeCsvPreview.activeHolds ?? 0;
      if (activeLoans > 0 && activeHolds > 0) {
        return `Sync ${activeLoans} Libby loan${activeLoans === 1 ? "" : "s"} and ${activeHolds} hold${activeHolds === 1 ? "" : "s"}`;
      }
      if (activeLoans > 0) {
        return `Sync ${activeLoans} Libby loan${activeLoans === 1 ? "" : "s"}`;
      }
      if (activeHolds > 0) {
        return `Sync ${activeHolds} Libby hold${activeHolds === 1 ? "" : "s"}`;
      }
      return "Sync Libby timeline";
    }
    if (activeCsvPreview.shelfItems > 0) {
      return `Sync ${activeCsvPreview.shelfItems} shelf item${activeCsvPreview.shelfItems === 1 ? "" : "s"}`;
    }
    return "Import CSV or TSV";
  });

  $effect(() => {
    ratingSession.setHandlers({
      getProfileHeaders: () => profileHeaders,
      getCacheKey: () => readingHistoryCacheKey,
      announceSuccess: announceActionSuccess,
      announceError: announceActionError,
      onItemRated: onHistoryItemRated,
      beginScoreMutation,
      onScoreJobQueued,
    });
  });

  $effect(() => {
    ratingSession.reconcileHistoryIfChanged(history);
    dateSession.reconcileHistoryIfChanged(history);
  });

  $effect(() =>
    subscribeCachedReadingHistoryItems(readingHistoryCacheKey, (items) => {
      cachedReadingHistoryItems = items;
    }),
  );

  const unsubscribeState = ratingSession.subscribeState(
    ({ overrides, pendingIds }) => {
      historyRatingOverrides = overrides;
      pendingRatingIds = pendingIds;
    },
  );
  const unsubscribeDateState = dateSession.subscribeState(({ overrides }) => {
    historyDateOverrides = overrides;
  });

  onDestroy(() => {
    unsubscribeState();
    unsubscribeDateState();
    initialCatalogQualityAbortController?.abort();
    digestPreviewAbortController?.abort();
    catalogQualityPoller.stop();
  });

  const recentReads = $derived(
    deriveRecentReads(
      history,
      cachedReadingHistoryItems,
      historyDateOverrides,
      historyRatingOverrides,
    ),
  );

  let librarrUrlDraft = $state<string | null>(null);
  let librarrApiKeyDraft = $state("");
  let lastSavedLibrarrUrl = $state(untrack(() => librarrUrl));

  $effect(() => {
    if (librarrUrl !== lastSavedLibrarrUrl) {
      lastSavedLibrarrUrl = librarrUrl;
      librarrUrlDraft = null;
    }
    if (!librarrConnected) {
      librarrApiKeyDraft = "";
    }
  });

  const effectiveLibrarrUrl = $derived(librarrUrlDraft ?? librarrUrl);
  const librarrHostGuidance = $derived(
    checkLibrarrHostGuidance(effectiveLibrarrUrl),
  );
  const canReuseSavedLibrarrKey = $derived.by(() => {
    if (!librarrConnected) return false;
    const targetEndpoint = normalizedLibrarrEndpointKey(effectiveLibrarrUrl);
    const savedEndpoint = normalizedLibrarrEndpointKey(librarrUrl);
    return Boolean(targetEndpoint && targetEndpoint === savedEndpoint);
  });

  let embeddingBackendOverride = $state<string | null>(null);
  let embeddingModelOverride = $state<string | null>(null);
  let embeddingUrlOverride = $state<string | null>(null);
  let embeddingApiKeyDraft = $state("");
  let embeddingClearApiKey = $state(false);
  let embeddingDiscoveredModels = $state<LlmModelItem[]>([]);
  let embeddingModelsLoaded = $state(false);
  let embeddingModelsLoading = $state(false);
  let embeddingModelsError = $state("");
  let embeddingModelsImmediate = $state(false);
  let embeddingModelSearch = $state("");

  const embeddingBackend = $derived(
    embeddingBackendOverride ?? profile.embedding_backend,
  );
  const embeddingInProcess = $derived(
    isInProcessEmbeddingBackend(embeddingBackend),
  );
  const embeddingModel = $derived(
    embeddingBackend === "local"
      ? "hashing-768"
      : (embeddingModelOverride ?? profile.embedding_model),
  );
  const embeddingUrl = $derived(
    embeddingUrlOverride ?? profile.embedding_url,
  );
  const effectiveEmbeddingUrl = $derived(
    embeddingInProcess
      ? ""
      : embeddingUrl.trim() ||
          (embeddingBackend === "ollama" ? "http://ollama:11434" : ""),
  );
  const embeddingHostGuidance = $derived(
    checkEmbeddingHostGuidance({
      backend: embeddingBackend,
      url: embeddingUrl,
    }),
  );
  const canReuseSavedEmbeddingKey = $derived.by(() => {
    if (!profile.embedding_api_key_set || embeddingClearApiKey) return false;
    if (embeddingBackend !== profile.embedding_backend) return false;
    if (embeddingInProcess) return true;
    const savedEffectiveUrl =
      (profile.embedding_url ?? "").trim() ||
      (profile.embedding_backend === "ollama" ? "http://ollama:11434" : "");
    const targetEndpoint = normalizedEmbeddingEndpointKey(
      effectiveEmbeddingUrl,
      embeddingBackend,
    );
    const savedEndpoint = normalizedEmbeddingEndpointKey(
      savedEffectiveUrl,
      profile.embedding_backend,
    );
    return Boolean(targetEndpoint && targetEndpoint === savedEndpoint);
  });
  const filteredEmbeddingModels = $derived.by(() => {
    const q = embeddingModelSearch.trim().toLowerCase();
    if (!q) return embeddingDiscoveredModels;
    return embeddingDiscoveredModels.filter(
      (m) =>
        m.name.toLowerCase().includes(q) || m.id.toLowerCase().includes(q),
    );
  });
  const embeddingModelsStatusMessage = $derived.by(() => {
    if (
      embeddingInProcess ||
      embeddingModelsLoading ||
      Boolean(embeddingModelsError) ||
      !embeddingModelsLoaded ||
      embeddingDiscoveredModels.length === 0
    ) {
      return "";
    }
    const q = embeddingModelSearch.trim();
    const total = embeddingDiscoveredModels.length;
    const matched = filteredEmbeddingModels.length;
    if (q) {
      if (matched === 0) {
        return `No discovered embedding models match "${q}".`;
      }
      return `${matched} of ${total} discovered embedding ${total === 1 ? "model matches" : "models match"}.`;
    }
    return `Discovered ${total} embedding ${total === 1 ? "model" : "models"}.`;
  });
  const selectedFastembedPreset = $derived(
    FASTEMBED_MODEL_PRESETS.some((preset) => preset.id === embeddingModel)
      ? embeddingModel
      : "__custom__",
  );

  function handleEmbeddingBackendChange(event: Event) {
    const nextBackend = (event.currentTarget as HTMLSelectElement).value;
    embeddingDiscoveredModels = [];
    embeddingModelsLoaded = false;
    embeddingModelsError = "";
    embeddingModelsImmediate = false;
    embeddingModelSearch = "";
    if (nextBackend === profile.embedding_backend) {
      embeddingBackendOverride = null;
      embeddingModelOverride = null;
      embeddingUrlOverride = null;
      return;
    }
    embeddingBackendOverride = nextBackend;
    embeddingModelOverride =
      (DEFAULT_EMBEDDING_MODELS as Record<string, string>)[nextBackend] ?? "";
    if (nextBackend === "ollama") {
      if (!embeddingUrl.trim()) {
        embeddingUrlOverride = "http://ollama:11434";
      }
    } else if (nextBackend === "openai-compatible") {
      if (embeddingUrl.trim() === "http://ollama:11434") {
        embeddingUrlOverride = "";
      }
    }
  }

  async function loadEmbeddingModels() {
    if (embeddingModelsLoading || embeddingInProcess) return;
    embeddingModelsLoading = true;
    embeddingModelsError = "";
    try {
      const typedKey = embeddingApiKeyDraft.trim();
      const targetUrl = effectiveEmbeddingUrl;
      const reuseSavedKey = !typedKey && canReuseSavedEmbeddingKey;
      let response: Response;
      if (typedKey || reuseSavedKey) {
        response = await fetch("/api/embeddings/models", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            ...(data.user?.profile_id ? profileHeaders : {}),
          },
          body: JSON.stringify({
            backend: embeddingBackend,
            url: targetUrl,
            api_key: typedKey,
            use_saved_key: reuseSavedKey,
          }),
        });
      } else {
        const params = new URLSearchParams({
          backend: embeddingBackend,
        });
        if (targetUrl) params.set("url", targetUrl);
        response = await fetch(`/api/embeddings/models?${params.toString()}`, {
          headers: data.user?.profile_id ? profileHeaders : undefined,
        });
      }
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        embeddingModelsError = payloadErrorMessage(
          body,
          "Could not discover models from endpoint.",
        );
        return;
      }
      const models = Array.isArray(body?.models) ? body.models : [];
      embeddingDiscoveredModels = models;
      embeddingModelsLoaded = true;
      embeddingModelsImmediate = true;
      if (!embeddingModel.trim() && models.length > 0) {
        embeddingModelOverride = models[0].id;
      }
      if (models.length === 0) {
        embeddingModelsError =
          "Connected, but no installed models were returned. Enter a model ID manually.";
      }
    } catch (error) {
      embeddingModelsError =
        error instanceof Error
          ? error.message
          : "Could not discover models from endpoint.";
    } finally {
      embeddingModelsLoading = false;
    }
  }

  let llmCatalogProviders = $state<LlmCatalogProvider[]>([]);
  let llmCatalogLoaded = $state(false);
  let llmCatalogLoading = $state(false);
  let llmCatalogError = $state("");
  let llmCatalogImmediate = $state(false);
  let llmActiveFilter = $state<"none" | "provider" | "model">("none");
  let llmProviderSearch = $state("");
  let llmModelSearch = $state("");
  let llmLocalModels = $state<LlmModelItem[]>([]);
  let llmLocalModelsLoaded = $state(false);
  let llmLocalModelsLoading = $state(false);
  let llmLocalModelsError = $state("");
  let llmLocalModelsImmediate = $state(false);
  let llmLocalModelSearch = $state("");
  let llmEnabledOverride = $state<boolean | null>(null);
  let llmModeOverride = $state<LlmRerankMode | null>(null);
  let llmProviderOverride = $state<string | null>(null);
  let llmApiUrlOverride = $state<string | null>(null);
  let llmModelOverride = $state<string | null>(null);
  let llmApiKeyDraft = $state("");
  let llmClearApiKey = $state(false);

  const llmRerank = $derived(
    profile.llm_rerank ?? {
      enabled: false,
      pairwise_enabled: false,
      mode: "",
      provider: "",
      api_url: "https://api.openai.com/v1/chat/completions",
      model: "gpt-4o-mini",
      api_key_set: false,
      last_status: "",
      last_error: "",
      last_attempt_at: "",
      last_success_at: "",
      cooldown_until: "",
    },
  );
  const llmEnabled = $derived(llmEnabledOverride ?? llmRerank.enabled);
  const llmMode = $derived(
    parseLlmRerankMode(llmModeOverride ?? llmRerank.mode, "cloud") ?? "cloud",
  );
  const llmProvider = $derived(llmProviderOverride ?? llmRerank.provider);
  const llmApiUrl = $derived(llmApiUrlOverride ?? llmRerank.api_url);
  const llmModel = $derived(llmModelOverride ?? llmRerank.model);
  const llmModeLabel = $derived(
    llmMode === "ollama"
      ? "Ollama"
      : llmMode === "openai-compatible"
        ? "OpenAI-compatible"
        : "Cloud",
  );
  const effectiveLlmApiUrl = $derived(
    llmApiUrl.trim() || (llmMode === "ollama" ? "http://ollama:11434" : ""),
  );
  const llmOfflineCompatibility = $derived(
    checkLlmRerankOfflineCompatibility({
      mode: llmMode,
      apiUrl: llmApiUrl,
    }),
  );
  const canReuseSavedLlmKey = $derived.by(() => {
    if (!llmRerank.api_key_set || llmClearApiKey) return false;
    const savedMode =
      parseLlmRerankMode(llmRerank.mode, "cloud") ?? "cloud";
    if (llmMode !== savedMode) return false;
    const targetEndpoint = normalizedLlmEndpointKey(effectiveLlmApiUrl, llmMode);
    const savedEndpoint = normalizedLlmEndpointKey(
      llmRerank.api_url ?? "",
      savedMode,
    );
    return Boolean(targetEndpoint && targetEndpoint === savedEndpoint);
  });
  const pairwiseIssue = $derived(
    llmRerank.pairwise_enabled
      ? pairwiseSettingsIssue({
          mode: llmMode,
          model: llmModel,
          apiUrl: llmApiUrl,
          hasApiKey: Boolean(llmApiKeyDraft.trim()) || canReuseSavedLlmKey,
        })
      : null,
  );
  const llmStatus = $derived(
    llmCardStatus({
      enabled: llmEnabled,
      last_status: llmRerank.last_status,
      last_error: llmRerank.last_error,
    }),
  );
  const llmScoring = $derived(
    profile.llm_scoring ?? {
      enabled: false,
      model: "",
      api_key_set: false,
      monthly_budget_usd: 0,
      month_spend_usd: 0,
      last_status: "",
      last_error: "",
      last_attempt_at: "",
      last_success_at: "",
      retry_count: 0,
      max_retries: 3,
      next_retry_at: "",
      hold_until: "",
    },
  );
  const llmScoringStatus = $derived(
    llmScoringCardStatus({
      enabled: llmScoring.enabled,
      last_status: llmScoring.last_status,
      last_error: llmScoring.last_error,
    }),
  );
  const llmScoringHasHold = $derived(
    Boolean(
      llmScoring.hold_until ||
        llmScoring.next_retry_at ||
        llmScoring.last_status === "failed" ||
        llmScoring.last_status === "retry_scheduled",
    ),
  );
  const llmScoringSpendSummary = $derived(
    `$${llmScoring.month_spend_usd.toFixed(2)} / $${llmScoring.monthly_budget_usd.toFixed(2)}`,
  );
  const filteredLocalLlmModels = $derived.by(() => {
    const q = llmLocalModelSearch.trim().toLowerCase();
    if (!q) return llmLocalModels;
    return llmLocalModels.filter(
      (m) =>
        m.name.toLowerCase().includes(q) || m.id.toLowerCase().includes(q),
    );
  });

  const filteredLlmProviders = $derived.by(() => {
    const q = llmProviderSearch.trim().toLowerCase();
    if (!q) return llmCatalogProviders;
    return llmCatalogProviders.filter(
      (p) =>
        p.name.toLowerCase().includes(q) || p.id.toLowerCase().includes(q),
    );
  });
  const selectedCatalogProvider = $derived(
    llmCatalogProviders.find((p) => p.id === llmProvider) ?? null,
  );
  const filteredLlmModels = $derived.by(() => {
    const models = selectedCatalogProvider?.models ?? [];
    const q = llmModelSearch.trim().toLowerCase();
    if (!q) return models;
    return models.filter(
      (m) =>
        m.name.toLowerCase().includes(q) || m.id.toLowerCase().includes(q),
    );
  });

  const llmCatalogStatusMessage = $derived(
    formatLlmCatalogStatus({
      loaded: llmMode === "cloud" && llmCatalogLoaded,
      loading: llmCatalogLoading,
      hasError: Boolean(llmCatalogError),
      totalProviders: llmCatalogProviders.length,
      matchedProviders: filteredLlmProviders.length,
      providerQuery: llmProviderSearch,
      selectedProviderName: selectedCatalogProvider?.name ?? null,
      totalModels: selectedCatalogProvider?.models.length ?? 0,
      matchedModels: filteredLlmModels.length,
      modelQuery: llmModelSearch,
      activeFilter: llmActiveFilter,
    }),
  );

  const llmLocalModelsStatusMessage = $derived.by(() => {
    if (
      llmMode === "cloud" ||
      llmLocalModelsLoading ||
      Boolean(llmLocalModelsError) ||
      !llmLocalModelsLoaded ||
      llmLocalModels.length === 0
    ) {
      return "";
    }
    const q = llmLocalModelSearch.trim();
    const total = llmLocalModels.length;
    const matched = filteredLocalLlmModels.length;
    if (q) {
      if (matched === 0) {
        return `No discovered models match "${q}".`;
      }
      return `${matched} of ${total} discovered ${total === 1 ? "model matches" : "models match"}.`;
    }
    return `Discovered ${total} ${total === 1 ? "model" : "models"}.`;
  });

  function handleLlmModeChange(nextMode: LlmRerankMode) {
    llmModeOverride = nextMode;
    llmLocalModels = [];
    llmLocalModelsLoaded = false;
    llmLocalModelsError = "";
    llmLocalModelsImmediate = false;
    llmLocalModelSearch = "";
    llmActiveFilter = "none";
    llmCatalogError = "";
    const savedMode =
      parseLlmRerankMode(llmRerank.mode, "cloud") ?? "cloud";
    if (nextMode === "ollama") {
      llmProviderOverride = "ollama";
      if (savedMode === "ollama" && llmRerank.api_url) {
        llmApiUrlOverride = llmRerank.api_url;
      } else if (!llmApiUrl || llmApiUrl.startsWith("https://")) {
        llmApiUrlOverride = "http://ollama:11434";
      }
      if (savedMode === "ollama" && llmRerank.model) {
        llmModelOverride = llmRerank.model;
      } else if (llmModel === "gpt-4o-mini") {
        llmModelOverride = "";
      }
    } else if (nextMode === "openai-compatible") {
      llmProviderOverride = "openai-compatible";
      if (savedMode === "openai-compatible") {
        llmApiUrlOverride = llmRerank.api_url;
        llmModelOverride = llmRerank.model;
      } else {
        if (
          llmApiUrl === "https://api.openai.com/v1/chat/completions" ||
          llmApiUrl === "http://ollama:11434"
        ) {
          llmApiUrlOverride = "";
        }
        if (llmModel === "gpt-4o-mini") {
          llmModelOverride = "";
        }
      }
    } else {
      llmProviderOverride = savedMode === "cloud" ? llmRerank.provider : "";
      llmApiUrlOverride =
        savedMode === "cloud" && llmRerank.api_url
          ? llmRerank.api_url
          : "https://api.openai.com/v1/chat/completions";
      llmModelOverride =
        savedMode === "cloud" && llmRerank.model
          ? llmRerank.model
          : "gpt-4o-mini";
    }
  }

  async function loadLlmCatalog() {
    if (llmCatalogLoading) return;
    llmCatalogLoading = true;
    llmCatalogError = "";
    try {
      const response = await fetch("/api/llm/models", {
        headers: data.user?.profile_id ? profileHeaders : undefined,
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        llmCatalogError = payloadErrorMessage(
          body,
          "Could not load models.dev catalog.",
        );
        return;
      }
      llmCatalogProviders = Array.isArray(body?.providers) ? body.providers : [];
      llmCatalogLoaded = true;
      llmActiveFilter = "none";
      llmCatalogImmediate = true;
    } catch (error) {
      llmCatalogError = clientFetchErrorMessage(
        error,
        "Could not load models.dev catalog.",
      );
    } finally {
      llmCatalogLoading = false;
    }
  }

  async function loadLocalLlmModels() {
    if (llmLocalModelsLoading) return;
    llmLocalModelsLoading = true;
    llmLocalModelsError = "";
    try {
      const typedKey = llmApiKeyDraft.trim();
      const targetUrl = effectiveLlmApiUrl;
      const reuseSavedKey = !typedKey && canReuseSavedLlmKey;
      let response: Response;
      if (typedKey || reuseSavedKey) {
        response = await fetch("/api/llm/models", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            ...(data.user?.profile_id ? profileHeaders : {}),
          },
          body: JSON.stringify({
            mode: llmMode,
            api_url: targetUrl,
            api_key: typedKey,
            use_saved_key: reuseSavedKey,
          }),
        });
      } else {
        const params = new URLSearchParams({
          mode: llmMode,
        });
        if (targetUrl) params.set("api_url", targetUrl);
        response = await fetch(`/api/llm/models?${params.toString()}`, {
          headers: data.user?.profile_id ? profileHeaders : undefined,
        });
      }
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        llmLocalModelsError = payloadErrorMessage(
          body,
          "Could not discover models from endpoint.",
        );
        return;
      }
      const models = Array.isArray(body?.models) ? body.models : [];
      llmLocalModels = models;
      llmLocalModelsLoaded = true;
      llmLocalModelsImmediate = true;
      if (!llmModel.trim() && models.length > 0) {
        llmModelOverride = models[0].id;
      }
      if (models.length === 0) {
        llmLocalModelsError =
          "Connected, but no installed models were returned. Enter a model ID manually.";
      }
    } catch (error) {
      llmLocalModelsError = clientFetchErrorMessage(
        error,
        "Could not discover models from endpoint.",
      );
    } finally {
      llmLocalModelsLoading = false;
    }
  }

  function handleLlmProviderChange(providerId: string) {
    const selection = selectLlmCatalogProvider(providerId, llmCatalogProviders);
    llmProviderOverride = selection.provider;
    llmModelSearch = "";
    llmActiveFilter = "none";
    llmCatalogImmediate = true;
    if (selection.apiUrl !== null) {
      llmApiUrlOverride = selection.apiUrl;
    }
    if (selection.model !== null) {
      llmModelOverride = selection.model;
    }
  }

  $effect(() => {
    if (activeView !== "settings") return;
    if (untrack(() => backupStatus) !== null) return;
    const capturedProfileId = data.user?.profile_id ?? "";
    const headers = profileHeaders;
    const controller = new AbortController();
    void fetch("/api/backups", { headers, signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error("Backup status unavailable");
        const status: BackupStatus = await response.json();
        if (
          !controller.signal.aborted &&
          (data.user?.profile_id ?? "") === capturedProfileId
        ) {
          backupStatus = status;
        }
      })
      .catch(() => {
        if (
          !controller.signal.aborted &&
          (data.user?.profile_id ?? "") === capturedProfileId
        ) {
          backupStatus = fallbackBackupStatus;
        }
      });
    return () => controller.abort();
  });

  let catalogQualityPollStopped = $state(false);
  let initialCatalogQualityAbortController: AbortController | null = null;

  $effect(() => {
    if (activeView !== "settings" || restoreFenced) return;
    if (untrack(() => hasLoadedCatalogQuality || Boolean(data.catalogQuality))) return;
    const capturedProfileId = data.user?.profile_id ?? "";
    const headers = profileHeaders;
    const controller = new AbortController();
    initialCatalogQualityAbortController = controller;
    void fetch("/api/candidates/quality", { headers, signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) return;
        const quality = normalizeCatalogQuality(await response.json());
        if (
          !controller.signal.aborted &&
          (data.user?.profile_id ?? "") === capturedProfileId
        ) {
          catalogQuality = quality;
          hasLoadedCatalogQuality = true;
        }
      })
      .catch(() => {
        // Settings remains usable if catalog status is temporarily unavailable.
      })
      .finally(() => {
        if (initialCatalogQualityAbortController === controller) {
          initialCatalogQualityAbortController = null;
        }
      });
    return () => {
      controller.abort();
      if (initialCatalogQualityAbortController === controller) {
        initialCatalogQualityAbortController = null;
      }
    };
  });

  const catalogAudit = $derived(catalogQuality.audit);
  const isCatalogAuditActive = $derived(
    Boolean(catalogAudit.active || catalogAuditJobRunning),
  );
  const catalogStatusCounts = $derived.by(() => {
    const counts: Record<string, number> = {};
    for (const item of catalogQuality.statuses) {
      counts[item.quality_status] = item.count;
    }
    return {
      accepted: counts.accepted ?? 0,
      quarantine: counts.quarantine ?? 0,
      pending: counts.pending ?? 0,
    };
  });
  const catalogOutageQuarantineCount = $derived(
    getQuarantinedOutageCount(catalogQuality),
  );
  const eligibleQuarantinedCount = $derived(
    catalogAudit.quarantined_remaining ?? catalogStatusCounts.quarantine,
  );
  const canRetryCatalogChecks = $derived(
    eligibleQuarantinedCount > 0 ||
      catalogAudit.status === "failed" ||
      catalogAudit.can_retry,
  );
  const catalogAuditPercent = $derived(
    Math.round(Math.max(0, Math.min(1, catalogAudit.progress)) * 100),
  );
  const catalogAuditStatusMessage = $derived(
    catalogAudit.status === "failed"
      ? "Catalog audit needs retry."
      : catalogAudit.active
        ? `${catalogAudit.mode === "full" ? "Full" : "Incremental"} catalog audit ${
            catalogAudit.status === "queued" ? "queued" : "running"
          }.`
        : catalogAudit.status === "paused"
          ? "Catalog audit paused."
          : catalogAudit.remaining > 0
            ? "Catalog audit has books due."
            : "Catalog audit up to date.",
  );

  const catalogQualityPoller = createCatalogQualityPoller({
    getProfileHeaders: () => profileHeaders,
    onUpdate: (next) => {
      catalogQuality = next;
    },
    onResetOverride: () => {
      catalogQualityPollStopped = false;
    },
    onStop: () => {
      catalogQualityPollStopped = true;
    },
    onInvalidate: async () => {
      await onCatalogAuditCompleted();
    },
  });

  $effect(() => {
    onRegisterCatalogPoller?.({
      reset: () => catalogQualityPoller.reset(),
      abortInFlight: () => {
        initialCatalogQualityAbortController?.abort();
        catalogQualityPoller.abortInFlight();
      },
    });
    return () => {
      onRegisterCatalogPoller?.(null);
    };
  });

  $effect(() => {
    if (typeof window === "undefined") return;
    if (
      restoreFenced ||
      catalogAuditJobRunning ||
      !shouldPollCatalogAudit(activeView, { active: isCatalogAuditActive }) ||
      catalogQualityPollStopped
    ) {
      return;
    }
    return catalogQualityPoller.start();
  });

  let revokedApiTokenIds = $state(new Set<number>());
  let apiTokenScope = $state<ApiTokenScope>(DEFAULT_API_TOKEN_SCOPE);
  let apiTokenExpiration = $state<ApiTokenExpirationPreset>(
    DEFAULT_API_TOKEN_EXPIRATION,
  );
  let customApiTokenDate = $state("");
  const minCustomApiTokenDate = $derived(utcDateInputOffset(1));
  const maxCustomApiTokenDate = $derived(utcDateInputOffset(366));
  const apiTokens = $derived(
    profile.api_tokens.filter(
      (token) => !token.revoked_at && !revokedApiTokenIds.has(token.id),
    ),
  );
  let revokedFeedTokenIds = $state(new Set<number>());
  let feedTokenExpiration = $state<ApiTokenExpirationPreset>("never");
  let customFeedTokenDate = $state("");
  const feedTokens = $derived(
    (profile.feed_tokens ?? []).filter(
      (token) => !token.revoked_at && !revokedFeedTokenIds.has(token.id),
    ),
  );
  const feedSupportedSavedViews = $derived(
    normalizeSavedFilterPresets(profile.saved_filter_presets ?? []).filter(
      (preset) =>
        (preset.view === "discover" || preset.view === "saved") &&
        !(
          preset.filters.search_mode === "semantic" &&
          preset.filters.q.trim().length > 0
        ),
    ),
  );

  let digestEnabledOverride = $state<boolean | null>(null);
  let digestOnlyNewOverride = $state<boolean | null>(null);
  let digestIncludeQuoteResurfaceOverride = $state<boolean | null>(null);
  let digestIncludeDeadlinesOverride = $state<boolean | null>(null);
  let digestDeadlineLookaheadDaysOverride = $state<string | null>(null);
  let digestIncludeReadingAnniversariesOverride = $state<boolean | null>(null);
  let digestDiscordOverride = $state<boolean | null>(null);
  let digestEmailOverride = $state<boolean | null>(null);
  let digestDayOverride = $state<number | null>(null);
  let digestTimeOverride = $state<string | null>(null);
  let digestTimezoneOverride = $state<string | null>(null);
  let digestMinimumScoreOverride = $state<string | null>(null);
  let digestMaximumBooksOverride = $state<string | null>(null);
  let digestFilterPresetIdOverride = $state<string | null>(null);
  let digestAppUrlOverride = $state<string | null>(null);
  let digestEmailToOverride = $state<string | null>(null);
  let digestEmailFromOverride = $state<string | null>(null);
  let digestSmtpHostOverride = $state<string | null>(null);
  let digestSmtpPortOverride = $state<string | null>(null);
  let digestSmtpSecurityOverride = $state<"none" | "starttls" | "ssl" | null>(
    null,
  );
  let digestWebhookOverride = $state<boolean | null>(null);
  let digestWebhookFormatOverride = $state<"json" | "text" | null>(null);
  let digestDiscordWebhook = $state("");
  let digestClearDiscord = $state(false);
  let digestSmtpUsername = $state("");
  let digestSmtpPassword = $state("");
  let digestClearSmtpCredentials = $state(false);
  let digestWebhookUrl = $state("");
  let digestWebhookAuthHeader = $state("");
  let digestWebhookSecret = $state("");
  let digestClearWebhook = $state(false);
  let digestClearWebhookAuthHeader = $state(false);
  let digestClearWebhookSecret = $state(false);
  type DigestPreviewBook = {
    id: number;
    title: string;
    author: string;
    score: number;
    source_name?: string | null;
  };
  type DigestPreviewResurfacedQuote = {
    id: number;
    read_id: number;
    quote_text: string;
    book_title: string;
    book_author: string;
    location_type: BookQuoteLocationType | null;
    location_value: string | null;
    note: string;
  };
  type DigestPreviewDeadline = {
    kind: "loan_due" | "hold_pickup" | "deferral_wakeup";
    id: number;
    title: string;
    author: string;
    date: string;
    days_until: number;
    overdue: boolean;
    counterparty: string | null;
    direction: "lent" | "borrowed" | "hold" | null;
    hold_status: "waiting" | "ready" | "suspended" | null;
  };
  type DigestPreviewAnniversary = {
    completion_id: number;
    read_id: number;
    title: string;
    author: string;
    read_at: string;
    anniversary_date: string;
    day_offset: number;
    years_ago: number;
    rating: number | null;
    review_excerpt: string;
  };
  type DigestPreviewData = {
    period: string;
    items: DigestPreviewBook[];
    count: number;
    minimum_score: number;
    maximum_books: number;
    filter_preset_id: string;
    filter_preset_name: string | null;
    filter_preset_missing: boolean;
    include_quote_resurface: boolean;
    resurfaced_quote: DigestPreviewResurfacedQuote | null;
    include_deadlines: boolean;
    deadline_lookahead_days: number;
    upcoming_deadlines: DigestPreviewDeadline[];
    include_reading_anniversaries: boolean;
    reading_anniversaries: DigestPreviewAnniversary[];
  };

  function digestDeadlineKindLabel(deadline: DigestPreviewDeadline): string {
    if (deadline.kind === "loan_due") {
      return deadline.direction === "lent" ? "Lent book due" : "Loan due";
    }
    if (deadline.kind === "hold_pickup") {
      return "Hold pickup expires";
    }
    return "Snoozed book wakes";
  }
  let digestDiscordExpanded = $state(false);
  let digestEmailExpanded = $state(false);
  let digestWebhookExpanded = $state(false);
  let digestPreview = $state<DigestPreviewData | null>(null);
  let digestPreviewLoading = $state(false);
  let digestPreviewError = $state("");
  let digestPreviewAbortController: AbortController | null = null;
  let previousProfileId: string | undefined = untrack(
    () => data.user?.profile_id,
  );

  $effect(() => {
    const nextProfileId = data.user?.profile_id;
    if (previousProfileId === nextProfileId) return;
    previousProfileId = nextProfileId;
    digestPreviewAbortController?.abort();
    digestPreviewAbortController = null;
    digestPreview = null;
    digestPreviewError = "";
    digestPreviewLoading = false;
    digestDiscordExpanded = false;
    digestEmailExpanded = false;
    digestWebhookExpanded = false;
    revokedApiTokenIds = new Set();
    apiTokenScope = DEFAULT_API_TOKEN_SCOPE;
    apiTokenExpiration = DEFAULT_API_TOKEN_EXPIRATION;
    customApiTokenDate = "";
    revokedFeedTokenIds = new Set();
    feedTokenExpiration = "never";
    customFeedTokenDate = "";
    digestDeliveries = data.digestDeliveries ?? null;
  });

  $effect(() => {
    if (activeView !== "settings" || restoreFenced) return;
    if (untrack(() => digestDeliveries !== null || Array.isArray(data.digestDeliveries))) {
      return;
    }
    const capturedProfileId = data.user?.profile_id ?? "";
    const headers = profileHeaders;
    const controller = new AbortController();
    void fetch("/api/digest/deliveries", { headers, signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) return;
        const body = (await response.json().catch(() => null)) as {
          deliveries?: DigestDeliverySummary[];
        } | null;
        if (
          !controller.signal.aborted &&
          (data.user?.profile_id ?? "") === capturedProfileId
        ) {
          digestDeliveries = Array.isArray(body?.deliveries)
            ? body.deliveries
            : [];
        }
      })
      .catch(() => {
        // Settings remains usable if delivery history is temporarily unavailable.
      });
    return () => controller.abort();
  });

  const unreadableSecretSet = $derived(
    new Set(profile.unreadable_secrets ?? []),
  );
  const hasUnreadableSecret = (key: string) => unreadableSecretSet.has(key);
  const googleBooksKeySource = $derived(
    profile.google_books_key_source ??
      (profile.google_books_api_key_set ? "profile" : "none"),
  );
  const hasUnreadableNyt = $derived(unreadableSecretSet.has("nyt_api_key"));
  const hasUnreadableLibraryThing = $derived(
    unreadableSecretSet.has("association_librarything_api_key"),
  );
  const hiddenUnreadableCount = $derived(
    Number(hasUnreadableNyt) + Number(hasUnreadableLibraryThing),
  );
  const hasUnreadableDigestDiscord = $derived(
    unreadableSecretSet.has("digest_discord_webhook_url"),
  );
  const hasUnreadableDigestSmtp = $derived(
    unreadableSecretSet.has("digest_smtp_username") ||
      unreadableSecretSet.has("digest_smtp_password"),
  );
  const hasUnreadableDigestWebhookUrl = $derived(
    unreadableSecretSet.has("digest_webhook_url"),
  );
  const hasUnreadableDigestWebhookAuthHeader = $derived(
    unreadableSecretSet.has("digest_webhook_auth_header"),
  );
  const hasUnreadableDigestWebhookSecret = $derived(
    unreadableSecretSet.has("digest_webhook_secret"),
  );
  const hasUnreadableDigestWebhook = $derived(
    hasUnreadableDigestWebhookUrl ||
      hasUnreadableDigestWebhookAuthHeader ||
      hasUnreadableDigestWebhookSecret,
  );
  const hasUnreadableDigestSecret = $derived(
    hasUnreadableDigestDiscord ||
      hasUnreadableDigestSmtp ||
      hasUnreadableDigestWebhook,
  );
  const allDiscoverFilterPresets = $derived(
    normalizeSavedFilterPresets(profile.saved_filter_presets ?? []).filter(
      (preset) => preset.view === "discover",
    ),
  );
  const discoverFilterPresets = $derived(
    digestSupportedDiscoverPresets(allDiscoverFilterPresets),
  );
  const hasSemanticDiscoverPresets = $derived(
    allDiscoverFilterPresets.length > discoverFilterPresets.length,
  );
  const savedDigestFilterPresetId = $derived(
    String(profile.digest.filter_preset_id ?? "").trim(),
  );
  const savedDigestFilterPresetSemantic = $derived(
    savedDigestFilterPresetId !== "" &&
      allDiscoverFilterPresets.some(
        (preset) =>
          preset.id === savedDigestFilterPresetId &&
          !isDigestSupportedPreset(preset),
      ),
  );
  const savedDigestFilterPresetMissing = $derived(
    Boolean(profile.digest.filter_preset_missing) ||
      (savedDigestFilterPresetId !== "" &&
        !discoverFilterPresets.some(
          (preset) => preset.id === savedDigestFilterPresetId,
        )),
  );
  const effectiveSavedDigestFilterPresetId = $derived(
    savedDigestFilterPresetMissing ? "" : savedDigestFilterPresetId,
  );
  const digestFilterPresetId = $derived(
    digestFilterPresetIdOverride ?? effectiveSavedDigestFilterPresetId,
  );
  const selectedDigestFilterPreset = $derived(
    discoverFilterPresets.find((preset) => preset.id === digestFilterPresetId) ??
      null,
  );
  const digestSettings = $derived({
    ...profile.digest,
    filter_preset_missing: savedDigestFilterPresetMissing,
  });
  const digestEnabled = $derived(
    digestEnabledOverride ?? digestSettings.enabled,
  );
  const digestOnlyNew = $derived(
    digestOnlyNewOverride ?? digestSettings.only_new,
  );
  const digestIncludeQuoteResurface = $derived(
    digestIncludeQuoteResurfaceOverride ??
      Boolean(digestSettings.include_quote_resurface),
  );
  const digestIncludeDeadlines = $derived(
    digestIncludeDeadlinesOverride ??
      Boolean(digestSettings.include_deadlines),
  );
  const digestDeadlineLookaheadDays = $derived(
    digestDeadlineLookaheadDaysOverride ??
      String(digestSettings.deadline_lookahead_days ?? 14),
  );
  const digestIncludeReadingAnniversaries = $derived(
    digestIncludeReadingAnniversariesOverride ??
      Boolean(digestSettings.include_reading_anniversaries),
  );
  const digestDiscord = $derived(
    digestDiscordOverride ?? digestSettings.channels.includes("discord"),
  );
  const digestEmail = $derived(
    digestEmailOverride ?? digestSettings.channels.includes("email"),
  );
  const digestWebhook = $derived(
    digestWebhookOverride ?? digestSettings.channels.includes("webhook"),
  );
  const digestDay = $derived(digestDayOverride ?? digestSettings.day);
  const digestTime = $derived(digestTimeOverride ?? digestSettings.time);
  const digestTimezone = $derived(
    digestTimezoneOverride ?? digestSettings.timezone,
  );
  const digestMinimumScore = $derived(
    digestMinimumScoreOverride ?? String(digestSettings.minimum_score),
  );
  const digestMaximumBooks = $derived(
    digestMaximumBooksOverride ?? String(digestSettings.maximum_books),
  );
  const digestAppUrl = $derived(digestAppUrlOverride ?? digestSettings.app_url);
  const digestEmailTo = $derived(
    digestEmailToOverride ?? digestSettings.email_to,
  );
  const digestEmailFrom = $derived(
    digestEmailFromOverride ?? digestSettings.email_from,
  );
  const digestSmtpHost = $derived(
    digestSmtpHostOverride ?? digestSettings.smtp_host,
  );
  const digestSmtpPort = $derived(
    digestSmtpPortOverride ?? String(digestSettings.smtp_port),
  );
  const digestSmtpSecurity = $derived(
    digestSmtpSecurityOverride ?? digestSettings.smtp_security,
  );
  const digestWebhookFormat = $derived(
    digestWebhookFormatOverride ?? digestSettings.webhook_format ?? "json",
  );
  const digestDraft = $derived({
    enabled: digestEnabled,
    discord: digestDiscord,
    email: digestEmail,
    webhook: digestWebhook,
    day: digestDay,
    time: digestTime,
    timezone: digestTimezone,
    minimumScore: digestMinimumScore,
    maximumBooks: digestMaximumBooks,
    onlyNew: digestOnlyNew,
    includeQuoteResurface: digestIncludeQuoteResurface,
    includeDeadlines: digestIncludeDeadlines,
    deadlineLookaheadDays: digestDeadlineLookaheadDays,
    includeReadingAnniversaries: digestIncludeReadingAnniversaries,
    filterPresetId: digestFilterPresetId,
    appUrl: digestAppUrl,
    discordWebhook: digestDiscordWebhook,
    clearDiscord: digestClearDiscord,
    emailTo: digestEmailTo,
    emailFrom: digestEmailFrom,
    smtpHost: digestSmtpHost,
    smtpPort: digestSmtpPort,
    smtpSecurity: digestSmtpSecurity,
    smtpUsername: digestSmtpUsername,
    smtpPassword: digestSmtpPassword,
    clearSmtpCredentials: digestClearSmtpCredentials,
    webhookUrl: digestWebhookUrl,
    webhookFormat: digestWebhookFormat,
    webhookAuthHeader: digestWebhookAuthHeader,
    webhookSecret: digestWebhookSecret,
    clearWebhook: digestClearWebhook,
    clearWebhookAuthHeader: digestClearWebhookAuthHeader,
    clearWebhookSecret: digestClearWebhookSecret,
  });
  const digestDirty = $derived(
    hasUnsavedDigestChanges(digestSettings, digestDraft) ||
      (hasUnreadableDigestDiscord && digestClearDiscord) ||
      (hasUnreadableDigestSmtp && digestClearSmtpCredentials) ||
      (hasUnreadableDigestWebhookUrl && digestClearWebhook) ||
      (hasUnreadableDigestWebhookAuthHeader && digestClearWebhookAuthHeader) ||
      (hasUnreadableDigestWebhookSecret && digestClearWebhookSecret),
  );
  const showDiscordFields = $derived(
    digestDiscord || digestDiscordExpanded || hasUnreadableDigestDiscord,
  );
  const showEmailFields = $derived(
    digestEmail || digestEmailExpanded || hasUnreadableDigestSmtp,
  );
  const showWebhookFields = $derived(
    digestWebhook || digestWebhookExpanded || hasUnreadableDigestWebhook,
  );
  const channelDigestDeliveries = $derived(visibleDigestDeliveries(digestSettings));
  const sentDigestEditionList = $derived(
    sentDigestEditions(
      digestDeliveries ?? data.digestDeliveries ?? null,
      digestSettings,
    ),
  );
  const digestDeliveryStatusMessage = $derived(
    channelDigestDeliveries
      .map(
        (delivery) =>
          `Last ${delivery.channel} delivery: ${delivery.status}${delivery.error ? `. ${delivery.error}` : ""}`,
      )
      .join(" "),
  );
  const digestPreviewStatusMessage = $derived(
    digestPreviewLoading
      ? "Loading matching books for weekly digest preview."
      : digestPreview
        ? digestPreview.count === 0
          ? `Preview matched 0 books${digestPreview.filter_preset_name ? ` in ${digestPreview.filter_preset_name}` : ""} at minimum score ${digestPreview.minimum_score}.`
          : `Preview matched ${digestPreview.count} book${digestPreview.count === 1 ? "" : "s"}${digestPreview.filter_preset_name ? ` in ${digestPreview.filter_preset_name}` : ""} at minimum score ${digestPreview.minimum_score}.`
        : "",
  );

  async function loadDigestPreview() {
    if (digestPreviewLoading) return;
    const controller = new AbortController();
    digestPreviewAbortController = controller;
    digestPreviewLoading = true;
    digestPreviewError = "";
    try {
      const response = await fetch("/api/digest/preview", {
        headers: profileHeaders,
        signal: controller.signal,
      });
      const body = await response.json().catch(() => ({}));
      if (controller.signal.aborted) return;
      if (!response.ok) {
        digestPreviewError = payloadErrorMessage(
          body,
          "Could not load digest preview.",
        );
        return;
      }
      const items = Array.isArray(body?.items) ? body.items : [];
      digestPreview = {
        period: typeof body?.period === "string" ? body.period : "",
        items,
        count: typeof body?.count === "number" ? body.count : items.length,
        minimum_score:
          typeof body?.minimum_score === "number"
            ? body.minimum_score
            : digestSettings.minimum_score,
        maximum_books:
          typeof body?.maximum_books === "number"
            ? body.maximum_books
            : digestSettings.maximum_books,
        filter_preset_id:
          typeof body?.filter_preset_id === "string"
            ? body.filter_preset_id.trim()
            : "",
        filter_preset_name:
          typeof body?.filter_preset_name === "string" &&
          body.filter_preset_name.trim()
            ? body.filter_preset_name.trim()
            : null,
        filter_preset_missing: Boolean(body?.filter_preset_missing),
        include_quote_resurface: Boolean(body?.include_quote_resurface),
        resurfaced_quote:
          body?.resurfaced_quote &&
          typeof body.resurfaced_quote === "object" &&
          typeof body.resurfaced_quote.quote_text === "string" &&
          body.resurfaced_quote.quote_text.trim()
            ? {
                id: Number(body.resurfaced_quote.id ?? 0),
                read_id: Number(body.resurfaced_quote.read_id ?? 0),
                quote_text: body.resurfaced_quote.quote_text.trim(),
                book_title: String(body.resurfaced_quote.book_title ?? ""),
                book_author: String(body.resurfaced_quote.book_author ?? ""),
                location_type:
                  body.resurfaced_quote.location_type === "page" ||
                  body.resurfaced_quote.location_type === "chapter" ||
                  body.resurfaced_quote.location_type === "percent"
                    ? body.resurfaced_quote.location_type
                    : null,
                location_value:
                  typeof body.resurfaced_quote.location_value === "string" &&
                  body.resurfaced_quote.location_value.trim()
                    ? body.resurfaced_quote.location_value.trim()
                    : null,
                note: String(body.resurfaced_quote.note ?? ""),
              }
            : null,
        include_deadlines: Boolean(body?.include_deadlines),
        deadline_lookahead_days:
          typeof body?.deadline_lookahead_days === "number"
            ? body.deadline_lookahead_days
            : (digestSettings.deadline_lookahead_days ?? 14),
        upcoming_deadlines: Array.isArray(body?.upcoming_deadlines)
          ? (body.upcoming_deadlines as unknown[])
              .filter(
                (entry): entry is Record<string, unknown> =>
                  Boolean(entry) && typeof entry === "object",
              )
              .map((entry) => ({
                kind:
                  entry.kind === "loan_due" ||
                  entry.kind === "hold_pickup" ||
                  entry.kind === "deferral_wakeup"
                    ? entry.kind
                    : ("loan_due" as const),
                id: Number(entry.id ?? 0),
                title: String(entry.title ?? ""),
                author: String(entry.author ?? ""),
                date: String(entry.date ?? ""),
                days_until: Number(entry.days_until ?? 0),
                overdue: Boolean(entry.overdue),
                counterparty:
                  typeof entry.counterparty === "string" &&
                  entry.counterparty.trim()
                    ? entry.counterparty.trim()
                    : null,
                direction:
                  entry.direction === "lent" ||
                  entry.direction === "borrowed" ||
                  entry.direction === "hold"
                    ? entry.direction
                    : null,
                hold_status:
                  entry.hold_status === "waiting" ||
                  entry.hold_status === "ready" ||
                  entry.hold_status === "suspended"
                    ? entry.hold_status
                    : null,
              }))
          : [],
        include_reading_anniversaries: Boolean(
          body?.include_reading_anniversaries,
        ),
        reading_anniversaries: Array.isArray(body?.reading_anniversaries)
          ? (body.reading_anniversaries as unknown[])
              .filter(
                (entry): entry is Record<string, unknown> =>
                  Boolean(entry) && typeof entry === "object",
              )
              .map((entry) => ({
                completion_id: Number(entry.completion_id ?? 0),
                read_id: Number(entry.read_id ?? 0),
                title: String(entry.title ?? ""),
                author: String(entry.author ?? ""),
                read_at: String(entry.read_at ?? ""),
                anniversary_date: String(entry.anniversary_date ?? ""),
                day_offset: Number(entry.day_offset ?? 0),
                years_ago: Number(entry.years_ago ?? 0),
                rating:
                  typeof entry.rating === "number" &&
                  Number.isFinite(entry.rating)
                    ? entry.rating
                    : null,
                review_excerpt: String(entry.review_excerpt ?? ""),
              }))
          : [],
      };
    } catch (error) {
      if (controller.signal.aborted) return;
      digestPreviewError = clientFetchErrorMessage(
        error,
        "Could not load digest preview.",
      );
    } finally {
      if (digestPreviewAbortController === controller) {
        digestPreviewAbortController = null;
        digestPreviewLoading = false;
      }
    }
  }

  function optimisticEmbeddings(formData: FormData) {
    const nextBackend = String(formData.get("backend") ?? "");
    const nextModel = String(formData.get("model") ?? "");
    const nextUrl = String(formData.get("url") ?? "");
    embeddingBackendOverride = nextBackend;
    embeddingModelOverride = nextModel;
    embeddingUrlOverride = nextUrl;
    return {
      commit: () => {
        embeddingBackendOverride = null;
        embeddingModelOverride = null;
        embeddingUrlOverride = null;
        embeddingApiKeyDraft = "";
        embeddingClearApiKey = false;
      },
      rollback: () => {
        embeddingBackendOverride = null;
        embeddingModelOverride = null;
        embeddingUrlOverride = null;
      },
    };
  }

  function optimisticLlmRerank(formData: FormData) {
    const next = applyLlmRerankFormOverrides(formData);
    const nextMode = parseLlmRerankMode(formData.get("mode"));
    llmEnabledOverride = next.enabled;
    llmModeOverride = nextMode;
    llmProviderOverride = next.provider;
    llmApiUrlOverride = next.apiUrl;
    llmModelOverride = next.model;
    const clear = () => {
      const reset = resetLlmRerankOverrides();
      llmEnabledOverride = reset.enabled;
      llmModeOverride = null;
      llmProviderOverride = reset.provider;
      llmApiUrlOverride = reset.apiUrl;
      llmModelOverride = reset.model;
    };
    return {
      commit: () => {
        clear();
        llmApiKeyDraft = "";
        llmClearApiKey = false;
      },
      rollback: clear,
    };
  }

  function optimisticRevokeToken(formData: FormData) {
    const id = Number(formData.get("id"));
    if (!Number.isInteger(id)) return;
    const previous = revokedApiTokenIds.has(id);
    revokedApiTokenIds = new Set([...revokedApiTokenIds, id]);
    return {
      commit: () => {
        const next = new Set(revokedApiTokenIds);
        next.delete(id);
        revokedApiTokenIds = next;
      },
      rollback: () => {
        if (previous) return;
        const next = new Set(revokedApiTokenIds);
        next.delete(id);
        revokedApiTokenIds = next;
      },
    };
  }

  function optimisticRevokeFeedToken(formData: FormData) {
    const id = Number(formData.get("id"));
    if (!Number.isInteger(id)) return;
    const previous = revokedFeedTokenIds.has(id);
    revokedFeedTokenIds = new Set([...revokedFeedTokenIds, id]);
    return {
      commit: () => {
        const next = new Set(revokedFeedTokenIds);
        next.delete(id);
        revokedFeedTokenIds = next;
      },
      rollback: () => {
        if (previous) return;
        const next = new Set(revokedFeedTokenIds);
        next.delete(id);
        revokedFeedTokenIds = next;
      },
    };
  }

  function optimisticDigestSettings(formData: FormData) {
    const previousOverrides = {
      enabled: digestEnabledOverride,
      onlyNew: digestOnlyNewOverride,
      includeQuoteResurface: digestIncludeQuoteResurfaceOverride,
      includeDeadlines: digestIncludeDeadlinesOverride,
      deadlineLookaheadDays: digestDeadlineLookaheadDaysOverride,
      includeReadingAnniversaries: digestIncludeReadingAnniversariesOverride,
      discord: digestDiscordOverride,
      email: digestEmailOverride,
      webhook: digestWebhookOverride,
      day: digestDayOverride,
      time: digestTimeOverride,
      timezone: digestTimezoneOverride,
      minimumScore: digestMinimumScoreOverride,
      maximumBooks: digestMaximumBooksOverride,
      filterPresetId: digestFilterPresetIdOverride,
      appUrl: digestAppUrlOverride,
      emailTo: digestEmailToOverride,
      emailFrom: digestEmailFromOverride,
      smtpHost: digestSmtpHostOverride,
      smtpPort: digestSmtpPortOverride,
      smtpSecurity: digestSmtpSecurityOverride,
      webhookFormat: digestWebhookFormatOverride,
    };
    const nextEnabled = formData.get("enabled") === "on";
    const nextOnlyNew = formData.get("onlyNew") === "on";
    const nextIncludeQuoteResurface =
      formData.get("includeQuoteResurface") === "on";
    const nextIncludeDeadlines = formData.get("includeDeadlines") === "on";
    const nextIncludeReadingAnniversaries =
      formData.get("includeReadingAnniversaries") === "on";
    const rawDeadlineLookahead = formData.get("deadlineLookaheadDays");
    const nextDeadlineLookaheadDays =
      rawDeadlineLookahead !== null && String(rawDeadlineLookahead).trim() !== ""
        ? String(rawDeadlineLookahead).trim()
        : digestDeadlineLookaheadDays;
    const nextFilterPresetId = String(formData.get("filterPresetId") ?? "").trim();
    const channels = formData.getAll("channels");
    const nextDiscord = channels.includes("discord");
    const nextEmail = channels.includes("email");
    const nextWebhook = channels.includes("webhook");
    digestEnabledOverride = nextEnabled;
    digestOnlyNewOverride = nextOnlyNew;
    digestIncludeQuoteResurfaceOverride = nextIncludeQuoteResurface;
    digestIncludeDeadlinesOverride = nextIncludeDeadlines;
    digestDeadlineLookaheadDaysOverride = nextDeadlineLookaheadDays;
    digestIncludeReadingAnniversariesOverride = nextIncludeReadingAnniversaries;
    digestFilterPresetIdOverride = nextFilterPresetId;
    digestDiscordOverride = nextDiscord;
    digestEmailOverride = nextEmail;
    digestWebhookOverride = nextWebhook;
    return {
      commit: () => {
        digestEnabledOverride = null;
        digestOnlyNewOverride = null;
        digestIncludeQuoteResurfaceOverride = null;
        digestIncludeDeadlinesOverride = null;
        digestDeadlineLookaheadDaysOverride = null;
        digestIncludeReadingAnniversariesOverride = null;
        digestDiscordOverride = null;
        digestEmailOverride = null;
        digestWebhookOverride = null;
        digestDayOverride = null;
        digestTimeOverride = null;
        digestTimezoneOverride = null;
        digestMinimumScoreOverride = null;
        digestMaximumBooksOverride = null;
        digestFilterPresetIdOverride = null;
        digestAppUrlOverride = null;
        digestEmailToOverride = null;
        digestEmailFromOverride = null;
        digestSmtpHostOverride = null;
        digestSmtpPortOverride = null;
        digestSmtpSecurityOverride = null;
        digestWebhookFormatOverride = null;
        digestDiscordWebhook = "";
        digestClearDiscord = false;
        digestSmtpUsername = "";
        digestSmtpPassword = "";
        digestClearSmtpCredentials = false;
        digestWebhookUrl = "";
        digestWebhookAuthHeader = "";
        digestWebhookSecret = "";
        digestClearWebhook = false;
        digestClearWebhookAuthHeader = false;
        digestClearWebhookSecret = false;
        digestPreview = null;
        digestPreviewError = "";
      },
      rollback: () => {
        digestEnabledOverride = previousOverrides.enabled;
        digestOnlyNewOverride = previousOverrides.onlyNew;
        digestIncludeQuoteResurfaceOverride =
          previousOverrides.includeQuoteResurface;
        digestIncludeDeadlinesOverride = previousOverrides.includeDeadlines;
        digestDeadlineLookaheadDaysOverride =
          previousOverrides.deadlineLookaheadDays;
        digestIncludeReadingAnniversariesOverride =
          previousOverrides.includeReadingAnniversaries;
        digestDiscordOverride = previousOverrides.discord;
        digestEmailOverride = previousOverrides.email;
        digestWebhookOverride = previousOverrides.webhook;
        digestDayOverride = previousOverrides.day;
        digestTimeOverride = previousOverrides.time;
        digestTimezoneOverride = previousOverrides.timezone;
        digestMinimumScoreOverride = previousOverrides.minimumScore;
        digestMaximumBooksOverride = previousOverrides.maximumBooks;
        digestFilterPresetIdOverride = previousOverrides.filterPresetId;
        digestAppUrlOverride = previousOverrides.appUrl;
        digestEmailToOverride = previousOverrides.emailTo;
        digestEmailFromOverride = previousOverrides.emailFrom;
        digestSmtpHostOverride = previousOverrides.smtpHost;
        digestSmtpPortOverride = previousOverrides.smtpPort;
        digestSmtpSecurityOverride = previousOverrides.smtpSecurity;
        digestWebhookFormatOverride = previousOverrides.webhookFormat;
      },
    };
  }

  async function copyApiToken() {
    apiTokenCopyStatus = null;
    await tick();
    apiTokenCopyStatus = await copyApiTokenText(
      revealedApiToken ?? "",
      navigator.clipboard,
    );
  }

  async function copyFeedUrl(url: string, label: string) {
    feedTokenCopyStatus = null;
    await tick();
    const result = await copyApiTokenText(url, navigator.clipboard);
    feedTokenCopyStatus = result.error
      ? result
      : { error: false, message: `${label} copied to clipboard.` };
  }

  let bookmarkletCopyStatus = $state<ApiTokenCopyStatus | null>(null);
  const bookmarkletOrigin = $derived(normalizeBookmarkletOrigin(page.url.origin));
  const bookmarkletHref = $derived(buildCheckBookBookmarklet(page.url.origin));

  async function copyBookmarkletUrl() {
    if (!bookmarkletHref) return;
    bookmarkletCopyStatus = null;
    await tick();
    const result = await copyApiTokenText(bookmarkletHref, navigator.clipboard);
    bookmarkletCopyStatus = result.error
      ? result
      : { error: false, message: "Bookmarklet URL copied to clipboard." };
  }

  const backupDisplayTime = new Intl.DateTimeFormat("en", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: "UTC",
  });

  function formatBackupTime(value: string | null) {
    if (!value) return "No successful backup yet";
    const date = new Date(value);
    return Number.isNaN(date.valueOf())
      ? "Unknown"
      : `${backupDisplayTime.format(date)} UTC`;
  }

  const backupDirectoryUnreadable = $derived(
    Boolean(
      backupStatus &&
        backupStatus.backups.length === 0 &&
        !restoreFenced &&
        backupStatus.last_error &&
        (backupStatus.recovery_hold ||
          backupStatus.last_error.includes("backup directory") ||
          backupStatus.last_error === "Backup status is temporarily unavailable."),
    ),
  );

  function backupOriginLabel(trigger: string | null | undefined) {
    if (trigger === "scheduled") return "Scheduled";
    if (trigger === "manual") return "Manual";
    if (trigger === "safety") return "Pre-restore safety";
    return "Saved snapshot";
  }

  function backupOriginBadgeClass(trigger: string | null | undefined) {
    if (trigger === "scheduled") return "preset-tonal-primary";
    if (trigger === "manual") return "preset-tonal-secondary";
    if (trigger === "safety") return "preset-tonal-warning";
    return "preset-tonal-surface";
  }

  function formatBackupCounts(backup: {
    reads_count?: number | null;
    shortlist_count?: number | null;
    sources_count?: number | null;
    unreadable_secrets_count?: number | null;
  }) {
    const parts: string[] = [];
    if (typeof backup.reads_count === "number") {
      parts.push(
        `${backup.reads_count} ${backup.reads_count === 1 ? "read" : "reads"}`,
      );
    }
    if (typeof backup.shortlist_count === "number") {
      parts.push(`${backup.shortlist_count} shortlisted`);
    }
    if (typeof backup.sources_count === "number") {
      parts.push(
        `${backup.sources_count} ${backup.sources_count === 1 ? "source" : "sources"}`,
      );
    }
    if (
      typeof backup.unreadable_secrets_count === "number" &&
      backup.unreadable_secrets_count > 0
    ) {
      parts.push(
        `${backup.unreadable_secrets_count} unreadable ${backup.unreadable_secrets_count === 1 ? "key" : "keys"} tolerated`,
      );
    }
    return parts.join(" · ");
  }

  function formatBackupSize(bytes: number) {
    if (bytes < 1024 * 1024)
      return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function formatStorageSize(bytes: number | undefined) {
    const safe = Math.max(0, Number(bytes ?? 0));
    if (safe === 0) return "0 KB";
    if (safe < 1024 * 1024)
      return `${Math.max(1, Math.round(safe / 1024))} KB`;
    if (safe < 1024 * 1024 * 1024)
      return `${(safe / (1024 * 1024)).toFixed(1)} MB`;
    return `${(safe / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function evidencePercent(
    usedBytes: number | undefined,
    quotaBytes: number | undefined,
  ) {
    const quota = Math.max(1, Number(quotaBytes ?? 2 * 1024 * 1024 * 1024));
    const used = Math.max(0, Number(usedBytes ?? 0));
    return Math.min(100, Math.round((used / quota) * 100));
  }

  function formatDeliveryDate(value: string | null | undefined) {
    if (!value) return "";
    const date = new Date(
      value.includes("T") ? value : `${value.replace(" ", "T")}Z`,
    );
    return Number.isNaN(date.valueOf())
      ? ""
      : date.toLocaleString(undefined, {
          dateStyle: "medium",
          timeStyle: "short",
        });
  }
  const mutedAuthors = $derived(profile.muted_authors ?? []);
  const followedAuthors = $derived(profile.followed_authors ?? []);
  const mutedSeries = $derived(profile.muted_series ?? []);
  const mutedGenres = $derived(profile.muted_genres ?? []);
  let muteGenreInput = $state("");
  let muteGenreMode = $state<MuteRuleMode>("hide");
  let muteGenreLabelInput = $state("");
  let muteRuleLabelDrafts = $state<Record<string, string>>({});
  function getMuteRuleLabelDraft(
    kind: "author" | "series" | "genre",
    key: string,
    saved?: string | null,
  ): string {
    const draftKey = `${kind}:${key}`;
    if (Object.prototype.hasOwnProperty.call(muteRuleLabelDrafts, draftKey)) {
      return muteRuleLabelDrafts[draftKey];
    }
    return saved ?? "";
  }
  function setMuteRuleLabelDraft(
    kind: "author" | "series" | "genre",
    key: string,
    value: string,
  ) {
    muteRuleLabelDrafts = {
      ...muteRuleLabelDrafts,
      [`${kind}:${key}`]: value,
    };
  }
  function clearMuteRuleLabelDraft(kind: "author" | "series" | "genre", key: string) {
    const draftKey = `${kind}:${key}`;
    if (!Object.prototype.hasOwnProperty.call(muteRuleLabelDrafts, draftKey)) return;
    const next = { ...muteRuleLabelDrafts };
    delete next[draftKey];
    muteRuleLabelDrafts = next;
  }
  const snoozeMonths = $derived(normalizeSnoozeMonths(profile.snooze_months));
  const contentWarningTerms = $derived(profile.content_warning_terms ?? []);
  const contentWarningMode = $derived(
    profile.content_warning_mode === "hide" ? "hide" : "flag",
  );
  let contentWarningInput = $state("");
</script>

<section class="mb-6 min-w-0 max-w-2xl">
  <h1
    tabindex="-1"
    data-view-heading
    class="text-reflow text-4xl font-semibold tracking-tight text-surface-950-50 sm:text-5xl"
  >
    Settings.
  </h1>
</section>
{#if visibleTab !== "backup" && (backupStatus?.last_error || backupStatus?.recovery_hold || hiddenUnreadableCount > 0)}
  <div class="mb-5 flex flex-wrap items-center justify-between gap-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm" role="alert">
    <span>Backups or saved keys need attention.</span>
    <button type="button" class="btn btn-sm min-h-9 preset-filled-warning-500" onclick={() => (activeTab = "backup")}>Open Backup</button>
  </div>
{/if}
<SegmentedTabs
  tabs={SETTINGS_TABS.map((tab) => ({ ...tab, disabled: restoreFenced && tab.value !== "backup" }))}
  value={visibleTab}
  onSelect={(tab) => (activeTab = tab)}
  ariaLabel="Settings sections"
  idPrefix="settings-tab"
  panelId="settings-active-panel"
  activeClass="preset-filled-secondary-500"
  inactiveClass="bg-surface-500/10 text-surface-800-200 hover:bg-surface-500/20 hover:text-surface-950-50"
  class="mb-5 grid min-w-0 grid-cols-2 gap-2 sm:flex sm:flex-wrap"
/>
<div
  id="settings-active-panel"
  role="tabpanel"
  tabindex="0"
  aria-labelledby={`settings-tab-${visibleTab}`}
  class="settings-panel grid min-w-0 gap-5 lg:grid-cols-2"
>
  <section
    id="backup-recovery"
    hidden={visibleTab !== "backup"}
    aria-labelledby="settings-backup-heading"
    bind:this={backupRecoverySection}
    tabindex="-1"
    class={`card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2 ${restoreFenced ? "border border-warning-500/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-warning-500" : ""}`}
  >
    <StatusRegion
      message={backupStatus ? "" : "Loading backup status…"}
      immediate
      announceOnMount
      paused={activeView !== "settings"}
    />
    <StatusRegion
      role="alert"
      message={backupStatus?.last_error && (!restoreFenced || backupStatus.last_error !== restoreFenceDetail) ? backupStatus.last_error : ""}
      immediate
      announceOnMount
      paused={activeView !== "settings"}
    />
    {#if backupStatus}
    <div class="mb-5 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary"><Database size={19} /></span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2 id="settings-backup-heading" class="text-lg font-semibold text-surface-950-50">Backup &amp; recovery</h2>
          {#if restoreFenced}
            <span class="badge preset-tonal-warning">Recovery mode</span>
          {/if}
          {#if backupStatus.recovery_hold}
            <span class="badge preset-tonal-warning">Recovery hold · backups paused</span>
          {:else}
            <span class={`badge ${backupStatus.enabled ? "preset-tonal-success" : "preset-tonal-surface"}`}>
              {backupStatus.enabled ? `Every ${backupStatus.interval_hours} hours` : "Scheduled backups off"}
            </span>
          {/if}
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          {#if !backupDirectoryUnreadable || backupStatus.last_success_at}
            Last successful backup: <strong class="font-medium text-surface-950-50">{formatBackupTime(backupStatus.last_success_at)}</strong>.
          {/if}
          {#if backupStatus.recovery_hold}
            {#if backupStatus.recovery_hold_at}
              Scheduled snapshots and retention pruning are paused until an operator releases the recovery hold via the recovery CLI.
            {:else}
              Scheduled snapshots and retention pruning are paused because recovery-hold status could not be read from the current database.
            {/if}
          {:else if backupStatus.enabled}
            Bookward keeps the latest {backupStatus.retention_count} scheduled or manual snapshots, plus pre-restore safety copies in a separate bucket.
          {/if}
        </p>
      </div>
    </div>

    {#if restoreFenced && restoreFenceDetail}
      <div class="mb-4 flex items-start gap-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm" role="alert">
        <TriangleAlert size={18} class="mt-0.5 shrink-0" />
        <div class="min-w-0 flex-1">
          <p class="font-semibold">Database recovery mode</p>
          <p class="mt-1 leading-6">{restoreFenceDetail}</p>
        </div>
      </div>
    {/if}

    {#if backupStatus.recovery_hold}
      <div class="mb-4 border-l-2 border-warning-500 preset-tonal-warning p-4 text-sm leading-6" role="alert">
        <div class="flex items-start gap-2.5">
          <TriangleAlert size={18} class="mt-0.5 shrink-0" />
          <div class="min-w-0 flex-1">
            {#if backupStatus.recovery_hold_at}
              {const releaseHoldProfileId = $derived(data.user?.profile_id?.trim() || "legacy")}
              <p class="font-semibold text-surface-950-50">Recovery hold active — scheduled backups are paused</p>
{#if backupStatus.backups.length === 0 && backupStatus.last_error}
                <p class="mt-1 text-surface-800-200">
                  Automatic snapshots and retention pruning remain paused while recovery snapshots on disk cannot be listed. Release the hold via <code class="code-reflow url-reflow">python -m afterword_engine.auth_admin release-hold {releaseHoldProfileId} --confirm</code> after restoring directory access.
                </p>
              {:else if backupStatus.backups.length === 0}
                <p class="mt-1 text-surface-800-200">
                  Automatic snapshots and retention pruning remain paused until a host operator releases the recovery hold with <code class="code-reflow url-reflow">python -m afterword_engine.auth_admin release-hold {releaseHoldProfileId} --confirm</code>.
                </p>
              {:else}
                <p class="mt-1 text-surface-800-200">
                  Automatic snapshots and retention pruning remain paused—even after restoring a backup or creating a manual snapshot—so {backupStatus.backups.length === 1 ? "the surviving recovery snapshot stays" : `all ${backupStatus.backups.length} recovery snapshots stay`} intact until a host operator releases the hold with <code class="code-reflow url-reflow">python -m afterword_engine.auth_admin release-hold {releaseHoldProfileId} --confirm</code>.
                </p>
              {/if}
            {:else}
              <p class="font-semibold text-surface-950-50">Scheduled backups paused — recovery hold status could not be read</p>
              <p class="mt-1 text-surface-800-200">
                Bookward could not read recovery-hold status from the current profile database, so automatic snapshots and retention pruning are paused to protect existing backups until database access recovers.
              </p>
            {/if}
          </div>
        </div>
      </div>
    {/if}

    {#if backupStatus.last_error && (!restoreFenced || backupStatus.last_error !== restoreFenceDetail)}
      <p class="mb-4 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6">{backupStatus.last_error}</p>
    {/if}

    {#if hiddenUnreadableCount > 0}
      <div
        class="mb-4 rounded-lg border border-warning-500/30 border-l-4 border-l-warning-500 preset-tonal-warning p-4"
        data-unreadable-credentials-warning
        role="alert"
      >
        <div class="flex items-start gap-3">
          <TriangleAlert size={18} class="mt-0.5 shrink-0 text-warning-700-300" />
          <div class="min-w-0 flex-1">
            <h3 class="text-reflow text-sm font-semibold text-surface-950-50">
              {hiddenUnreadableCount} saved {hiddenUnreadableCount === 1 ? "credential" : "credentials"} cannot be decrypted with the current key
            </h3>
            <p class="mt-1 text-xs leading-relaxed text-surface-800-200">
              Snapshots stay restorable by skipping known unreadable keys. Clear stale legacy credentials below to silence this warning.
            </p>
            <div class="mt-3 space-y-2">
              {#if hasUnreadableNyt}
                <div class="flex min-w-0 flex-col gap-2 rounded-container bg-surface-500/10 px-3 py-2 sm:flex-row sm:items-center sm:justify-between">
                  <span class="text-reflow min-w-0 text-xs font-medium text-surface-950-50">
                    New York Times Books API · <span class="font-normal text-surface-700-300">Unreadable saved key</span>
                  </span>
                  <form
                    class="shrink-0"
                    method="POST"
                    action="?/clearNytKey"
                    {@attach enhance(setPending("clear-nyt-key"))}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <button
                      class="btn btn-reflow min-h-9 border-warning-500/40 preset-tonal-warning px-3 py-1.5 text-xs font-medium text-surface-950-50"
                      type="submit"
                      disabled={restoreFenced}
                      aria-label="Clear saved key for New York Times Books API"
                      aria-disabled={isPending("clear-nyt-key")}
                      aria-busy={isPending("clear-nyt-key")}
                    >
                      {#if isPending("clear-nyt-key")}<RefreshCw size={14} class="animate-spin" />{/if}
                      Clear saved key
                    </button>
                  </form>
                </div>
              {/if}
              {#if hasUnreadableLibraryThing}
                <div class="flex min-w-0 flex-col gap-2 rounded-container bg-surface-500/10 px-3 py-2 sm:flex-row sm:items-center sm:justify-between">
                  <span class="text-reflow min-w-0 text-xs font-medium text-surface-950-50">
                    LibraryThing recommendations · <span class="font-normal text-surface-700-300">Unreadable saved key</span>
                  </span>
                  <form
                    class="shrink-0"
                    method="POST"
                    action="?/clearLibraryThingKey"
                    {@attach enhance(setPending("clear-librarything-key"))}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <button
                      class="btn btn-reflow min-h-9 border-warning-500/40 preset-tonal-warning px-3 py-1.5 text-xs font-medium text-surface-950-50"
                      type="submit"
                      disabled={restoreFenced}
                      aria-label="Clear saved key for LibraryThing recommendations"
                      aria-disabled={isPending("clear-librarything-key")}
                      aria-busy={isPending("clear-librarything-key")}
                    >
                      {#if isPending("clear-librarything-key")}<RefreshCw size={14} class="animate-spin" />{/if}
                      Clear saved key
                    </button>
                  </form>
                </div>
              {/if}
            </div>
          </div>
        </div>
      </div>
    {/if}

    <p class="mb-4 border-l-2 border-warning-500/50 preset-tonal-warning p-3 text-sm leading-6 text-surface-800-200">
      Backups contain private reading data, encrypted integration credentials, and a matching generated-key recovery file. Both files stay in the engine's private backup directory and are restored together. A configured <code class="url-reflow">AFTERWORD_SECRET_KEY</code> remains external and must stay the same. User accounts, active sign-in sessions, and personal <code class="url-reflow">bkw_</code> API tokens stay in the central account registry and are unaffected by profile restores.
    </p>

    <div class="mb-5 grid min-w-0 gap-4 p-4 sm:grid-cols-3 rounded-container bg-surface-500/10">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-xs font-medium text-surface-700-300">Live database</span>
          <span class={`badge text-xs ${backupStatus.auto_vacuum_mode === "incremental" ? "preset-tonal-success" : "preset-tonal-surface"}`}>
            {backupStatus.auto_vacuum_mode === "incremental" ? "Incremental vacuum" : "Legacy layout"}
          </span>
        </div>
        <p class="mt-1 text-xl font-semibold text-surface-950-50">
          {formatStorageSize(backupStatus.live_size_bytes ?? backupStatus.database_size_bytes)}
        </p>
        <p class="mt-1 text-xs leading-5 text-surface-700-300">
          {#if (backupStatus.reclaimable_bytes ?? 0) > 0}
            {formatStorageSize(backupStatus.reclaimable_bytes)} reclaimable free pages
          {:else}
            No uncompacted free pages
          {/if}
          {#if backupStatus.backups.length}
            · {formatStorageSize(backupStatus.backup_total_size_bytes)} across {backupStatus.backups.length} {backupStatus.backups.length === 1 ? "snapshot" : "snapshots"}
          {/if}
        </p>
      </div>

      <div class="flex min-w-0 flex-col justify-between gap-3">
        <div>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span id="settings-evidence-quota-heading" class="text-xs font-medium text-surface-700-300">Evidence quota</span>
            <span class={`badge text-xs ${backupStatus.evidence_status === "exceeded" ? "preset-tonal-error" : backupStatus.evidence_status === "warning" ? "preset-tonal-warning" : "preset-tonal-success"}`}>
              {backupStatus.evidence_status === "exceeded"
                ? "Quota reached"
                : backupStatus.evidence_status === "warning"
                  ? backupStatus.evidence_rotation_enabled
                    ? "Rotating soon"
                    : "Near quota"
                  : "Healthy"}
            </span>
          </div>
          <p class="mt-1 text-sm font-medium text-surface-950-50">
            {formatStorageSize(backupStatus.evidence_used_bytes)} <span class="font-normal text-surface-700-300">of {formatStorageSize(backupStatus.evidence_quota_bytes ?? 2 * 1024 * 1024 * 1024)}</span>
          </p>
          <div
            class="mt-2 h-2 w-full overflow-hidden bg-surface-200-800"
            role="progressbar"
            aria-label="Replay evidence quota usage"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={evidencePercent(backupStatus.evidence_used_bytes, backupStatus.evidence_quota_bytes)}
          >
            <div
              class={`h-full transition-all ${backupStatus.evidence_status === "exceeded" ? "bg-error-500" : backupStatus.evidence_status === "warning" ? "bg-warning-500" : "bg-primary-500"}`}
              style={`width: ${evidencePercent(backupStatus.evidence_used_bytes, backupStatus.evidence_quota_bytes)}%`}
            ></div>
          </div>
          <p class="mt-1 text-xs leading-5 text-surface-700-300">
            {#if backupStatus.evidence_rotation_enabled}
              Auto-rotates oldest unattributed snapshots above 80% down to 65%.
            {:else}
              Opt-in rotation is off; new captures degrade cleanly at 100%.
            {/if}
          </p>
        </div>
        <form method="POST" action="?/setEvidenceRotation" aria-labelledby="settings-evidence-quota-heading" {@attach enhance(setPending("toggle-evidence-rotation"))}>
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <input type="hidden" name="enabled" value={backupStatus.evidence_rotation_enabled ? "0" : "1"} />
          <button class="btn btn-reflow min-h-11 w-full preset-tonal-surface text-xs" type="submit" disabled={restoreFenced} aria-disabled={isPending("toggle-evidence-rotation")} aria-busy={isPending("toggle-evidence-rotation")}>
            {backupStatus.evidence_rotation_enabled ? "Pause evidence rotation" : "Enable evidence rotation"}
          </button>
        </form>
      </div>

      <div class="flex min-w-0 flex-col justify-between gap-3">
        <div>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-xs font-medium text-surface-700-300">Storage hygiene</span>
            <span class={`badge text-xs ${backupStatus.retention_enabled ? "preset-tonal-success" : "preset-tonal-surface"}`}>
              {backupStatus.retention_enabled ? "Retention active" : "Retention off"}
            </span>
          </div>
          <p class="mt-1 text-xs leading-5 text-surface-700-300">
            Compact storage reclaims unused SQLite pages and truncates the write-ahead log without deleting stored history.{#if backupStatus.auto_vacuum_mode && backupStatus.auto_vacuum_mode !== "incremental"} Compacting once upgrades this database to incremental vacuum.{/if}
          </p>
        </div>
        <div class="grid min-w-0 gap-2">
          <form method="POST" action="?/compactStorage" aria-labelledby="settings-compact-storage-button" {@attach enhance(setPending("compact-storage"))}>
            <ProfileField profileId={data.user?.profile_id} view={activeView} />
            <button id="settings-compact-storage-button" class="btn btn-reflow min-h-11 w-full preset-tonal-primary" type="submit" disabled={restoreFenced} aria-disabled={isPending("compact-storage")} aria-busy={isPending("compact-storage")}>
              <RefreshCw size={16} class={isPending("compact-storage") ? "animate-spin" : ""} /> Compact storage
            </button>
          </form>
          <form method="POST" action="?/setStorageRetention" aria-labelledby="settings-storage-retention-button" {@attach enhance(setPending("toggle-retention"))}>
            <ProfileField profileId={data.user?.profile_id} view={activeView} />
            <input type="hidden" name="enabled" value={backupStatus.retention_enabled ? "0" : "1"} />
            <button id="settings-storage-retention-button" class="btn btn-reflow min-h-11 w-full preset-tonal-surface text-xs" type="submit" disabled={restoreFenced} aria-disabled={isPending("toggle-retention")} aria-busy={isPending("toggle-retention")}>
              {backupStatus.retention_enabled ? "Pause automatic retention" : "Enable automatic retention"}
            </button>
          </form>
        </div>
      </div>
    </div>

    <div class="grid min-w-0 gap-5 lg:grid-cols-2">
      <div class="min-w-0">
        <form method="POST" action="?/createBackup" aria-labelledby="settings-create-backup-button" {@attach enhance(setPending("create-backup"))}>
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          {#if backupStatus.recovery_hold}
            <label class="mb-3 flex min-h-10 cursor-pointer items-center gap-3 text-xs leading-5 text-surface-800-200">
              <input class="checkbox size-6 shrink-0" type="checkbox" name="confirmRecoveryHold" value="CONFIRM" required />
              <span>Snapshot this current database while keeping the recovery hold active (all recovery snapshots stay retained until an operator releases the hold via the recovery CLI).</span>
            </label>
          {/if}
          <button id="settings-create-backup-button" class="btn btn-reflow min-h-11 w-full preset-filled-primary-500" type="submit" disabled={restoreFenced} aria-disabled={isPending("create-backup")} aria-busy={isPending("create-backup")}>
            {#if isPending("create-backup")}<RefreshCw size={16} class="animate-spin" />{:else}<Check size={16} />{/if} Create backup now
          </button>
        </form>
        <p class="mt-3 text-xs leading-5 text-surface-700-300">The snapshots and key recovery files are stored on the server and can be restored here.</p>
        <div class="mt-4 space-y-2">
          {#if backupStatus.backups.length}
            {#each backupStatus.backups as backup (backup.id)}
              {const summaryCounts = $derived(formatBackupCounts(backup))}
              <div class="min-w-0 border-b border-surface-200-800 py-2.5 text-sm last:border-0">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="min-w-0 font-medium text-surface-800-200">
                    <time datetime={backup.created_at}>{formatBackupTime(backup.created_at)}</time>
                  </span>
                  <div class="flex flex-wrap items-center gap-2">
                    <span class={`badge text-xs ${backupOriginBadgeClass(backup.trigger)}`}>
                      {backupOriginLabel(backup.trigger)}
                    </span>
                    <span class="text-xs text-surface-700-300">{formatBackupSize(backup.size_bytes)}</span>
                  </div>
                </div>
                {#if summaryCounts}
                  <p class="mt-1 text-xs leading-5 text-surface-700-300">{summaryCounts}</p>
                {/if}
              </div>
            {/each}
          {:else if backupDirectoryUnreadable}
            <p class="py-2 text-sm text-surface-700-300">Snapshots cannot be listed until backup directory access recovers.</p>
          {:else if backupStatus.recovery_hold}
            <p class="py-2 text-sm text-surface-700-300">No readable recovery snapshots were found in the backup directory.</p>
          {:else}
            <p class="py-2 text-sm text-surface-700-300">No backup files are available yet.</p>
          {/if}
        </div>
      </div>

      <div class="min-w-0 p-4 rounded-container bg-surface-500/10">
        <h3 id="settings-restore-backup-heading" class="font-semibold text-surface-950-50">Restore a backup</h3>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">{restoreFenced ? "Choose a valid snapshot below to replace the interrupted database and restore full library access." : "Restoring replaces this profile's reading database while keeping accounts, sign-in sessions, and API tokens in the central registry. Bookward first saves a separate pre-restore safety snapshot without pruning scheduled or manual backups."}</p>
        {#if backupStatus.recovery_hold}
          <p class="mt-1 text-sm leading-6 text-surface-700-300">The recovery hold remains active until an operator releases it via the recovery CLI.</p>
        {/if}
        {#if backupStatus.backups.length}
          <form class="mt-4 space-y-3" method="POST" action="?/restoreBackup" aria-labelledby="settings-restore-backup-heading" {@attach enhance(setPending("restore-backup"))}>
            <ProfileField profileId={data.user?.profile_id} view={activeView} />
            <label class="block min-w-0 text-sm font-medium text-surface-800-200">Backup<select class="select mt-2 w-full" name="backupId" required>
              {#each backupStatus.backups as backup (backup.id)}
                {const optionCounts = $derived(formatBackupCounts(backup))}
                <option value={backup.id}>{formatBackupTime(backup.created_at)} · {backupOriginLabel(backup.trigger)}{optionCounts ? ` · ${optionCounts}` : ""} · {formatBackupSize(backup.size_bytes)}</option>
              {/each}
            </select></label>
            <label class="block min-w-0 text-sm font-medium text-surface-800-200">Type RESTORE to confirm<input class="input mt-2 w-full" name="confirm" autocomplete="off" required pattern="RESTORE" /></label>
            <button class="btn btn-reflow min-h-11 w-full preset-filled-warning-500" type="submit" aria-disabled={isPending("restore-backup")} aria-busy={isPending("restore-backup")}>
              {#if isPending("restore-backup")}<RefreshCw size={16} class="animate-spin" />{:else}<RefreshCw size={16} />{/if} Restore selected backup
            </button>
          </form>
        {:else if restoreFenced}
          <p class="mt-4 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">No valid backup snapshots are available after the interrupted restore. Ask the host operator to clear the restore journal using the recovery CLI.</p>
        {:else if backupDirectoryUnreadable}
          <p class="mt-4 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">Recovery snapshots are unavailable because the backup directory could not be read.</p>
        {:else if backupStatus.recovery_hold}
          <p class="mt-4 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">No readable recovery snapshots were found in the backup directory.</p>
        {:else}
          <p class="mt-4 text-sm text-surface-700-300">Create a backup before using restore.</p>
        {/if}
      </div>
    </div>
    {:else}
      <h2 id="settings-backup-heading" class="text-lg font-semibold text-surface-950-50">Backup &amp; recovery</h2>
      <p class="mt-2 text-sm text-surface-700-300">Loading backup status…</p>
    {/if}
  </section>
  <div
    hidden={visibleTab === "backup"}
    class={`settings-panel grid min-w-0 gap-5 lg:col-span-2 lg:grid-cols-2 ${restoreFenced ? "pointer-events-none opacity-50 select-none" : ""}`}
    inert={restoreFenced || undefined}
    aria-disabled={restoreFenced ? "true" : undefined}
    data-recovery-locked={restoreFenced ? "true" : undefined}
  >
  <section
    hidden={visibleTab !== "library"}
    id="library-export"
    aria-labelledby="settings-library-export-heading"
    tabindex="-1"
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <StatusRegion
      message={libraryExportFormat === "ics"
        ? "Preparing upcoming releases (.ics) calendar export…"
        : libraryExportFormat === "reading_calendar"
          ? "Preparing reading calendar (.ics) export…"
          : libraryExportFormat === "html"
            ? "Preparing offline HTML catalog export…"
            : libraryExportFormat === "markdown_zip"
              ? "Preparing Markdown vault (.zip) export…"
              : libraryExportFormat
                ? `Preparing ${libraryExportFormat.toUpperCase()} library export…`
                : ""}
      immediate
      paused={activeView !== "settings"}
    />
    <StatusRegion
      role="alert"
      message={libraryExportError}
      immediate
      paused={activeView !== "settings"}
    />
    <div class="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
      <div class="flex min-w-0 items-start gap-3">
        <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
          ><Download size={19} /></span
        >
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-3">
            <h2
              id="settings-library-export-heading"
              class="text-reflow text-lg font-semibold text-surface-950-50"
            >
              Export your library
            </h2>
          </div>
          <p class="mt-1 text-sm leading-6 text-surface-700-300">
            Download a complete backup of your shelves, reading progress, and notes in CSV, JSON, offline HTML catalog, Markdown vault for Obsidian or Logseq, or iCalendar (.ics) formats.
          </p>
        </div>
      </div>
      <div class="flex flex-wrap items-center gap-2.5 min-w-0 max-w-full">
        <button
          class="btn btn-reflow min-h-11 preset-filled-primary-500"
          type="button"
          onclick={() => downloadLibraryExport("csv")}
          disabled={libraryExportFormat !== null}
          aria-busy={libraryExportFormat === "csv"}
        >
          {#if libraryExportFormat === "csv"}
            <RefreshCw size={16} class="animate-spin" /> Exporting CSV…
          {:else}
            <Download size={16} /> Download CSV
          {/if}
        </button>
        <button
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          type="button"
          onclick={() => downloadLibraryExport("json")}
          disabled={libraryExportFormat !== null}
          aria-busy={libraryExportFormat === "json"}
        >
          {#if libraryExportFormat === "json"}
            <RefreshCw size={16} class="animate-spin" /> Exporting JSON…
          {:else}
            <Download size={16} /> Download JSON
          {/if}
        </button>
        <button
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          type="button"
          data-settings-export-html
          onclick={() => downloadLibraryExport("html")}
          disabled={libraryExportFormat !== null}
          aria-busy={libraryExportFormat === "html"}
        >
          {#if libraryExportFormat === "html"}
            <RefreshCw size={16} class="animate-spin" /> Exporting HTML…
          {:else}
            <Download size={16} /> Download HTML catalog
          {/if}
        </button>
        <button
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          type="button"
          data-settings-export-markdown-zip
          onclick={() => downloadLibraryExport("markdown_zip")}
          disabled={libraryExportFormat !== null}
          aria-busy={libraryExportFormat === "markdown_zip"}
        >
          {#if libraryExportFormat === "markdown_zip"}
            <RefreshCw size={16} class="animate-spin" /> Exporting Markdown…
          {:else}
            <Download size={16} /> Download Markdown vault (.zip)
          {/if}
        </button>
        <button
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          type="button"
          data-settings-export-ics
          onclick={() => downloadLibraryExport("ics")}
          disabled={libraryExportFormat !== null}
          aria-busy={libraryExportFormat === "ics"}
        >
          {#if libraryExportFormat === "ics"}
            <RefreshCw size={16} class="animate-spin" /> Exporting .ics…
          {:else}
            <Download size={16} /> Upcoming releases (.ics)
          {/if}
        </button>
        <button
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          type="button"
          data-settings-export-reading-calendar
          onclick={() => downloadLibraryExport("reading_calendar")}
          disabled={libraryExportFormat !== null}
          aria-busy={libraryExportFormat === "reading_calendar"}
        >
          {#if libraryExportFormat === "reading_calendar"}
            <RefreshCw size={16} class="animate-spin" /> Exporting reading calendar…
          {:else}
            <Download size={16} /> Reading calendar (.ics)
          {/if}
        </button>
        {#if onOpenFindDuplicates}
          <button
            class="btn btn-reflow min-h-11 preset-tonal-surface"
            type="button"
            data-settings-find-duplicates
            onclick={() => onOpenFindDuplicates()}
          >
            Find duplicate books
          </button>
        {/if}
      </div>
    </div>
    <div class="mt-5 rounded-lg border border-surface-200-800 bg-surface-100-900/60 p-4">
      <p class="mb-3 text-xs font-medium tracking-wide text-surface-700-300">
        Markdown vault options
      </p>
      <div class="grid min-w-0 grid-cols-1 gap-3 md:grid-cols-3">
        <label
          class="block min-w-0 text-sm font-medium text-surface-800-200"
          for="settings-markdown-pkm-preset"
        >
          Vault preset
          <select
            id="settings-markdown-pkm-preset"
            data-settings-markdown-pkm-preset
            class="select mt-1.5 min-h-11 w-full"
            bind:value={markdownPkmPreset}
          >
            <option value="obsidian">Obsidian (YAML frontmatter)</option>
            <option value="logseq">Logseq (Page properties)</option>
            <option value="minimal">Minimal frontmatter</option>
          </select>
        </label>
        <label
          class="block min-w-0 text-sm font-medium text-surface-800-200"
          for="settings-markdown-filename-pattern"
        >
          Filename format
          <select
            id="settings-markdown-filename-pattern"
            data-settings-markdown-filename-pattern
            class="select mt-1.5 min-h-11 w-full"
            bind:value={markdownFilenamePattern}
          >
            <option value="title">Title</option>
            <option value="author_title">Author - Title</option>
            <option value="year_title">Year - Title</option>
          </select>
        </label>
        <label
          class="block min-w-0 text-sm font-medium text-surface-800-200"
          for="settings-markdown-folder-layout"
        >
          Folder layout
          <select
            id="settings-markdown-folder-layout"
            data-settings-markdown-folder-layout
            class="select mt-1.5 min-h-11 w-full"
            bind:value={markdownFolderLayout}
          >
            <option value="status">By status (reads, shortlist, decisions)</option>
            <option value="flat">Flat (archive root)</option>
          </select>
        </label>
      </div>
    </div>
    {#if libraryExportError}
      <p
        class="mt-4 border-l-2 border-error-500 preset-tonal-error p-3 text-sm leading-6"
        role="alert"
      >
        {libraryExportError}
      </p>
    {/if}
  </section>
  <form
    hidden={visibleTab !== "library"}
    aria-labelledby="settings-goodreads-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(0),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
    method="POST"
    action="?/connectGoodreads"
    {@attach enhance(setPending("goodreads-rss"))}
  >
    <ProfileField profileId={data.user?.profile_id} view={activeView} />
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
          ><BookOpen size={19} /></span
        >
        <h2
          id="settings-goodreads-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          Goodreads RSS
        </h2>
      </div>
    </div>
    <p class="mt-1 text-sm leading-6 text-surface-700-300">
      Pull your 100 most recent reads from a public read shelf each
      night at 02:00 UTC. Goodreads no longer shares read dates this
      way; import a CSV export to add them.
    </p>
    {#if profile.goodreads_rss_last_sync_at}
      <p class="mt-2 text-xs text-surface-700-300">
        Last successful sync (UTC): {profile.goodreads_rss_last_sync_at}
      </p>
    {/if}
    {#if profile.goodreads_rss_last_status === "failed"}
      <p class="mt-3 border-l-2 border-error-500 preset-tonal-error p-3 text-sm leading-6" role="alert">
        Goodreads RSS sync failed{#if profile.goodreads_rss_last_attempt_at} on <time datetime={profile.goodreads_rss_last_attempt_at}>{profile.goodreads_rss_last_attempt_at}</time> UTC{/if}.
        {profile.goodreads_rss_last_error || "Try syncing the feed again."}
      </p>
    {:else if profile.goodreads_rss_last_status === "succeeded" && profile.goodreads_rss_last_error}
      <p class="mt-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">
        {profile.goodreads_rss_last_error}
      </p>
    {/if}
    {#if hasUnreadableSecret("goodreads_rss_url")}
      <p class="mt-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">
        Saved Goodreads RSS feed could not be decrypted with the current encryption key. Save a new feed URL or remove the saved feed.
      </p>
    {/if}
    <label
      class="mt-5 block text-sm font-medium text-surface-800-200"
      >Public shelf RSS URL<input
        class="input mt-2"
        name="url"
        type="url"
        value={profile.goodreads_url}
        placeholder="https://www.goodreads.com/review/list_rss/…"
        required
      /></label
    ><button
      class="btn btn-reflow mt-5 min-h-11 w-full preset-filled-primary-500"
      type="submit"
      aria-disabled={isPending("goodreads-rss")}
      aria-busy={isPending("goodreads-rss")}
      >{#if isPending("goodreads-rss")}<RefreshCw
          size={16}
          class="animate-spin"
        />{:else}<RefreshCw size={16} />{/if} Save &amp; sync now</button
    >
    {#if profile.goodreads_url || hasUnreadableSecret("goodreads_rss_url")}
      <button
        class="btn btn-reflow mt-2 min-h-10 w-full preset-tonal-surface"
        type="submit"
        formaction="?/disconnectGoodreads"
        formnovalidate
        aria-disabled={isPending("goodreads-rss")}
      >Remove saved feed</button>
    {/if}
  </form>
  <form
    hidden={visibleTab !== "library"}
    id="csv-import-settings"
    aria-labelledby="settings-csv-import-heading"
    tabindex="-1"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(1),
    }}
    class="card scroll-mt-4 bg-surface-50-950/60 p-5 sm:p-6"
    method="POST"
    action="?/importCsv"
    enctype="multipart/form-data"
    onreset={handleCsvFormReset}
    {@attach enhance(submitLibraryImport)}
  >
    <ProfileField profileId={data.user?.profile_id} view={activeView} />
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary"
          ><Upload size={19} /></span
        >
        <h2
          id="settings-csv-import-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          Import a CSV file
        </h2>
      </div>
    </div>
    <p class="mt-1 text-sm leading-6 text-surface-700-300">
      Import completed books, ratings, and read dates from Bookward JSON exports, 9 built-in trackers, a Calibre <code>metadata.db</code> catalog, BibTeX (<code>.bib</code>) or RIS (<code>.ris</code>) reference exports, local <code>.epub</code> or <code>.opf</code> files, or any custom CSV/TSV with <code>Title</code> and <code>Author</code> columns. Bookward detects built-in formats automatically (including Bookward JSON library backups, plain-text <code>.txt</code> TSV exports, Libby <code>.json</code> timeline exports, and BibTeX/RIS bibliographies), restores structured collections from Bookward JSON (shortlist, decisions, lists, challenges, relationships, components, quotes, and custom fields), syncs <code>to-read</code> and <code>currently-reading</code> shelf priors, and extracts <code>.epub</code>/<code>.opf</code> metadata locally in your browser without uploading full ebook binaries. A Libby Timeline CSV or JSON export syncs active loans and holds and closes returned loans; it does not add finished reads.
    </p>
    <div
      class="mt-3.5 flex flex-wrap items-center gap-1.5 rounded-container bg-surface-500/10 px-3 py-2"
      data-testid="csv-recognized-columns"
    >
      <span class="mr-1 text-xs font-medium text-surface-700-300"
        >Recognized columns:</span
      >
      {#each ["Title", "Author", "Rating", "Status", "Date read", "ISBN", "Tags"] as col (col)}
        <code
          class="rounded bg-primary-500/15 px-1.5 py-0.5 font-mono text-xs text-primary-700-300"
          >{col}</code
        >
      {/each}
    </div>
    <div class="mt-4 min-w-0">
      <label
        class="block text-sm font-medium text-surface-800-200"
        for="csv-import-file">CSV, TSV, JSON, BibTeX, or RIS export</label
      >
      <div class="mt-2 flex flex-col gap-2.5 sm:flex-row sm:items-center">
        <input
          bind:this={csvFileInputEl}
          id="csv-import-file"
          class="input min-w-0 flex-1"
          name="file"
          type="file"
          accept=".csv,.tsv,.txt,.json,.db,.bib,.ris,text/csv,text/tab-separated-values,text/plain,application/json,application/x-sqlite3,application/vnd.sqlite3,application/x-bibtex,application/x-research-info-systems"
          onchange={handleCsvFileChange}
          required={selectedEpubOpfCount === 0}
        />
        <button
          class="btn btn-reflow min-h-11 shrink-0 preset-tonal-surface"
          type="button"
          onclick={downloadCsvTemplate}
          ><Download size={16} /> Download CSV template</button
        >
      </div>
      {#if epubPickerEnhanced}
        <div class="mt-3 rounded-container bg-surface-500/10 p-3">
          <label
            class="block text-sm font-medium text-surface-800-200"
            for="epub-import-file">Local EPUB or OPF files</label
          >
          <p class="mt-0.5 text-xs text-surface-700-300">
            Select one or more local <code>.epub</code> or <code>.opf</code> files. Only extracted metadata is sent to Bookward.
          </p>
          <input
            bind:this={epubFileInputEl}
            id="epub-import-file"
            class="input mt-2 w-full min-w-0"
            type="file"
            accept=".epub,.opf,application/epub+zip,application/oebps-package+xml"
            multiple
            onchange={handleEpubFileChange}
          />
          {#if selectedEpubOpfCount > 0}
            <p
              class="mt-2 text-xs text-surface-700-300"
              data-testid="epub-browser-extract-hint"
            >
              {selectedEpubOpfCount} local {selectedEpubOpfCount === 1 ? "ebook metadata file" : "ebook metadata files"} selected — metadata will be extracted in your browser before preview or import.
            </p>
          {/if}
        </div>
      {/if}
      {#if csvFileSelectionError}
        <p
          class="mt-2 border-l-2 border-error-500 preset-tonal-error px-3 py-2 text-xs leading-5"
          role="alert"
        >
          {csvFileSelectionError}
        </p>
      {/if}
    </div>
    {#if activeCsvPreview}
      {const previewIssues = $derived(combineCsvIssueRows(
        activeCsvPreview.skipReasons,
        activeCsvPreview.invalidRatingRows,
      ))}
      {const previewIssueCount =
        $derived(activeCsvPreview.skipped + activeCsvPreview.invalidRatings)}
      <div
        transition:slide={{ duration: motionDuration(180) }}
        class="mt-4 space-y-3 text-xs leading-5"
        data-csv-preview-panel
      >
        <div
          class={`rounded-r-lg border-l-4 px-3.5 py-2.5 ${isCsvPreviewWarning(activeCsvPreview) ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
        >
          <p class="text-reflow font-medium">
            {formatCsvPreviewSummary(activeCsvPreview)}
          </p>
        </div>

        {#if hasCsvColumnMapper && activeCsvPreview.sampleColumns && activeCsvPreview.sampleColumns.length > 0}
          {#if serializedCsvColumnMap}
            <input type="hidden" name="column_map" value={serializedCsvColumnMap} />
          {/if}
          <section
            class="space-y-3 rounded-container border border-surface-300-700/60 bg-surface-500/10 p-4"
            aria-labelledby="csv-column-mapping-heading"
            data-testid="csv-column-mapper"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3
                id="csv-column-mapping-heading"
                class="text-sm font-semibold text-surface-900-100"
              >
                Column mapping
              </h3>
              <span class="text-xs text-surface-700-300">
                {activeCsvPreview.sampleColumns.length} {activeCsvPreview.sampleColumns.length === 1 ? "column" : "columns"} detected
              </span>
            </div>
            <div class="overflow-x-auto rounded-container border border-surface-300-700/60 bg-surface-50-950">
              <table class="w-full border-collapse text-left">
                <thead>
                  <tr class="border-b border-surface-300-700/60 bg-surface-500/10">
                    <th class="px-3 py-2 font-mono text-[11px] font-medium tracking-wider text-surface-700-300 uppercase">
                      CSV column
                    </th>
                    <th class="px-3 py-2 font-mono text-[11px] font-medium tracking-wider text-surface-700-300 uppercase">
                      Sample values
                    </th>
                    <th class="px-3 py-2 font-mono text-[11px] font-medium tracking-wider text-surface-700-300 uppercase">
                      Bookward field
                    </th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-surface-300-700/50">
                  {#each activeCsvPreview.sampleColumns as col (col.header)}
                    <tr>
                      <td class="px-3 py-2.5 whitespace-nowrap">
                        <code class="inline-block rounded border border-surface-300-700/60 bg-surface-500/10 px-2 py-0.5 font-mono text-xs text-surface-900-100">
                          {col.header}
                        </code>
                      </td>
                      <td class="text-reflow px-3 py-2.5 text-xs text-surface-700-300">
                        {col.samples.length > 0 ? col.samples.join(", ") : "—"}
                      </td>
                      <td class="px-3 py-2.5">
                        <select
                          aria-label={`Bookward field for ${col.header}`}
                          class="select w-full min-w-40 text-xs"
                          value={csvColumnMap[col.header] ?? ""}
                          onchange={(event) =>
                            updateCsvColumnMapping(
                              col.header,
                              (event.currentTarget as HTMLSelectElement).value,
                            )}
                        >
                          <option value="">Ignore column</option>
                          {#each CSV_COLUMN_MAP_OPTIONS as opt (opt.value)}
                            <option value={opt.value}>{opt.label}</option>
                          {/each}
                        </select>
                      </td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
            {#if !csvColumnMapHasTitle}
              <p class="text-xs font-medium text-warning-700-300" role="alert">
                Map at least one column to Title (required) before previewing or importing.
              </p>
            {/if}
          </section>
        {/if}

        {#if (activeCsvPreview.matchedExisting ?? 0) > 0}
          <fieldset
            class="space-y-2.5 rounded-r-lg border-l-4 border-warning-500 preset-tonal-warning px-4 py-3"
            data-testid="csv-conflict-mode-fieldset"
          >
            <legend class="sr-only">
              {activeCsvPreview.matchedExisting} existing {activeCsvPreview.matchedExisting === 1 ? "book" : "books"} matched — choose how to handle updates
            </legend>
            <p class="font-semibold">
              {activeCsvPreview.matchedExisting} existing {activeCsvPreview.matchedExisting === 1 ? "book" : "books"} matched — choose how to handle updates
            </p>
            <div class="space-y-2">
              <label class="flex cursor-pointer items-start gap-2.5">
                <input
                  type="radio"
                  name="conflict_mode"
                  value="merge"
                  class="mt-0.5"
                  bind:group={csvConflictMode}
                />
                <span>Merge (default) — keep existing tags and fill blanks</span>
              </label>
              <label class="flex cursor-pointer items-start gap-2.5">
                <input
                  type="radio"
                  name="conflict_mode"
                  value="fill_missing"
                  class="mt-0.5"
                  bind:group={csvConflictMode}
                />
                <span>Fill missing fields only — never overwrite saved details</span>
              </label>
              <label class="flex cursor-pointer items-start gap-2.5">
                <input
                  type="radio"
                  name="conflict_mode"
                  value="replace"
                  class="mt-0.5"
                  bind:group={csvConflictMode}
                />
                <span>Use CSV values — replace titles, ratings, and tags from this file</span>
              </label>
            </div>
          </fieldset>
        {/if}

        {#if activeCsvPreview.invalidRatings > 0}
          <fieldset
            class="rounded-r-lg border-l-4 border-warning-500 preset-tonal-warning px-3.5 py-2.5"
          >
            <legend class="sr-only">Invalid rating handling</legend>
            <p class="mb-2 font-semibold">
              {activeCsvPreview.invalidRatings} invalid rating {activeCsvPreview.invalidRatings === 1 ? "cell" : "cells"}
            </p>
            <div class="flex flex-wrap items-center gap-x-5 gap-y-2">
              <label class="inline-flex cursor-pointer items-center gap-2">
                <input
                  type="radio"
                  name="invalid_rating_mode"
                  value="import_unrated"
                  bind:group={csvInvalidRatingMode}
                />
                <span>
                  Import {activeCsvPreview.invalidRatings === 1 ? "that 1 row" : `those ${activeCsvPreview.invalidRatings} rows`} as unrated
                </span>
              </label>
              <label class="inline-flex cursor-pointer items-center gap-2">
                <input
                  type="radio"
                  name="invalid_rating_mode"
                  value="skip_row"
                  bind:group={csvInvalidRatingMode}
                />
                <span>
                  Skip {activeCsvPreview.invalidRatings === 1 ? "that 1 row" : `those ${activeCsvPreview.invalidRatings} rows`}
                </span>
              </label>
            </div>
          </fieldset>
        {/if}

        {#if previewIssueCount > 0}
          <details
            class="rounded-container bg-surface-500/10 px-3.5 py-2.5"
            open={activeCsvPreview.invalidRatings > 0}
          >
            <summary class="min-h-8 cursor-pointer py-1 font-semibold select-none">
              Skipped &amp; invalid rows ({previewIssueCount})
            </summary>
            {#if previewIssues.length > 0}
              <ul class="mt-2 max-h-48 space-y-1.5 overflow-y-auto border-t border-surface-300-700/50 pt-2 font-mono">
                {#each previewIssues as item, idx (idx)}
                  <li class="text-reflow">
                    Row {item.rowNumber} · {item.title} · {item.reason}
                  </li>
                {/each}
              </ul>
            {/if}
            {#if activeCsvPreview.truncatedSkips || activeCsvPreview.truncatedInvalidRatings}
              <p class="mt-2 text-surface-700-300">
                Showing the first {previewIssues.length} diagnostic rows.
              </p>
            {/if}
          </details>
        {/if}

        {#if activeCsvPreview.duplicatesMerged > 0}
          <details
            class="rounded-container bg-surface-500/10 px-3.5 py-2.5"
          >
            <summary class="min-h-8 cursor-pointer py-1 font-semibold select-none">
              Merged duplicates ({activeCsvPreview.duplicatesMerged})
            </summary>
            {#if activeCsvPreview.duplicateRows.length > 0}
              <ul class="mt-2 max-h-48 space-y-1.5 overflow-y-auto border-t border-surface-300-700/50 pt-2 font-mono">
                {#each activeCsvPreview.duplicateRows as item, idx (idx)}
                  <li class="text-reflow">
                    Row {item.rowNumber} · {item.title} · {item.reason}
                  </li>
                {/each}
              </ul>
            {/if}
            {#if activeCsvPreview.truncatedDuplicates}
              <p class="mt-2 text-surface-700-300">
                Showing the first {activeCsvPreview.duplicateRows.length} merged duplicates.
              </p>
            {/if}
          </details>
        {/if}

        {#if activeCsvPreview.items.length > 0}
          <details
            class="rounded-container bg-surface-500/10 px-3.5 py-2.5"
          >
            <summary class="min-h-8 cursor-pointer py-1 font-semibold select-none">
              Sample parsed books ({activeCsvPreview.items.length}{#if activeCsvPreview.truncatedItems} of {activeCsvPreview.readyToImport}{/if})
            </summary>
            <ul class="mt-2 max-h-48 space-y-1.5 overflow-y-auto border-t border-surface-300-700/50 pt-2">
              {#each activeCsvPreview.items as item, idx (idx)}
                <li class="text-reflow flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
                  <span>
                    <span class="font-medium">{item.title}</span>{#if item.author}{" — "}{item.author}{/if}{#if item.rating != null}{" · "}{item.rating}★{/if}
                  </span>
                  {#if item.tags && item.tags.length > 0}
                    <span class="flex flex-wrap items-center gap-1" data-testid="csv-preview-item-tags">
                      {#each item.tags as tag (tag)}
                        <span class="badge preset-tonal-surface font-mono text-xs">{tag}</span>
                      {/each}
                    </span>
                  {/if}
                </li>
              {/each}
            </ul>
          </details>
        {/if}
      </div>
    {:else if activeCsvImport}
      {const importIssues = $derived(combineCsvIssueRows(
        activeCsvImport.skipReasons,
        activeCsvImport.invalidRatingRows,
      ))}
      {const importIssueCount =
        $derived(importIssues.length > 0
          ? Math.max(activeCsvImport.skipped, importIssues.length)
          : activeCsvImport.skipped + activeCsvImport.invalidRatings)}
      <div
        transition:slide={{ duration: motionDuration(180) }}
        class="mt-4 space-y-3 text-xs leading-5"
        data-csv-import-summary
      >
        <div
          class={`rounded-r-lg border-l-4 px-3.5 py-2.5 ${isCsvImportWarning(activeCsvImport) ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
        >
          <p class="text-reflow font-medium">
            {formatCsvImportSummary(activeCsvImport)}
          </p>
          {#if (activeCsvImport.uniqueTags ?? 0) > 0 && (activeCsvImport.taggedBooks ?? 0) > 0}
            <p class="mt-1.5">
              <button
                type="button"
                data-csv-manage-personal-tags
                class="focus-ring inline-flex min-h-8 items-center gap-1 rounded-md font-semibold underline underline-offset-2"
                onclick={focusPersonalTagsSection}
              >
                Manage personal tags
                <ArrowRight size={13} aria-hidden="true" />
              </button>
            </p>
          {/if}
        </div>

        {#if importIssueCount > 0}
          <details
            class="rounded-container bg-surface-500/10 px-3.5 py-2.5"
          >
            <summary class="min-h-8 cursor-pointer py-1 font-semibold select-none">
              Skipped &amp; invalid rows ({importIssueCount})
            </summary>
            {#if importIssues.length > 0}
              <ul class="mt-2 max-h-48 space-y-1.5 overflow-y-auto border-t border-surface-300-700/50 pt-2 font-mono">
                {#each importIssues as item, idx (idx)}
                  <li class="text-reflow">
                    Row {item.rowNumber} · {item.title} · {item.reason}
                  </li>
                {/each}
              </ul>
            {/if}
            {#if activeCsvImport.truncatedSkips || activeCsvImport.truncatedInvalidRatings}
              <p class="mt-2 text-surface-700-300">
                Showing the first {importIssues.length} diagnostic rows.
              </p>
            {/if}
          </details>
        {/if}

        {#if activeCsvImport.duplicatesMerged > 0}
          <details
            class="rounded-container bg-surface-500/10 px-3.5 py-2.5"
          >
            <summary class="min-h-8 cursor-pointer py-1 font-semibold select-none">
              Merged duplicates ({activeCsvImport.duplicatesMerged})
            </summary>
            {#if activeCsvImport.duplicateRows.length > 0}
              <ul class="mt-2 max-h-48 space-y-1.5 overflow-y-auto border-t border-surface-300-700/50 pt-2 font-mono">
                {#each activeCsvImport.duplicateRows as item, idx (idx)}
                  <li class="text-reflow">
                    Row {item.rowNumber} · {item.title} · {item.reason}
                  </li>
                {/each}
              </ul>
            {/if}
            {#if activeCsvImport.truncatedDuplicates}
              <p class="mt-2 text-surface-700-300">
                Showing the first {activeCsvImport.duplicateRows.length} merged duplicates.
              </p>
            {/if}
          </details>
        {/if}
      </div>
    {/if}
    <div class="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2">
      <button
        class="btn btn-reflow min-h-11 w-full preset-tonal-surface"
        type="submit"
        formaction="?/previewCsv"
        aria-disabled={extractingEpubMetadata || isPending("csv-import") || isPending("csv-import-preview")}
        aria-busy={extractingEpubMetadata || isPending("csv-import-preview")}
        >{#if extractingEpubMetadata || isPending("csv-import-preview")}<RefreshCw
            size={16}
            class="animate-spin"
          />{:else}<Search size={16} />{/if} Preview import</button
      >
      <button
        class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
        type="submit"
        aria-disabled={extractingEpubMetadata || isPending("csv-import") || isPending("csv-import-preview")}
        aria-busy={extractingEpubMetadata || isPending("csv-import")}
        >{#if extractingEpubMetadata || isPending("csv-import")}<RefreshCw
            size={16}
            class="animate-spin"
          />{:else}<Upload size={16} />{/if} {csvImportButtonLabel}</button
      >
    </div>
  </form>
  <form
    hidden={visibleTab !== "connections"}
    id="librarr-settings"
    aria-labelledby="settings-librarr-heading"
    tabindex="-1"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(2),
    }}
    class="card scroll-mt-4 bg-surface-50-950/60 p-5 sm:p-6"
    method="POST"
    action="?/configureLibrar"
    {@attach enhance(setPending("librarr", optimisticLibrarr))}
  >
    <ProfileField profileId={data.user?.profile_id} view={activeView} />
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
          ><Library size={19} /></span
        >
        <h2
          id="settings-librarr-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          Librarr
        </h2>
      </div>
      <span
        class={`badge shrink-0 ${librarrConnected ? "preset-tonal-success" : "preset-tonal-surface"}`}
        >{librarrConnected
          ? "Configured"
          : "Not configured"}</span
      >
    </div>
    <p class="mt-1 text-sm leading-6 text-surface-700-300">
      Choose a default format for the waitlist, or search Librarr
      and add a result immediately.
    </p>
    {#if profile.librarr_delivery_last_status === "failed"}
      <p class="mt-3 border-l-2 border-error-500 preset-tonal-error p-3 text-sm leading-6" role="alert">
        Librarr delivery check failed{#if profile.librarr_delivery_last_attempt_at} on <time datetime={profile.librarr_delivery_last_attempt_at}>{profile.librarr_delivery_last_attempt_at}</time> UTC{/if}.
        {profile.librarr_delivery_last_error || "Check your Librarr URL and API key."}
        {#if profile.librarr_delivery_next_retry_at}
          Next automatic retry at <time datetime={profile.librarr_delivery_next_retry_at}>{profile.librarr_delivery_next_retry_at}</time> UTC.
        {/if}
      </p>
    {/if}
    {#if hasUnreadableSecret("librarr_api_key")}
      <p class="mt-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">
        Saved Librarr API key could not be decrypted with the current encryption key. Enter a new API key or disconnect Librarr.
      </p>
    {/if}
    <label
      class="mt-5 block text-sm font-medium text-surface-800-200"
      >Server URL<input
        class="input mt-2"
        name="url"
        type="url"
        value={effectiveLibrarrUrl}
        oninput={(event) => {
          librarrUrlDraft = (event.currentTarget as HTMLInputElement).value;
        }}
        placeholder="http://librarr:5050"
        required
      /></label
    >
    <InlineAlert
      message={librarrHostGuidance.warningMessage}
      tone="warning"
      size="sm"
      class="mt-3 break-words"
    />
    <label
      class="mt-4 block text-sm font-medium text-surface-800-200"
      >API key<span class="sr-only"> for Librarr</span><input
        class="input mt-2"
        name="apiKey"
        type="password"
        bind:value={librarrApiKeyDraft}
        placeholder={librarrConnected
          ? canReuseSavedLibrarrKey
            ? "Leave blank to keep current key"
            : "Enter new API key for updated server URL"
          : "Your Librarr API key"}
      /></label
    ><label
      class="mt-4 block text-sm font-medium text-surface-800-200"
      >Default waitlist format<select
        class="select mt-2"
        name="mediaType"
        ><option
          value="audiobook"
          selected={configuredLibrarrMediaType === "audiobook"}
          >Audiobook</option
        ><option
          value="ebook"
          selected={configuredLibrarrMediaType === "ebook"}
          >Ebook</option
        ></select
      ></label
    >
    <div class="mt-5 grid gap-2 sm:grid-cols-2">
      <button
        class="btn btn-reflow min-h-11 w-full preset-tonal-secondary"
        type="submit"
        formaction="?/testLibrar"
        aria-disabled={isPending("librarr") || isPending("librarr-test")}
        aria-busy={isPending("librarr-test")}
        >{#if isPending("librarr-test")}<RefreshCw
            size={16}
            class="animate-spin"
          />{:else}<Send size={16} />{/if} Test connection</button
      >
      <button
        class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
        type="submit"
        aria-disabled={isPending("librarr") || isPending("librarr-test")}
        aria-busy={isPending("librarr")}
        >{#if isPending("librarr")}<RefreshCw
            size={16}
            class="animate-spin"
          />{:else}<Library size={16} />{/if} Save Librarr connection</button
      >
    </div>
    {#if librarrConnected || hasUnreadableSecret("librarr_api_key")}
      <button
        class="btn btn-reflow mt-2 min-h-10 w-full preset-tonal-surface"
        type="submit"
        formaction="?/disconnectLibrar"
        formnovalidate
        aria-disabled={isPending("librarr") || isPending("librarr-test")}
      >Disconnect Librarr</button>
    {/if}
  </form>
  <section
    hidden={visibleTab !== "connections"}
    id="external-links-settings"
    aria-labelledby="settings-external-links-heading"
    tabindex="-1"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(2),
    }}
    class="card scroll-mt-4 bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
          ><Link2 size={19} aria-hidden="true" /></span
        >
        <h2
          id="settings-external-links-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          External library links
        </h2>
      </div>
      <span
        class={`badge shrink-0 ${savedExternalLinks.length > 0 ? "preset-tonal-success" : "preset-tonal-surface"}`}
      >
        {savedExternalLinks.length > 0
          ? `${savedExternalLinks.length} / ${MAX_EXTERNAL_LINK_TEMPLATES} configured`
          : "Not configured"}
      </span>
    </div>
    <p class="mt-1 text-sm leading-6 text-surface-700-300">
      Add up to {MAX_EXTERNAL_LINK_TEMPLATES} HTTPS catalog or bookstore search
      links to open directly from book cards. Bookward expands placeholders
      locally in your browser and never contacts external sites.
    </p>
    {#if savedExternalLinks.length > 0}
      <ul
        class="mt-5 grid gap-2.5"
        aria-label="Saved external library links"
        data-external-links-list
      >
        {#each savedExternalLinks as link (link.id)}
          <li
            data-external-link-row={link.id}
            class="flex flex-wrap items-center justify-between gap-3 rounded-container bg-surface-500/10 p-3"
          >
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-semibold text-surface-950-50"
                  >{link.label}</span
                >
                <span
                  class={`badge badge-sm ${link.enabled ? "preset-tonal-success" : "preset-tonal-surface"}`}
                >
                  {link.enabled ? "Enabled" : "Disabled"}
                </span>
              </div>
              <p
                class="mt-1 break-all font-mono text-xs text-surface-700-300"
              >
                {link.url_template}
              </p>
            </div>
            <div class="flex shrink-0 flex-wrap items-center gap-1.5">
              <form
                method="POST"
                action="?/configureExternalLinks"
                aria-label={`${link.enabled ? "Disable" : "Enable"} ${link.label}`}
                {@attach enhance(setPending(`external-links-toggle-${link.id}`))}
              >
                <ProfileField
                  profileId={data.user?.profile_id}
                  view={activeView}
                />
                <input type="hidden" name="operation" value="toggle" />
                <input type="hidden" name="id" value={link.id} />
                <input
                  type="hidden"
                  name="enabled"
                  value={link.enabled ? "false" : "true"}
                />
                <button
                  type="submit"
                  data-external-link-toggle={link.id}
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                  aria-pressed={link.enabled}
                  aria-label={`${link.enabled ? "Disable" : "Enable"} ${link.label}`}
                  aria-disabled={isPending(`external-links-toggle-${link.id}`)}
                  aria-busy={isPending(`external-links-toggle-${link.id}`)}
                >
                  {link.enabled ? "Disable" : "Enable"}
                </button>
              </form>
              <form
                method="POST"
                action="?/configureExternalLinks"
                aria-label={`Delete ${link.label}`}
                {@attach enhance(setPending(`external-links-delete-${link.id}`))}
              >
                <ProfileField
                  profileId={data.user?.profile_id}
                  view={activeView}
                />
                <input type="hidden" name="operation" value="delete" />
                <input type="hidden" name="id" value={link.id} />
                <button
                  type="submit"
                  data-external-link-delete={link.id}
                  class="btn btn-icon btn-xs min-h-9 min-w-9 preset-tonal-error"
                  aria-label={`Delete ${link.label}`}
                  title={`Delete ${link.label}`}
                  aria-disabled={isPending(`external-links-delete-${link.id}`)}
                  aria-busy={isPending(`external-links-delete-${link.id}`)}
                >
                  <Trash size={14} aria-hidden="true" />
                </button>
              </form>
            </div>
          </li>
        {/each}
      </ul>
    {/if}
    <div class="mt-5">
      <p class="text-xs font-medium text-surface-700-300">
        Starter templates (pre-fills the form below)
      </p>
      <div class="mt-2 flex flex-wrap gap-2">
        {#each EXTERNAL_LINK_STARTERS as starter (starter.id)}
          <button
            type="button"
            data-external-link-starter={starter.id}
            class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
            onclick={() => applyExternalLinkStarter(starter)}
          >
            <ExternalLink size={13} aria-hidden="true" />
            <span>{starter.label}</span>
          </button>
        {/each}
      </div>
    </div>
    <form
      method="POST"
      action="?/configureExternalLinks"
      aria-label="Add external library link"
      novalidate
      class="mt-5 border-t border-surface-300-700/40 pt-4"
      {@attach enhance(submitAddExternalLink)}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <input type="hidden" name="operation" value="add" />
      <label
        class="block text-sm font-medium text-surface-800-200"
        >Label<input
          class="input mt-2"
          name="label"
          type="text"
          maxlength={MAX_EXTERNAL_LINK_LABEL_LENGTH}
          bind:value={externalLinkLabelDraft}
          oninput={() => {
            externalLinkFormError = "";
          }}
          placeholder="Local Public Library"
          disabled={savedExternalLinks.length >= MAX_EXTERNAL_LINK_TEMPLATES}
        /></label
      >
      <label
        class="mt-4 block text-sm font-medium text-surface-800-200"
        >HTTPS URL template<input
          class="input mt-2 font-mono text-xs"
          name="urlTemplate"
          type="url"
          maxlength={MAX_EXTERNAL_LINK_URL_LENGTH}
          bind:value={externalLinkUrlDraft}
          oninput={() => {
            externalLinkFormError = "";
          }}
          placeholder="https://catalog.example.org/search?q=&#123;query&#125;"
          disabled={savedExternalLinks.length >= MAX_EXTERNAL_LINK_TEMPLATES}
        /></label
      >
      <p class="mt-2 text-xs leading-5 text-surface-700-300">
        Supported placeholders:
        <code class="font-mono">&#123;isbn&#125;</code>,
        <code class="font-mono">&#123;isbn13&#125;</code>,
        <code class="font-mono">&#123;isbn10&#125;</code>,
        <code class="font-mono">&#123;title&#125;</code>,
        <code class="font-mono">&#123;author&#125;</code>,
        <code class="font-mono">&#123;query&#125;</code>.
        ISBN-only links are hidden on books without an ISBN.
      </p>
      <InlineAlert
        message={externalLinkFormError}
        size="sm"
        class="mt-3"
      />
      <button
        type="submit"
        data-external-link-add
        class="btn btn-reflow mt-4 min-h-11 w-full preset-filled-primary-500"
        disabled={savedExternalLinks.length >= MAX_EXTERNAL_LINK_TEMPLATES}
        aria-disabled={isPending("external-links-add") ||
          savedExternalLinks.length >= MAX_EXTERNAL_LINK_TEMPLATES}
        aria-busy={isPending("external-links-add")}
      >
        {#if isPending("external-links-add")}
          <RefreshCw size={16} class="animate-spin" aria-hidden="true" />
        {:else}
          <Link2 size={16} aria-hidden="true" />
        {/if}
        {savedExternalLinks.length >= MAX_EXTERNAL_LINK_TEMPLATES
          ? `Maximum of ${MAX_EXTERNAL_LINK_TEMPLATES} links reached`
          : "Add external link"}
      </button>
    </form>
  </section>
  <section
    hidden={visibleTab !== "recommendations"}
    aria-labelledby="settings-embeddings-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(3),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary"
          ><Settings2 size={19} /></span
        >
        <h2
          id="settings-embeddings-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          How Bookward matches books
        </h2>
      </div>
    </div>
    {#if profile.embedding_last_status === "failed"}
      <div
        class="mb-4 flex flex-col justify-between gap-3 border-l-2 border-error-500 preset-tonal-error p-3 text-sm leading-6 sm:flex-row sm:items-center"
        role="alert"
      >
        <p class="min-w-0 flex-1 break-words">
          {profile.embedding_last_failed_job_kind === "rebuild_embeddings"
            ? "Embedding rebuild failed"
            : "Embedding scoring failed"}{#if profile.embedding_last_attempt_at}{" "}on <time datetime={profile.embedding_last_attempt_at}>{profile.embedding_last_attempt_at}</time> UTC{/if}.
          {profile.embedding_last_error || "Check your embedding provider settings."}
          {#if profile.embedding_next_retry_at}
            Next automatic retry at <time datetime={profile.embedding_next_retry_at}>{profile.embedding_next_retry_at}</time> UTC.
          {/if}
        </p>
        <form
          method="POST"
          action="?/rebuildEmbeddings"
          {@attach enhance(setPending("rebuild-embeddings"))}
          class="shrink-0 self-end sm:self-center"
        >
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <button
            class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
            type="submit"
            aria-disabled={isPending("rebuild-embeddings")}
            aria-busy={isPending("rebuild-embeddings")}
          >
            {#if isPending("rebuild-embeddings")}<RefreshCw
                size={14}
                class="animate-spin"
              />{/if}
            Retry now
          </button>
        </form>
      </div>
    {/if}
    <form
      id="embedding-settings"
      aria-labelledby="settings-embeddings-heading"
      tabindex="-1"
      class="space-y-4"
      method="POST"
      action="?/configureEmbeddings"
      {@attach enhance(setPending("embeddings", optimisticEmbeddings))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <StatusRegion
        message={embeddingModelsStatusMessage}
        immediate={embeddingModelsImmediate}
        contextKey={`embedding-models-${embeddingBackend}`}
        paused={activeView !== "settings"}
      />
      {#if hasUnreadableSecret("embedding_api_key")}
        <p class="border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">
          Saved embedding API key could not be decrypted with the current encryption key. Enter a new API key or clear the saved key.
        </p>
      {/if}
      <label class="block min-w-0 text-sm font-medium text-surface-800-200"
        >Provider<span class="sr-only"> for embeddings</span><select
          class="select mt-2"
          name="backend"
          onchange={handleEmbeddingBackendChange}
          ><option
            value="local"
            selected={embeddingBackend === "local"}
            >Local CPU · zero download</option
          ><option
            value="fastembed"
            selected={embeddingBackend ===
              "fastembed"}>Local BGE · FastEmbed</option
          ><option
            value="ollama"
            selected={embeddingBackend === "ollama"}
            >Ollama / Qwen</option
          ><option
            value="openai-compatible"
            selected={embeddingBackend ===
              "openai-compatible"}>OpenAI-compatible API</option
          ></select
        ></label
      >
      {#if embeddingBackend === "local"}
        <label class="block min-w-0 text-sm font-medium text-surface-800-200"
          >Model<span class="sr-only"> for embeddings</span><input
            class="input mt-2 opacity-80"
            name="model"
            value="hashing-768"
            readonly
            required
          /><span class="mt-1 block text-xs font-normal text-surface-700-300"
            >Fixed 768-dimension local CPU hashing vectorizer · no network or model download required.</span
          ></label
        >
      {:else if embeddingBackend === "fastembed"}
        <label class="block min-w-0 text-sm font-medium text-surface-800-200"
          >Model preset<select
            class="select mt-2"
            value={selectedFastembedPreset}
            onchange={(event) => {
              const chosen = (event.currentTarget as HTMLSelectElement).value;
              if (chosen !== "__custom__") {
                embeddingModelOverride = chosen;
              }
            }}
          >
            {#each FASTEMBED_MODEL_PRESETS as preset (preset.id)}
              <option value={preset.id}>{preset.name}</option>
            {/each}
            <option value="__custom__">Custom FastEmbed model…</option>
          </select></label
        >
        <label class="block min-w-0 text-sm font-medium text-surface-800-200"
          >Model<span class="sr-only"> for embeddings</span><input
            class="input mt-2"
            name="model"
            value={embeddingModel}
            oninput={(event) =>
              (embeddingModelOverride = (
                event.currentTarget as HTMLInputElement
              ).value)}
            placeholder="BAAI/bge-small-en-v1.5"
            required
          /></label
        >
      {:else}
        <label class="block min-w-0 text-sm font-medium text-surface-800-200"
          >Endpoint<span class="sr-only"> for embeddings</span><input
            class="input mt-2"
            name="url"
            type="url"
            value={embeddingUrl}
            oninput={(event) =>
              (embeddingUrlOverride = (
                event.currentTarget as HTMLInputElement
              ).value)}
            placeholder={embeddingBackend === "ollama"
              ? "http://ollama:11434"
              : "http://vllm:8000/v1"}
          /></label
        >
        <InlineAlert
          message={embeddingHostGuidance.warningMessage}
          tone="warning"
          size="sm"
          class="break-words"
        />
        <div class="min-w-0 space-y-3 p-3 rounded-container bg-surface-500/10">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-xs font-semibold text-surface-700-300"
              >{embeddingBackend === "ollama"
                ? "Installed Ollama models"
                : "Endpoint model discovery"}</span
            >
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
              onclick={() => void loadEmbeddingModels()}
              aria-disabled={embeddingModelsLoading}
              aria-busy={embeddingModelsLoading}
            >
              {#if embeddingModelsLoading}<RefreshCw
                  size={14}
                  class="animate-spin"
                />{:else}<Search size={14} />{/if}
              {embeddingDiscoveredModels.length
                ? "Refresh models"
                : embeddingBackend === "ollama"
                  ? "Load installed models"
                  : "Discover models"}
            </button>
          </div>
          <InlineAlert message={embeddingModelsError} size="sm" class="break-words" />
          {#if embeddingDiscoveredModels.length > 0}
            <div class="grid min-w-0 gap-3 sm:grid-cols-2">
              {#if embeddingDiscoveredModels.length > 5}
                <label class="block min-w-0 text-xs font-medium text-surface-700-300"
                  >Filter discovered models<input
                    class="input mt-1"
                    type="search"
                    bind:value={embeddingModelSearch}
                    oninput={() => {
                      embeddingModelsImmediate = false;
                    }}
                    placeholder="Search model name…"
                  /></label
                >
              {/if}
              <label class={`block min-w-0 text-xs font-medium text-surface-700-300 ${embeddingDiscoveredModels.length <= 5 ? "sm:col-span-2" : ""}`}
                >Available models<select
                  class="select mt-1"
                  value={embeddingModel}
                  onchange={(event) => {
                    embeddingModelOverride = (
                      event.currentTarget as HTMLSelectElement
                    ).value;
                  }}
                >
                  <option value="">Choose discovered model…</option>
                  {#each filteredEmbeddingModels as model (model.id)}
                    <option value={model.id}
                      >{model.name === model.id
                        ? model.id
                        : `${model.name} (${model.id})`}</option
                    >
                  {/each}
                </select></label
              >
            </div>
          {/if}
        </div>
        <label class="block min-w-0 text-sm font-medium text-surface-800-200"
          >Model<span class="sr-only"> for embeddings</span><input
            class="input mt-2"
            name="model"
            value={embeddingModel}
            oninput={(event) =>
              (embeddingModelOverride = (
                event.currentTarget as HTMLInputElement
              ).value)}
            placeholder={embeddingBackend === "ollama"
              ? "qwen3-embedding:0.6b"
              : "text-embedding-3-small"}
            required
          /></label
        >
        <label class="block min-w-0 text-sm font-medium text-surface-800-200"
          >API key<span class="sr-only"> for embeddings</span><input
            class="input mt-2"
            name="apiKey"
            type="password"
            bind:value={embeddingApiKeyDraft}
            placeholder={profile.embedding_api_key_set && !embeddingClearApiKey
              ? canReuseSavedEmbeddingKey
                ? "Already configured · leave blank to keep"
                : "Enter new API key for updated endpoint"
              : "Leave blank when server requires no key"}
          /></label
        >
      {/if}
      {#if profile.embedding_api_key_set || hasUnreadableSecret("embedding_api_key")}
        <label
          class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"
          ><input
            class="checkbox size-6 shrink-0"
            type="checkbox"
            name="clearApiKey"
            bind:checked={embeddingClearApiKey}
          />
          Clear saved embedding API key</label
        >
      {/if}
      <div class="grid gap-2 sm:grid-cols-2">
        <button
          class="btn btn-reflow min-h-11 w-full preset-tonal-secondary"
          type="submit"
          formaction="?/testEmbeddings"
          aria-disabled={isPending("embeddings") || isPending("embeddings-test")}
          aria-busy={isPending("embeddings-test")}
          >{#if isPending("embeddings-test")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<Send size={16} />{/if} Test connection</button
        >
        <button
          class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
          type="submit"
          aria-disabled={isPending("embeddings") || isPending("embeddings-test")}
          aria-busy={isPending("embeddings")}
          >{#if isPending("embeddings")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<Check size={16} />{/if} Save provider</button
        >
      </div>
    </form>
    <div
      in:fly={{ y: 8, duration: motionDuration(220) }}
      class="mt-6 flex flex-col gap-3 preset-tonal-warning p-4 rounded-container"
      role="note"
    >
      <div class="flex w-full items-start gap-3">
        <TriangleAlert
          size={22}
          class="mt-0.5 shrink-0 text-warning-700-300"
        />
        <div class="min-w-0 flex-1">
          <p id="settings-rebuild-embeddings-heading" class="text-base font-semibold text-surface-950-50">
            Changing providers usually requires a full rebuild
          </p>
          <p class="mt-1 text-sm leading-6 text-surface-800-200">
            Embeddings are not compatible between models. Rebuild
            the entire database after changing providers or models
            before scoring new books.
          </p>
        </div>
      </div>
      <form
        method="POST"
        action="?/rebuildEmbeddings"
        aria-labelledby="settings-rebuild-embeddings-heading"
        {@attach enhance(setPending("rebuild-embeddings"))}
        class="w-full"
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <button
          class="btn btn-reflow min-h-11 w-full preset-filled-warning-500"
          type="submit"
          aria-disabled={isPending("rebuild-embeddings")}
          aria-busy={isPending("rebuild-embeddings")}
          >{#if isPending("rebuild-embeddings")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<RefreshCw size={16} />{/if} Rebuild embeddings</button
        >
      </form>
    </div>
  </section>
  <section
    hidden={visibleTab !== "recommendations"}
    aria-labelledby="settings-google-books-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(4),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
          ><BookOpen size={19} /></span
        >
        <h2
          id="settings-google-books-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          Google Books API
        </h2>
      </div>
      <span
        class={`badge shrink-0 ${googleBooksKeySource === "none" ? "preset-tonal-surface" : "preset-tonal-success"}`}
        >{googleBooksKeySource === "profile"
          ? "Own key"
          : googleBooksKeySource === "install"
            ? "Install key"
            : "Optional"}</span
      >
    </div>
    <p class="text-sm leading-6 text-surface-700-300">
      A free key is optional. It adds Google Books descriptions, covers, dates and page counts to what Open Library and Apple Books provide.
      <a
        class="inline-flex min-h-6 items-center gap-1 font-medium text-primary-700-300 underline underline-offset-2"
        href="https://developers.google.com/books/docs/v1/using"
        target="_blank"
        rel="noopener noreferrer"
        >How to create a key <ExternalLink size={13} /></a
      >
    </p>
    <p class="mt-2 text-sm leading-6 text-surface-700-300">
      {googleBooksKeySource === "profile"
        ? "This profile is using its own key."
        : googleBooksKeySource === "install"
          ? "This profile is using the install-wide key. Save a key here to use your own instead."
          : "This profile has no key, so Google Books is not used."}
    </p>
    {#if hasUnreadableSecret("association_google_books_api_key")}
      <p class="mt-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">
        Saved Google Books API key could not be decrypted with the current encryption key. Enter a new API key or clear the saved key.
      </p>
    {/if}
    <form
      class="mt-4 space-y-4"
      method="POST"
      action="?/configureGoogleBooks"
      aria-labelledby="settings-google-books-heading"
      {@attach enhance(setPending("google-books"))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <label class="block text-sm font-medium text-surface-800-200"
        >API key<span class="sr-only"> for Google Books</span><input
          class="input mt-2"
          name="apiKey"
          type="password"
          placeholder={profile.google_books_api_key_set
            ? "Already configured · leave blank to keep"
            : "AIza…"}
        /></label
      >
      {#if profile.google_books_api_key_set || hasUnreadableSecret("association_google_books_api_key")}
        <label
          class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"
          ><input class="checkbox size-6 shrink-0" type="checkbox" name="clear" />
          Clear saved API key</label
        >
      {/if}
      <button
        class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
        type="submit"
        aria-disabled={isPending("google-books")}
        aria-busy={isPending("google-books")}
        >{#if isPending("google-books")}<RefreshCw
            size={16}
            class="animate-spin"
          />{:else}<Check size={16} />{/if} Save Google Books key</button
      >
    </form>
    {#if data.user?.role === "admin"}
      <form
        class="mt-6 space-y-4 border-t border-surface-300-700/50 pt-5"
        method="POST"
        action="?/configureInstallGoogleBooks"
        aria-labelledby="settings-google-books-install-heading"
        {@attach enhance(setPending("install-google-books"))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <h3 id="settings-google-books-install-heading" class="font-semibold text-surface-950-50">
          Install-wide key
        </h3>
        <p class="text-sm leading-6 text-surface-700-300">
          Used by every profile without its own key. {profile.google_books_install_key_set
            ? "A key is saved."
            : "No key is saved."}
        </p>
        {#if profile.google_books_install_key_unreadable}
          <p class="border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">
            The saved install-wide key could not be decrypted. Enter it again or clear it.
          </p>
        {/if}
        <label class="block text-sm font-medium text-surface-800-200"
          >Install-wide API key<input
            class="input mt-2"
            name="apiKey"
            type="password"
            autocomplete="off"
            placeholder={profile.google_books_install_key_set
              ? "Already configured"
              : "AIza…"}
          /></label
        >
        {#if profile.google_books_install_key_set || profile.google_books_install_key_unreadable}
          <label
            class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"
            ><input class="checkbox size-6 shrink-0" type="checkbox" name="clear" />
            Clear install-wide key</label
          >
        {/if}
        <button
          class="btn btn-reflow min-h-11 w-full preset-tonal-primary"
          type="submit"
          aria-disabled={isPending("install-google-books")}
          aria-busy={isPending("install-google-books")}
          >{#if isPending("install-google-books")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<Check size={16} />{/if} Save install-wide key</button
        >
      </form>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "recommendations"}
    id="catalog-audit-settings"
    aria-labelledby="settings-catalog-audit-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(4),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
          ><Database size={19} /></span
        >
        <h2
          id="settings-catalog-audit-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          Catalog audit
        </h2>
      </div>
      <span
        class={`badge shrink-0 ${
          catalogAudit.status === "failed"
            ? "preset-tonal-error"
            : catalogAudit.active
              ? "preset-tonal-secondary"
              : catalogAudit.status === "paused" ||
                  catalogAudit.remaining > 0 ||
                  catalogOutageQuarantineCount > 0
                ? "preset-tonal-warning"
                : "preset-tonal-success"
        }`}
      >
        {#if catalogAudit.status === "failed"}
          Needs retry
        {:else if catalogAudit.active}
          {catalogAudit.mode === "full" ? "Full sweep" : "Incremental"} · {catalogAudit.status === "queued" ? "Queued" : "Running"}
        {:else if catalogAudit.status === "paused"}
          Paused · {catalogAudit.remaining} left
        {:else if catalogAudit.remaining > 0}
          {catalogAudit.remaining} due
        {:else if catalogOutageQuarantineCount > 0}
          {catalogOutageQuarantineCount} deferred
        {:else}
          Up to date
        {/if}
      </span>
    </div>
    <p class="text-sm leading-6 text-surface-700-300">
      Check pending or retry-eligible quarantined books in bounded {catalogAudit.batch_size}-book batches, or run an explicit full sweep to re-verify accepted books without blocking other profiles.
    </p>

    <div class="mt-4 space-y-2 p-3 text-sm rounded-container bg-surface-500/10">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="text-xs font-semibold text-surface-700-300">
          {catalogAudit.active || catalogAudit.status === "failed" || catalogAudit.status === "paused"
            ? "Active sweep mode"
            : "Default mode"}
        </span>
        <span class="font-medium text-surface-950-50">
          {catalogAudit.mode === "full"
            ? "Full catalog sweep"
            : "Incremental"}
        </span>
      </div>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="text-surface-700-300">Remaining to check</span>
        <strong class="text-surface-950-50">
          {catalogAudit.remaining} {catalogAudit.remaining === 1 ? "book" : "books"}
        </strong>
      </div>
      <p class="text-xs text-surface-700-300">
        {catalogStatusCounts.accepted} accepted · {catalogStatusCounts.quarantine} quarantined{#if catalogOutageQuarantineCount > 0}{" "}({catalogOutageQuarantineCount} provider outage){/if}{#if catalogStatusCounts.pending > 0}{" "}· {catalogStatusCounts.pending} pending{/if}
      </p>
      {#if catalogAudit.active}
        <div class="pt-1">
          <div class="mb-1 flex items-center justify-between text-xs text-surface-700-300">
            <span>Current {catalogAudit.batch_size}-book batch</span>
            <span>{catalogAuditPercent}%</span>
          </div>
          <div
            class="h-2 w-full overflow-hidden rounded-full bg-surface-300-700/50"
            role="progressbar"
            aria-label="Current catalog audit batch progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={catalogAuditPercent}
          >
            <div
              class="h-full rounded-full preset-filled-secondary-500 transition-all"
              style={`width: ${catalogAuditPercent}%`}
            ></div>
          </div>
        </div>
      {/if}
    </div>
    <StatusRegion
      message={catalogAuditStatusMessage}
      paused={activeView !== "settings"}
    />

    {#if catalogAudit.status === "failed" || catalogAudit.can_retry}
      <div
        class="mt-4 flex flex-wrap items-center gap-3 border-l-2 border-error-500 preset-tonal-error p-3 text-sm"
        role="alert"
      >
        <TriangleAlert size={16} class="shrink-0" />
        <span class="min-w-0 flex-1">
          <strong id="settings-catalog-audit-retry-heading">
            {catalogAudit.mode === "full" ? "Full" : "Incremental"} audit {catalogAudit.status === "paused" ? "paused" : "failed"}
          </strong>
          {#if catalogAudit.remaining > 0}
            · {catalogAudit.remaining} {catalogAudit.remaining === 1 ? "book" : "books"} remaining
          {/if}
          {#if catalogAudit.last_error}
            <span class="mt-1 block text-xs">{catalogAudit.last_error}</span>
          {/if}
        </span>
        <form
          method="POST"
          action="?/retryCatalogAudit"
          aria-labelledby="settings-catalog-audit-retry-heading"
          {@attach enhance(setPending("catalog-audit-retry"))}
        >
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <button
            class="btn btn-sm min-h-9 preset-tonal-secondary"
            type="submit"
            disabled={isCatalogAuditActive}
            aria-disabled={isPending("catalog-audit-retry") || isPending("catalog-audit-incremental") || isPending("catalog-audit-full") || isCatalogAuditActive}
            aria-busy={isPending("catalog-audit-retry")}
          >
            {#if isPending("catalog-audit-retry")}<RefreshCw
                size={14}
                class="animate-spin"
              />{:else}<RefreshCw size={14} />{/if} Retry
          </button>
        </form>
      </div>
    {/if}

    {#if catalogStatusCounts.quarantine > 0}
      <div
        class="mt-4 flex flex-wrap items-center justify-between gap-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm"
      >
        <div class="flex min-w-0 flex-1 basis-[12rem] items-start gap-2.5">
          <TriangleAlert size={16} class="mt-0.5 shrink-0" />
          <span class="min-w-0 flex-1 text-xs leading-5">
            {#if catalogOutageQuarantineCount > 0}
              Catalog provider outage deferred {catalogOutageQuarantineCount} {catalogOutageQuarantineCount === 1 ? "book" : "books"}. Retry now.
            {:else}
              {catalogStatusCounts.quarantine} quarantined {catalogStatusCounts.quarantine === 1 ? "book" : "books"} waiting on the scheduled retry window.
            {/if}
          </span>
        </div>
        <form
          method="POST"
          action="?/retryCatalogAudit"
          aria-label="Retry quarantined catalog books"
          {@attach enhance(setPending("catalog-audit-quarantine"))}
        >
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <input type="hidden" name="retryQuarantined" value="true" />
          <button
            class="btn btn-sm btn-reflow min-h-9 preset-filled-warning-500"
            type="submit"
            disabled={catalogAudit.active}
            aria-disabled={isPending("catalog-audit-quarantine") || isCatalogAuditActive}
            aria-busy={isPending("catalog-audit-quarantine")}
          >
            {#if isPending("catalog-audit-quarantine")}<RefreshCw
                size={14}
                class="animate-spin"
              />{:else}<RefreshCw size={14} />{/if} Retry quarantined books
          </button>
        </form>
      </div>
    {/if}

    <div class="mt-4 grid gap-2 sm:grid-cols-2">
      <form
        method="POST"
        action="?/auditCatalog"
        aria-labelledby="settings-audit-due-button"
        {@attach enhance(setPending("catalog-audit-incremental"))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <input type="hidden" name="mode" value="incremental" />
        <button
          id="settings-audit-due-button"
          class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
          type="submit"
          disabled={catalogAudit.active}
          aria-disabled={isPending("catalog-audit-incremental") || isPending("catalog-audit-full") || isPending("catalog-audit-retry") || isCatalogAuditActive}
          aria-busy={isPending("catalog-audit-incremental")}
        >
          {#if isPending("catalog-audit-incremental") || (isCatalogAuditActive && catalogAudit.mode === "incremental")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<Search size={16} />{/if} Audit due books
        </button>
      </form>
      <form
        method="POST"
        action="?/auditCatalog"
        aria-labelledby="settings-audit-full-button"
        {@attach enhance(setPending("catalog-audit-full"))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <input type="hidden" name="mode" value="full" />
        <button
          id="settings-audit-full-button"
          class="btn btn-reflow min-h-11 w-full preset-tonal-secondary"
          type="submit"
          disabled={catalogAudit.active && catalogAudit.mode === "full"}
          aria-disabled={isPending("catalog-audit-full") || isPending("catalog-audit-incremental") || isPending("catalog-audit-retry") || (isCatalogAuditActive && catalogAudit.mode === "full")}
          aria-busy={isPending("catalog-audit-full")}
        >
          {#if isPending("catalog-audit-full") || (isCatalogAuditActive && catalogAudit.mode === "full")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<RefreshCw size={16} />{/if} Re-check full catalog
        </button>
      </form>
    </div>
    <form
      class="mt-2"
      method="POST"
      action="?/retryCatalogAudit"
      aria-label="Retry catalog audit"
      {@attach enhance(setPending("catalog-audit-retry"))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <button
        class="btn btn-reflow min-h-11 w-full preset-tonal-secondary"
        type="submit"
        disabled={isCatalogAuditActive || !canRetryCatalogChecks}
        aria-disabled={isPending("catalog-audit-retry") || isPending("catalog-audit-incremental") || isPending("catalog-audit-full") || isCatalogAuditActive || !canRetryCatalogChecks}
        aria-busy={isPending("catalog-audit-retry")}
      >
        {#if isPending("catalog-audit-retry")}<RefreshCw
            size={16}
            class="animate-spin"
          />{:else}<RefreshCw size={16} />{/if} Retry failed checks
      </button>
    </form>
  </section>
  <section
    hidden={visibleTab !== "recommendations"}
    aria-labelledby="settings-llm-reranker-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(4),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
          ><Sparkles size={19} /></span
        >
        <h2
          id="settings-llm-reranker-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          LLM reranker
        </h2>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <span class="badge shrink-0 preset-tonal-surface">{llmModeLabel}</span>
        <span
          class={`badge shrink-0 ${llmStatus.badgeClass}`}
          >{#if llmStatus.degraded}<TriangleAlert
              size={13}
            /> {/if}{llmStatus.label}</span
        >
      </div>
    </div>
    <StatusRegion
      message={pairwiseIssue}
      paused={activeView !== "settings" || visibleTab !== "recommendations"}
    />
    {#if llmRerank.pairwise_enabled}
      <p class="text-sm leading-6 text-surface-700-300">
        Pairwise reranking makes short comparisons between close recommendations.
        It requires Ollama mode, a local model, no API key, and a local endpoint allowed by the server.
      </p>
      {#if pairwiseIssue}
        <p class="mt-3 break-words border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6">
          These settings are incompatible with pairwise reranking. {pairwiseIssue}
          Until then, Bookward keeps the original order.
        </p>
      {/if}
    {:else}
      <p class="text-sm leading-6 text-surface-700-300">
        Optionally rerank top recommendations locally with native Ollama or an OpenAI-compatible server (no API key needed), or connect a cloud provider via
        <a
          class="inline-flex min-h-6 items-center font-medium text-primary-700-300 underline underline-offset-2"
          href="https://models.dev"
          target="_blank"
          rel="noopener noreferrer"
          >models.dev</a
        >.
      </p>
    {/if}
    {#if llmRerank.last_success_at && !llmStatus.degraded}
      <p class="mt-2 break-words text-xs text-surface-700-300">
        Last verified (UTC): {llmRerank.last_success_at}
      </p>
    {/if}
    {#if llmRerank.last_status === "failed" || llmRerank.last_error}
      <p
        class="mt-3 break-words border-l-2 border-error-500 preset-tonal-error p-3 text-sm leading-6"
        role="alert"
      >
        LLM reranking failed{#if llmRerank.last_attempt_at} on <time datetime={llmRerank.last_attempt_at}>{llmRerank.last_attempt_at}</time> UTC{/if}: {llmRerank.last_error || "Check the endpoint URL, model, and API key."}{#if llmRerank.cooldown_until} Serving base rankings until <time datetime={llmRerank.cooldown_until}>{llmRerank.cooldown_until}</time> UTC.{/if}
      </p>
    {/if}
    {#if hasUnreadableSecret("llm_rerank_api_key")}
      <p
        class="mt-3 break-words border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6"
        role="alert"
      >
        Saved LLM API key could not be decrypted with the current encryption key. Enter a new API key or clear the saved key.
      </p>
    {/if}
    <form
      class="mt-4 min-w-0 space-y-4"
      method="POST"
      action="?/configureLlmRerank"
      aria-labelledby="settings-llm-reranker-heading"
      {@attach enhance(setPending("llm-rerank", optimisticLlmRerank))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <input type="hidden" name="provider" value={llmProvider} />
      <StatusRegion
        message={llmMode === "cloud" ? llmCatalogStatusMessage : llmLocalModelsStatusMessage}
        immediate={llmMode === "cloud" ? llmCatalogImmediate : llmLocalModelsImmediate}
        contextKey={`llm-models-${llmMode}`}
        paused={activeView !== "settings"}
      />
      <label class="block min-w-0 text-sm font-medium text-surface-800-200"
        >Provider mode<select
          class="select mt-2"
          name="mode"
          value={llmMode}
          onchange={(event) =>
            handleLlmModeChange(
              (event.currentTarget as HTMLSelectElement)
                .value as LlmRerankMode,
            )}
        >
          <option value="ollama" selected={llmMode === "ollama"}
            >Ollama · local native</option
          >
          <option
            value="openai-compatible"
            selected={llmMode === "openai-compatible"}
            >OpenAI-compatible · local or custom</option
          >
          <option value="cloud" selected={llmMode === "cloud"}
            >Cloud catalog · models.dev</option
          >
        </select></label
      >
      <label
        class="flex min-h-11 cursor-pointer items-center gap-3 text-sm font-medium text-surface-800-200"
        ><input
          class="checkbox size-6 shrink-0"
          type="checkbox"
          name="enabled"
          checked={llmEnabled}
          onchange={(event) =>
            (llmEnabledOverride = (
              event.currentTarget as HTMLInputElement
            ).checked)}
        />
        Enable LLM reranking</label
      >
      <label class="block min-w-0 text-sm font-medium text-surface-800-200"
        >{llmMode === "ollama"
          ? "Ollama server URL"
          : llmMode === "openai-compatible"
            ? "Server endpoint URL"
            : "API URL"}<input
          class="input mt-2"
          name="apiUrl"
          type="url"
          value={llmApiUrl}
          oninput={(event) =>
            (llmApiUrlOverride = (
              event.currentTarget as HTMLInputElement
            ).value)}
          placeholder={llmMode === "ollama"
            ? "http://ollama:11434"
            : llmMode === "openai-compatible"
              ? "http://vllm:8000/v1"
              : "https://api.openai.com/v1/chat/completions"}
        /></label
      >
      <InlineAlert
        message={llmOfflineCompatibility.warningMessage}
        tone="warning"
        size="sm"
      />
      {#if llmMode === "ollama" || llmMode === "openai-compatible"}
        <div
          role="group"
          aria-labelledby="llm-local-models-group-heading"
          class="min-w-0 space-y-3 p-3 rounded-container bg-surface-500/10"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span
              id="llm-local-models-group-heading"
              class="text-xs font-semibold text-surface-700-300"
              >{llmMode === "ollama"
                ? "Installed Ollama models"
                : "Endpoint model discovery"}</span
            >
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
              onclick={() => void loadLocalLlmModels()}
              aria-disabled={llmLocalModelsLoading}
              aria-busy={llmLocalModelsLoading}
            >
              {#if llmLocalModelsLoading}<RefreshCw
                  size={14}
                  class="animate-spin"
                />{:else}<Search size={14} />{/if}
              {llmLocalModels.length
                ? "Refresh models"
                : llmMode === "ollama"
                  ? "Load installed models"
                  : "Discover models"}
            </button>
          </div>
          <InlineAlert message={llmLocalModelsError} size="sm" />
          {#if llmLocalModels.length > 0}
            <div class="grid min-w-0 gap-3 sm:grid-cols-2">
              {#if llmLocalModels.length > 5}
                <label class="block min-w-0 text-xs font-medium text-surface-700-300"
                  >Filter discovered models<input
                    class="input mt-1"
                    type="search"
                    bind:value={llmLocalModelSearch}
                    oninput={() => {
                      llmLocalModelsImmediate = false;
                    }}
                    placeholder="Search model name…"
                  /></label
                >
              {/if}
              <label class={`block min-w-0 text-xs font-medium text-surface-700-300 ${llmLocalModels.length <= 5 ? "sm:col-span-2" : ""}`}
                >Available models<select
                  class="select mt-1"
                  value={llmModel}
                  onchange={(event) => {
                    llmModelOverride = (
                      event.currentTarget as HTMLSelectElement
                    ).value;
                  }}
                >
                  <option value="">Choose discovered model…</option>
                  {#each filteredLocalLlmModels as model (model.id)}
                    <option value={model.id}
                      >{model.name === model.id
                        ? model.id
                        : `${model.name} (${model.id})`}</option
                    >
                  {/each}
                </select></label
              >
            </div>
          {/if}
        </div>
      {:else}
        <div
          role="group"
          aria-labelledby="llm-catalog-group-heading"
          class="min-w-0 space-y-3 p-3 rounded-container bg-surface-500/10"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span
              id="llm-catalog-group-heading"
              class="text-xs font-semibold text-surface-700-300"
              >models.dev selector</span
            >
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
              onclick={() => void loadLlmCatalog()}
              aria-disabled={llmCatalogLoading}
              aria-busy={llmCatalogLoading}
            >
              {#if llmCatalogLoading}<RefreshCw
                  size={14}
                  class="animate-spin"
                />{:else}<Search size={14} />{/if}
              {llmCatalogProviders.length ? "Refresh catalog" : "Load models.dev catalog"}
            </button>
          </div>
          <InlineAlert message={llmCatalogError} size="sm" />
          {#if llmCatalogProviders.length > 0}
            <div class="grid min-w-0 gap-3 sm:grid-cols-2">
              <div class="min-w-0">
                <label class="block min-w-0 text-xs font-medium text-surface-700-300"
                  >Filter provider<input
                    class="input mt-1"
                    type="search"
                    bind:value={llmProviderSearch}
                    oninput={() => {
                      llmActiveFilter = "provider";
                      llmCatalogImmediate = false;
                    }}
                    placeholder="Search OpenAI, Google, Groq…"
                  /></label
                >
                <label class="mt-2 block min-w-0 text-xs font-medium text-surface-700-300"
                  >Provider<span class="sr-only"> for LLM reranker</span><select
                    class="select mt-1"
                    value={llmProvider}
                    onchange={(event) =>
                      handleLlmProviderChange(
                        (event.currentTarget as HTMLSelectElement).value,
                      )}
                  >
                    <option value="">Choose provider…</option>
                    {#each filteredLlmProviders as provider (provider.id)}
                      <option value={provider.id}
                        >{provider.name} ({provider.models.length})</option
                      >
                    {/each}
                  </select></label
                >
              </div>
              <div class="min-w-0">
                <label class="block min-w-0 text-xs font-medium text-surface-700-300"
                  >Filter model<input
                    class="input mt-1"
                    type="search"
                    bind:value={llmModelSearch}
                    oninput={() => {
                      llmActiveFilter = "model";
                      llmCatalogImmediate = false;
                    }}
                    placeholder="Search model ID or name…"
                    disabled={!selectedCatalogProvider}
                  /></label
                >
                <label class="mt-2 block min-w-0 text-xs font-medium text-surface-700-300"
                  >Catalog model<select
                    class="select mt-1"
                    value={llmModel}
                    disabled={!selectedCatalogProvider}
                    onchange={(event) => {
                      llmModelOverride = (
                        event.currentTarget as HTMLSelectElement
                      ).value;
                    }}
                  >
                    <option value="">Choose model…</option>
                    {#each filteredLlmModels as model (model.id)}
                      <option value={model.id}
                        >{model.name} ({model.id})</option
                      >
                    {/each}
                  </select></label
                >
              </div>
            </div>
          {/if}
        </div>
      {/if}
      <label class="block min-w-0 text-sm font-medium text-surface-800-200"
        >Model ID<input
          class="input mt-2"
          name="model"
          value={llmModel}
          oninput={(event) =>
            (llmModelOverride = (
              event.currentTarget as HTMLInputElement
            ).value)}
          placeholder={llmMode === "ollama"
            ? "qwen2.5:7b"
            : llmMode === "openai-compatible"
              ? "Qwen/Qwen2.5-7B-Instruct"
              : "gpt-4o-mini"}
        /></label
      >
      <label class="block min-w-0 text-sm font-medium text-surface-800-200"
        >{llmMode === "cloud" ? "API key" : "API key (optional)"}<span class="sr-only"> for LLM reranker</span><input
          class="input mt-2"
          name="apiKey"
          type="password"
          bind:value={llmApiKeyDraft}
          placeholder={llmRerank.api_key_set && !llmClearApiKey
            ? canReuseSavedLlmKey
              ? "Already configured · leave blank to keep"
              : "Enter new API key for updated endpoint"
            : llmMode === "cloud"
              ? "sk-…"
              : "Leave blank when local server requires no key"}
        /></label
      >
      {#if llmRerank.api_key_set || hasUnreadableSecret("llm_rerank_api_key")}
        <label
          class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"
          ><input
            class="checkbox size-6 shrink-0"
            type="checkbox"
            name="clearApiKey"
            bind:checked={llmClearApiKey}
          />
          Clear saved LLM API key</label
        >
      {/if}
      <div class="grid gap-2 sm:grid-cols-2">
        <button
          class="btn btn-reflow min-h-11 w-full preset-tonal-secondary"
          type="submit"
          formaction="?/testLlmRerank"
          aria-disabled={isPending("llm-rerank") || isPending("llm-rerank-test")}
          aria-busy={isPending("llm-rerank-test")}
          >{#if isPending("llm-rerank-test")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<Send size={16} />{/if} Test connection</button
        >
        <button
          class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
          type="submit"
          aria-disabled={isPending("llm-rerank") || isPending("llm-rerank-test")}
          aria-busy={isPending("llm-rerank")}
          >{#if isPending("llm-rerank")}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<Check size={16} />{/if} Save LLM reranker</button
        >
      </div>
    </form>
  </section>
  <section
    hidden={visibleTab !== "recommendations"}
    aria-labelledby="settings-claude-scoring-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(5),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-4 flex flex-wrap items-center justify-between gap-3">
      <div class="flex min-w-0 flex-wrap items-center gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
          ><Sparkles size={19} /></span
        >
        <h2
          id="settings-claude-scoring-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          Claude LLM scoring
        </h2>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        {#if llmScoring.model}
          <span class="badge shrink-0 preset-tonal-surface">{llmScoring.model}</span>
        {/if}
        <span class={`badge shrink-0 ${llmScoringStatus.badgeClass}`}
          >{#if llmScoringStatus.alert}<TriangleAlert
              size={13}
            /> {/if}{llmScoringStatus.label}</span
        >
      </div>
    </div>
    <p class="text-sm leading-6 text-surface-700-300">
      Background Claude scoring predicts ratings and save likelihood for new recommendations using your server environment configuration.
    </p>
    <div
      class="mt-4 grid grid-cols-1 gap-4 rounded-container border border-surface-500/20 bg-surface-500/10 p-4 sm:grid-cols-3"
    >
      <div class="flex min-w-0 flex-col gap-0.5">
        <span class="text-xs font-medium text-surface-700-300">API key</span>
        <span class="text-sm font-medium text-surface-950-50">
          {llmScoring.api_key_set ? "Configured on server" : "Not configured"}
        </span>
      </div>
      <div class="flex min-w-0 flex-col gap-0.5 sm:border-l sm:border-surface-500/20 sm:pl-4">
        <span class="text-xs font-medium text-surface-700-300">Monthly spend</span>
        <span class="text-sm font-medium tabular-nums text-surface-950-50">
          {llmScoringSpendSummary}
        </span>
      </div>
      <div class="flex min-w-0 flex-col gap-0.5 sm:border-l sm:border-surface-500/20 sm:pl-4">
        <span class="text-xs font-medium text-surface-700-300">Last succeeded (UTC)</span>
        <span class="text-sm font-medium tabular-nums text-surface-950-50">
          {#if llmScoring.last_success_at}
            <time datetime={llmScoring.last_success_at}>{llmScoring.last_success_at}</time>
          {:else}
            Never
          {/if}
        </span>
      </div>
    </div>
    {#if llmScoring.last_status === "monthly_budget_reached"}
      <p
        class="mt-4 break-words border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6"
        role="alert"
      >
        Monthly Claude scoring budget reached ({llmScoringSpendSummary}). Automatic scoring is paused until next month or until <code class="code-reflow">LLM_SCORING_MONTHLY_BUDGET_USD</code> is raised.
      </p>
    {:else if llmScoring.last_status === "retry_scheduled"}
      <p
        class="mt-4 break-words border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6"
        role="alert"
      >
        Claude scoring hit a transient error{#if llmScoring.last_attempt_at}{" "}on <time datetime={llmScoring.last_attempt_at}>{llmScoring.last_attempt_at}</time> UTC{/if}: {llmScoring.last_error || "Temporary provider failure."} Retry {llmScoring.retry_count} of {llmScoring.max_retries}{#if llmScoring.next_retry_at}{" "}scheduled for <time datetime={llmScoring.next_retry_at}>{llmScoring.next_retry_at}</time> UTC{/if}.
      </p>
    {:else if llmScoring.last_status === "failed" || llmScoring.last_error}
      <p
        class="mt-4 break-words border-l-2 border-error-500 preset-tonal-error p-3 text-sm leading-6"
        role="alert"
      >
        Claude scoring failed{#if llmScoring.last_attempt_at}{" "}on <time datetime={llmScoring.last_attempt_at}>{llmScoring.last_attempt_at}</time> UTC{/if}: {llmScoring.last_error || "Check the server Anthropic API key and model configuration."}{#if llmScoring.hold_until}{llmScoring.last_error && !llmScoring.last_error.trim().endsWith(".") ? "." : ""}{" "}Automatic runs are paused until <time datetime={llmScoring.hold_until}>{llmScoring.hold_until}</time> UTC.{/if}
      </p>
    {/if}
    <form
      class="mt-4 flex flex-wrap items-center gap-3"
      method="POST"
      action="?/retryLlmScoring"
      aria-labelledby="settings-claude-scoring-heading"
      {@attach enhance(setPending("llm-scoring-retry"))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <button
        class="btn btn-reflow min-h-11 preset-tonal-surface border border-surface-500/30"
        type="submit"
        disabled={!llmScoring.enabled}
        aria-disabled={!llmScoring.enabled || isPending("llm-scoring-retry")}
        aria-busy={isPending("llm-scoring-retry")}
      >
        {#if isPending("llm-scoring-retry")}<RefreshCw
            size={16}
            class="animate-spin"
          />{:else}<RefreshCw size={16} />{/if}
        {llmScoringHasHold ? "Clear hold and retry" : "Run Claude scoring now"}
      </button>
      <span class="text-xs leading-5 text-surface-700-300">
        {#if !llmScoring.enabled}
          Configure <code class="code-reflow">ANTHROPIC_API_KEY</code> and <code class="code-reflow">LLM_SCORING_MODEL</code> on the server to enable.
        {:else if llmScoringHasHold}
          Clears the failure hold and queues a fresh scoring run.
        {:else}
          Queues a background Claude scoring run for pending recommendations.
        {/if}
      </span>
    </form>
  </section>
  <section
    hidden={visibleTab !== "connections"}
    aria-labelledby="settings-api-access-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(4),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <div class="mb-5 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
        ><KeyRound size={19} /></span
      >
      <div class="min-w-0 flex-1">
        <h2 id="settings-api-access-heading" class="text-reflow text-lg font-semibold text-surface-950-50">API access</h2>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Connect automations and other apps to Bookward with a personal token. New tokens default to read-only access and 90-day expiration, and are shown only once when created.
        </p>
      </div>
    </div>

    <div class="mb-5 min-w-0 p-3 text-sm rounded-container bg-surface-500/10">
      <span class="block text-xs font-semibold text-surface-700-300">API base URL</span>
      <code class="url-reflow mt-1 block text-surface-950-50">{page.url.origin}/api/v1</code>
      <span class="text-reflow mt-2 block text-xs leading-5 text-surface-700-300">Send the token as <code class="code-reflow wrap-anywhere">Authorization: Bearer &lt;token&gt;</code>. Read-only tokens allow <code class="code-reflow wrap-anywhere">GET</code> requests; read and write tokens can also manage sources, record choices, and run sync jobs.</span>
      <div class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
        <a
          class="inline-flex min-h-6 items-center gap-1 font-medium text-primary-700-300 underline underline-offset-2"
          href="/api/v1/docs"
          target="_blank"
          rel="noopener noreferrer"
          >Interactive API docs <ExternalLink size={13} aria-hidden="true" /></a
        >
        <a
          class="inline-flex min-h-6 items-center gap-1 font-medium text-primary-700-300 underline underline-offset-2"
          href="/api/v1/openapi.json"
          target="_blank"
          rel="noopener noreferrer"
          >OpenAPI schema <ExternalLink size={13} aria-hidden="true" /></a
        >
      </div>
    </div>

    {#if revealedApiToken}
      <div class="mb-5 border-l-2 border-success-500 preset-tonal-success p-4">
        <div class="flex flex-wrap items-start gap-3">
          <Check size={18} class="mt-0.5 shrink-0" aria-hidden="true" />
          <div class="min-w-0 flex-1 basis-[8rem]">
            <div role="alert">
              <p class="font-semibold">Copy this token now</p>
              <p class="mt-1 text-xs leading-5">For your security, Bookward will not display it again.</p>
            </div>
            <code class="url-reflow mt-3 block rounded bg-surface-950-50/10 p-2 text-xs">{revealedApiToken}</code>
          </div>
          <button
            class="btn btn-sm min-h-9 shrink-0 preset-tonal-success"
            type="button"
            title="Copy API token"
            aria-label="Copy API token"
            onclick={() => void copyApiToken()}
          ><Copy size={14} /> Copy</button>
        </div>
      </div>
    {/if}
    <StatusRegion
      message={apiTokenCopyStatus && !apiTokenCopyStatus.error ? apiTokenCopyStatus.message : ""}
      immediate
      paused={activeView !== "settings"}
      class={apiTokenCopyStatus && !apiTokenCopyStatus.error ? "mb-3 text-xs text-surface-700-300" : "sr-only"}
    />
    {#if apiTokenCopyStatus?.error}
      <InlineAlert message={apiTokenCopyStatus.message} size="sm" class="mb-3" />
    {/if}

    <form method="POST" action="?/createApiToken" aria-labelledby="settings-api-access-heading" {@attach enhance(setPending("create-api-token"))} class="grid min-w-0 gap-3 sm:grid-cols-2">
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <label class="block min-w-0 text-sm font-medium text-surface-800-200 sm:col-span-2">
        Token name
        <input class="input mt-2" name="name" maxlength="100" placeholder="Home Assistant" required />
      </label>
      <label class="block min-w-0 text-sm font-medium text-surface-800-200">
        Access
        <select class="select mt-2 min-h-11" name="scope" bind:value={apiTokenScope}>
          <option value="read">Read-only</option>
          <option value="read_write">Read and write</option>
        </select>
      </label>
      <label class="block min-w-0 text-sm font-medium text-surface-800-200">
        Expiration
        <select class="select mt-2 min-h-11" name="expiration" bind:value={apiTokenExpiration}>
          <option value="7d">7 days</option>
          <option value="30d">30 days</option>
          <option value="90d">90 days</option>
          <option value="1y">1 year</option>
          <option value="custom">Custom date</option>
          <option value="never">No expiration</option>
        </select>
      </label>
      {#if apiTokenExpiration === "custom"}
        <label class="block min-w-0 text-sm font-medium text-surface-800-200 sm:col-span-2">
          Custom expiration date (UTC)
          <input
            class="input mt-2 min-h-11"
            type="date"
            name="expires_at"
            min={minCustomApiTokenDate}
            max={maxCustomApiTokenDate}
            bind:value={customApiTokenDate}
            required
          />
          <span class="mt-1 block text-xs font-normal text-surface-700-300">
            Choose a UTC date between 1 and 366 days from today.
          </span>
        </label>
      {/if}
      <div class="min-w-0 sm:col-span-2 sm:flex sm:justify-end">
        <button class="btn btn-reflow min-h-11 w-full preset-filled-primary-500 sm:w-auto" type="submit" aria-disabled={isPending("create-api-token")} aria-busy={isPending("create-api-token")}>
          {#if isPending("create-api-token")}<RefreshCw size={16} class="animate-spin" />{:else}<KeyRound size={16} />{/if} Generate token
        </button>
      </div>
    </form>

    {#if apiTokens.length}
      <div class="mt-6 border-t border-surface-300-700/40 pt-5">
        <h3 class="text-sm font-semibold text-surface-950-50">Existing tokens</h3>
        <ul class="mt-3 divide-y divide-surface-300-700/40 border border-surface-300-700/40">
          {#each apiTokens as token (token.id)}
            <li class="flex flex-wrap items-center gap-3 p-3">
              <div class="min-w-0 flex-1 basis-[8rem]">
                <div class="flex flex-wrap items-center gap-2">
                  <p class="text-reflow text-sm font-medium text-surface-950-50">{token.name}</p>
                  <span class="badge preset-tonal-surface">{token.scope === "read" ? "Read-only" : "Read and write"}</span>
                  {#if isApiTokenExpired(token.expires_at)}<span class="badge preset-tonal-warning">Expired</span>{/if}
                </div>
                <p class="mt-1 text-xs leading-5 text-surface-700-300"><code class="code-reflow wrap-anywhere">{token.token_prefix}…</code> · Created {formatApiTokenTimestamp(token.created_at)}</p>
                <p class="mt-1 text-xs leading-5 text-surface-700-300">Last used {token.last_used_at ? formatApiTokenTimestamp(token.last_used_at) : "Never"} · Expires {token.expires_at ? formatApiTokenTimestamp(token.expires_at) : "Never"}</p>
              </div>
              {#if token.revoked_at}
                <span class="badge preset-tonal-error">Revoked</span>
              {:else}
                <details>
                  <summary id={`settings-revoke-token-heading-${token.id}`} class="btn btn-sm btn-reflow min-h-9 cursor-pointer preset-tonal-error" aria-label={`Revoke API token ${token.name}`}><Trash size={14} /> Revoke</summary>
                  <form method="POST" action="?/revokeApiToken" aria-labelledby={`settings-revoke-token-heading-${token.id}`} {@attach enhance(setPending(`revoke-api-token-${token.id}`, optimisticRevokeToken))} class="mt-2 grid max-w-xs justify-items-start gap-2">
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <input type="hidden" name="id" value={token.id} />
                    <p class="text-xs text-surface-700-300">Apps using this token will lose access to Bookward.</p>
                    <button class="btn btn-sm btn-reflow min-h-9 preset-filled-error-500" type="submit" aria-label={`Confirm revoke: ${token.name}`} aria-disabled={isPending(`revoke-api-token-${token.id}`)} aria-busy={isPending(`revoke-api-token-${token.id}`)}>Confirm revoke</button>
                  </form>
                </details>
              {/if}
            </li>
          {/each}
        </ul>
      </div>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "connections"}
    id="settings-atom-feeds"
    aria-labelledby="settings-atom-feeds-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(4),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-5 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
        ><Rss size={19} /></span
      >
      <div class="min-w-0 flex-1">
        <h2 id="settings-atom-feeds-heading" class="text-reflow text-lg font-semibold text-surface-950-50">Atom feeds</h2>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Subscribe to Discover, Shortlist, and saved views from any RSS or Atom reader, or browse and search your Bookward catalog from OPDS 1.2 e-reader apps (such as KOReader, PocketBook, or Thorium Reader) using a private, read-only feed token. Feed URLs are shown only once when created and can be revoked at any time.
        </p>
      </div>
    </div>

    {#if revealedFeedToken}
      {const opdsCatalogUrl = $derived(`${page.url.origin}/feeds/${revealedFeedToken}/opds`)}
      {const discoverFeedUrl = $derived(`${page.url.origin}/feeds/${revealedFeedToken}/discover.atom`)}
      {const shortlistFeedUrl = $derived(`${page.url.origin}/feeds/${revealedFeedToken}/shortlist.atom`)}
      <div class="mb-5 border-l-2 border-success-500 preset-tonal-success p-4">
        <div class="flex items-start gap-3">
          <Check size={18} class="mt-0.5 shrink-0" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <div role="alert">
              <p class="font-semibold">Copy your feed URLs now</p>
              <p class="mt-1 text-xs leading-5">For your security, Bookward will not display this feed token again. Treat these URLs as private.</p>
            </div>
            <ul class="mt-3 grid gap-2.5">
              <li class="flex flex-wrap items-center gap-2 rounded bg-surface-950-50/10 p-2">
                <div class="min-w-0 flex-1 basis-[10rem]">
                  <span class="block text-xs font-semibold">OPDS 1.2 catalog</span>
                  <code class="url-reflow mt-0.5 block text-xs">{opdsCatalogUrl}</code>
                </div>
                <button
                  class="btn btn-sm min-h-9 shrink-0 preset-tonal-success"
                  type="button"
                  title="Copy OPDS 1.2 catalog URL"
                  aria-label="Copy OPDS 1.2 catalog URL"
                  onclick={() => void copyFeedUrl(opdsCatalogUrl, "OPDS 1.2 catalog URL")}
                ><Copy size={14} /> Copy</button>
              </li>
              <li class="flex flex-wrap items-center gap-2 rounded bg-surface-950-50/10 p-2">
                <div class="min-w-0 flex-1 basis-[10rem]">
                  <span class="block text-xs font-semibold">Discover</span>
                  <code class="url-reflow mt-0.5 block text-xs">{discoverFeedUrl}</code>
                </div>
                <button
                  class="btn btn-sm min-h-9 shrink-0 preset-tonal-success"
                  type="button"
                  title="Copy Discover Atom feed URL"
                  aria-label="Copy Discover Atom feed URL"
                  onclick={() => void copyFeedUrl(discoverFeedUrl, "Discover feed URL")}
                ><Copy size={14} /> Copy</button>
              </li>
              <li class="flex flex-wrap items-center gap-2 rounded bg-surface-950-50/10 p-2">
                <div class="min-w-0 flex-1 basis-[10rem]">
                  <span class="block text-xs font-semibold">Shortlist</span>
                  <code class="url-reflow mt-0.5 block text-xs">{shortlistFeedUrl}</code>
                </div>
                <button
                  class="btn btn-sm min-h-9 shrink-0 preset-tonal-success"
                  type="button"
                  title="Copy Shortlist Atom feed URL"
                  aria-label="Copy Shortlist Atom feed URL"
                  onclick={() => void copyFeedUrl(shortlistFeedUrl, "Shortlist feed URL")}
                ><Copy size={14} /> Copy</button>
              </li>
              {#each feedSupportedSavedViews as preset (preset.id)}
                {const viewFeedUrl = $derived(`${page.url.origin}/feeds/${revealedFeedToken}/views/${encodeURIComponent(preset.id)}.atom`)}
                <li class="flex flex-wrap items-center gap-2 rounded bg-surface-950-50/10 p-2">
                  <div class="min-w-0 flex-1 basis-[10rem]">
                    <span class="block text-xs font-semibold">{preset.name} ({preset.view === "saved" ? "Shortlist" : "Discover"})</span>
                    <code class="url-reflow mt-0.5 block text-xs">{viewFeedUrl}</code>
                  </div>
                  <button
                    class="btn btn-sm min-h-9 shrink-0 preset-tonal-success"
                    type="button"
                    title={`Copy ${preset.name} Atom feed URL`}
                    aria-label={`Copy ${preset.name} Atom feed URL`}
                    onclick={() => void copyFeedUrl(viewFeedUrl, `${preset.name} feed URL`)}
                  ><Copy size={14} /> Copy</button>
                </li>
              {/each}
            </ul>
          </div>
        </div>
      </div>
    {/if}
    <StatusRegion
      message={feedTokenCopyStatus && !feedTokenCopyStatus.error ? feedTokenCopyStatus.message : ""}
      immediate
      paused={activeView !== "settings"}
      class={feedTokenCopyStatus && !feedTokenCopyStatus.error ? "mb-3 text-xs text-surface-700-300" : "sr-only"}
    />
    {#if feedTokenCopyStatus?.error}
      <InlineAlert message={feedTokenCopyStatus.message} size="sm" class="mb-3" />
    {/if}

    <form method="POST" action="?/createFeedToken" aria-labelledby="settings-atom-feeds-heading" {@attach enhance(setPending("create-feed-token"))} class="grid min-w-0 gap-3 sm:grid-cols-2">
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <label class="block min-w-0 text-sm font-medium text-surface-800-200">
        Feed token name
        <input class="input mt-2" name="name" maxlength="100" placeholder="Miniflux / NetNewsWire / KOReader" required />
      </label>
      <label class="block min-w-0 text-sm font-medium text-surface-800-200">
        Feed token expiration
        <select class="select mt-2 min-h-11" name="expiration" bind:value={feedTokenExpiration}>
          <option value="never">No expiration</option>
          <option value="7d">7 days</option>
          <option value="30d">30 days</option>
          <option value="90d">90 days</option>
          <option value="1y">1 year</option>
          <option value="custom">Custom date</option>
        </select>
      </label>
      {#if feedTokenExpiration === "custom"}
        <label class="block min-w-0 text-sm font-medium text-surface-800-200 sm:col-span-2">
          Custom feed token expiration date (UTC)
          <input
            class="input mt-2 min-h-11"
            type="date"
            name="expires_at"
            min={minCustomApiTokenDate}
            max={maxCustomApiTokenDate}
            bind:value={customFeedTokenDate}
            required
          />
          <span class="mt-1 block text-xs font-normal text-surface-700-300">
            Choose a UTC date between 1 and 366 days from today.
          </span>
        </label>
      {/if}
      <div class="min-w-0 sm:col-span-2 sm:flex sm:justify-end">
        <button class="btn btn-reflow min-h-11 w-full preset-filled-primary-500 sm:w-auto" type="submit" aria-disabled={isPending("create-feed-token")} aria-busy={isPending("create-feed-token")}>
          {#if isPending("create-feed-token")}<RefreshCw size={16} class="animate-spin" />{:else}<Rss size={16} />{/if} Generate feed token
        </button>
      </div>
    </form>

    {#if feedTokens.length}
      <div class="mt-6 border-t border-surface-300-700/40 pt-5">
        <h3 class="text-sm font-semibold text-surface-950-50">Active feed tokens</h3>
        <ul class="mt-3 divide-y divide-surface-300-700/40 border border-surface-300-700/40">
          {#each feedTokens as token (token.id)}
            <li class="flex flex-wrap items-center gap-3 p-3">
              <div class="min-w-0 flex-1 basis-[8rem]">
                <div class="flex flex-wrap items-center gap-2">
                  <p class="text-reflow text-sm font-medium text-surface-950-50">{token.name}</p>
                  <span class="badge preset-tonal-surface">Atom feeds</span>
                  {#if isApiTokenExpired(token.expires_at)}<span class="badge preset-tonal-warning">Expired</span>{/if}
                </div>
                <p class="mt-1 text-xs leading-5 text-surface-700-300"><code class="code-reflow wrap-anywhere">{token.token_prefix}…</code> · Created {formatApiTokenTimestamp(token.created_at)}</p>
                <p class="mt-1 text-xs leading-5 text-surface-700-300">Last used {token.last_used_at ? formatApiTokenTimestamp(token.last_used_at) : "Never"} · Expires {token.expires_at ? formatApiTokenTimestamp(token.expires_at) : "Never"}</p>
              </div>
              {#if token.revoked_at}
                <span class="badge preset-tonal-error">Revoked</span>
              {:else}
                <details>
                  <summary id={`settings-revoke-feed-token-heading-${token.id}`} class="btn btn-sm btn-reflow min-h-9 cursor-pointer preset-tonal-error" aria-label={`Revoke feed token ${token.name}`}><Trash size={14} /> Revoke</summary>
                  <form method="POST" action="?/revokeFeedToken" aria-labelledby={`settings-revoke-feed-token-heading-${token.id}`} {@attach enhance(setPending(`revoke-feed-token-${token.id}`, optimisticRevokeFeedToken))} class="mt-2 grid max-w-xs justify-items-start gap-2">
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <input type="hidden" name="id" value={token.id} />
                    <p class="text-xs text-surface-700-300">Feed readers subscribed with this token will stop receiving updates.</p>
                    <button class="btn btn-sm btn-reflow min-h-9 preset-filled-error-500" type="submit" aria-label={`Confirm revoke feed token: ${token.name}`} aria-disabled={isPending(`revoke-feed-token-${token.id}`)} aria-busy={isPending(`revoke-feed-token-${token.id}`)}>Confirm revoke</button>
                  </form>
                </details>
              {/if}
            </li>
          {/each}
        </ul>
      </div>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "connections"}
    id="settings-bookmarklet"
    aria-labelledby="settings-bookmarklet-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(4),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-5 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
        ><Bookmark size={19} /></span
      >
      <div class="min-w-0 flex-1">
        <h2 id="settings-bookmarklet-heading" class="text-reflow text-lg font-semibold text-surface-950-50">Quick-check bookmarklet</h2>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Check any book from a bookstore, publisher page, or blog in one click—no browser extension needed. Drag the button below to your bookmarks bar, or copy the bookmarklet URL to add it manually.
        </p>
      </div>
    </div>

    {#if bookmarkletHref && bookmarkletOrigin}
      <div class="flex flex-wrap items-center gap-3">
        <a
          href={bookmarkletHref}
          draggable="true"
          class="btn btn-reflow min-h-11 preset-filled-primary-500"
          aria-describedby="settings-bookmarklet-hint"
          onclick={(event) => {
            event.preventDefault();
            bookmarkletCopyStatus = {
              error: false,
              message:
                "Drag Check in Bookward to your bookmarks bar, or copy the bookmarklet URL to save it as a bookmark.",
            };
          }}
        >
          <Bookmark size={16} aria-hidden="true" />
          Check in Bookward
        </a>
        <button
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          type="button"
          onclick={() => void copyBookmarkletUrl()}
        >
          <Copy size={16} aria-hidden="true" />
          Copy bookmarklet URL
        </button>
      </div>
      <p id="settings-bookmarklet-hint" class="mt-3 text-xs leading-5 text-surface-700-300">
        When clicked on another site, it sends your highlighted text, the page's ISBN, or the page title to <code class="code-reflow wrap-anywhere">{bookmarkletOrigin}/?view=sources</code> and opens Check a book in a new tab.
      </p>
    {:else}
      <p class="text-sm text-surface-700-300">
        Open Bookward over <code class="code-reflow">http://</code> or <code class="code-reflow">https://</code> to generate a bookmarklet for this instance.
      </p>
    {/if}

    <StatusRegion
      message={bookmarkletCopyStatus && !bookmarkletCopyStatus.error ? bookmarkletCopyStatus.message : ""}
      immediate
      paused={activeView !== "settings"}
      class={bookmarkletCopyStatus && !bookmarkletCopyStatus.error ? "mt-3 text-xs text-surface-700-300" : "sr-only"}
    />
    {#if bookmarkletCopyStatus?.error}
      <InlineAlert message={bookmarkletCopyStatus.message} size="sm" class="mt-3" />
    {/if}
  </section>
  <section
    hidden={visibleTab !== "digest"}
    aria-labelledby="settings-weekly-digest-heading"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(4),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <form method="POST" action="?/configureDigest" aria-labelledby="settings-weekly-digest-heading" {@attach enhance(setPending("digest-settings", optimisticDigestSettings))}>
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <div class="relative flex min-w-0 flex-wrap items-center gap-4">
        <span class="grid size-11 shrink-0 place-items-center preset-tonal-secondary" aria-hidden="true"><Bell size={20} /></span>
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-3">
            <h2 id="settings-weekly-digest-heading" class="text-lg font-semibold text-surface-950-50">
              <label id="digest-enabled-label" for="digest-enabled" class="cursor-pointer after:absolute after:inset-0 after:z-10 after:content-['']">Weekly digest</label>
            </h2>
            <span class="badge preset-tonal-surface">{digestEnabled ? "On" : "Off"}</span>
          </div>
          <p id="digest-enabled-description" class="mt-1 text-sm text-surface-700-300">A short list of your strongest new matches, on your schedule.</p>
        </div>
        <SwitchControl
          id="digest-enabled"
          name="enabled"
          ariaLabelledBy="digest-enabled-label"
          ariaDescribedBy="digest-enabled-description"
          class="z-20"
          bind:checked={() => digestEnabled, (next) => (digestEnabledOverride = next)}
        />
      </div>
      {#if hasUnreadableDigestSecret}
        <p class="mt-4 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">
          Saved digest delivery credentials could not be decrypted with the current encryption key. Enter replacement credentials or clear the saved credentials below.
        </p>
      {/if}

      <div class="mt-6 min-w-0">
        <div class="grid min-w-0 gap-5 lg:grid-cols-[0.95fr_1.05fr]">
          <section aria-labelledby="settings-digest-schedule-heading" class="min-w-0">
            <div class="mb-4 flex min-w-0 flex-wrap items-center justify-between gap-3">
              <div class="min-w-0">
                <h3 id="settings-digest-schedule-heading" class="font-semibold text-surface-950-50">Schedule</h3>
                <p class="mt-1 text-sm text-surface-700-300">When should Bookward check in?</p>
              </div>
              <span class="badge shrink-0 preset-tonal-secondary">{digestEnabled ? "Automatic" : "Paused"}</span>
            </div>
            <div class="grid min-w-0 gap-4 sm:grid-cols-2">
              <label class="block min-w-0 text-sm font-medium text-surface-800-200">Day<select class="select mt-2" name="day" value={String(digestDay)} onchange={(event) => (digestDayOverride = Number((event.currentTarget as HTMLSelectElement).value))}>
                <option value="1" selected={digestDay === 1}>Monday</option>
                <option value="2" selected={digestDay === 2}>Tuesday</option>
                <option value="3" selected={digestDay === 3}>Wednesday</option>
                <option value="4" selected={digestDay === 4}>Thursday</option>
                <option value="5" selected={digestDay === 5}>Friday</option>
                <option value="6" selected={digestDay === 6}>Saturday</option>
                <option value="7" selected={digestDay === 7}>Sunday</option>
              </select></label>
              <label class="block min-w-0 text-sm font-medium text-surface-800-200">Time<input class="input mt-2" name="time" type="time" value={digestTime} oninput={(event) => (digestTimeOverride = (event.currentTarget as HTMLInputElement).value)} required /></label>
              <label class="block min-w-0 text-sm font-medium text-surface-800-200 sm:col-span-2">Timezone<input class="input mt-2" name="timezone" value={digestTimezone} oninput={(event) => (digestTimezoneOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="America/Phoenix" required /></label>
              <label class="block min-w-0 text-sm font-medium text-surface-800-200">Minimum match<input class="input mt-2" name="minimumScore" type="number" min="0" max="100" step="1" value={digestMinimumScore} oninput={(event) => (digestMinimumScoreOverride = (event.currentTarget as HTMLInputElement).value)} required /></label>
              <label class="block min-w-0 text-sm font-medium text-surface-800-200">Books per digest<input class="input mt-2" name="maximumBooks" type="number" min="1" max="20" step="1" value={digestMaximumBooks} oninput={(event) => (digestMaximumBooksOverride = (event.currentTarget as HTMLInputElement).value)} required /></label>
              <div class="min-w-0 sm:col-span-2">
                <label class="block min-w-0 text-sm font-medium text-surface-800-200">
                  Saved view
                  <select
                    class="select mt-2"
                    name="filterPresetId"
                    value={digestFilterPresetId}
                    onchange={(event) =>
                      (digestFilterPresetIdOverride = (
                        event.currentTarget as HTMLSelectElement
                      ).value)}
                  >
                    <option value="" selected={digestFilterPresetId === ""}>All recommendations</option>
                    {#each discoverFilterPresets as preset (preset.id)}
                      <option
                        value={preset.id}
                        selected={digestFilterPresetId === preset.id}
                      >
                        {preset.name}
                      </option>
                    {/each}
                  </select>
                </label>
                {#if selectedDigestFilterPreset}
                  <p class="mt-1.5 text-xs text-surface-700-300">
                    {formatDigestPresetSummary(selectedDigestFilterPreset)}
                  </p>
                {:else if savedDigestFilterPresetSemantic && digestFilterPresetId === ""}
                  <p class="mt-2 border-l-2 border-warning-500 preset-tonal-warning p-2.5 text-xs leading-5 text-surface-900-100">
                    Your previously selected Discover saved view now uses semantic search, which weekly digests do not support. Weekly digests currently fall back to all recommendations. Save settings to clear this notice or pick another view.
                  </p>
                {:else if savedDigestFilterPresetMissing && digestFilterPresetId === ""}
                  <p class="mt-2 border-l-2 border-warning-500 preset-tonal-warning p-2.5 text-xs leading-5 text-surface-900-100">
                    Your previously selected Discover saved view was deleted. Weekly digests currently fall back to all recommendations. Save settings to clear this notice or pick another view.
                  </p>
                {:else if discoverFilterPresets.length === 0}
                  <p class="mt-1.5 text-xs text-surface-700-300">
                    {hasSemanticDiscoverPresets
                      ? "Weekly digests only support Discover saved views with literal search or no search query."
                      : "Save a filtered view in Discover to scope your weekly digest."}
                  </p>
                {:else}
                  <p class="mt-1.5 text-xs text-surface-700-300">
                    {hasSemanticDiscoverPresets
                      ? "Choose a saved Discover view to scope weekly picks, or include all recommendations. Semantic search views aren’t shown because weekly digests use literal search."
                      : "Choose a saved Discover view to scope weekly picks, or include all recommendations."}
                  </p>
                {/if}
              </div>
            </div>
            <div class="relative mt-4 flex min-w-0 items-center justify-between gap-4 border-t border-surface-300-700/40 pt-4 text-sm font-medium text-surface-800-200">
              <div class="min-w-0 flex-1">
                <label id="digest-only-new-label" for="digest-only-new" class="block cursor-pointer text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Only send new books</label>
                <p id="digest-only-new-description" class="mt-1 text-xs font-normal text-surface-700-300">Skip recommendations already included in a digest.</p>
              </div>
              <SwitchControl
                id="digest-only-new"
                name="onlyNew"
                ariaLabelledBy="digest-only-new-label"
                ariaDescribedBy="digest-only-new-description"
                class="z-20"
                bind:checked={() => digestOnlyNew, (next) => (digestOnlyNewOverride = next)}
              />
            </div>
            <div class="relative mt-4 flex min-w-0 items-center justify-between gap-4 border-t border-surface-300-700/40 pt-4 text-sm font-medium text-surface-800-200">
              <div class="min-w-0 flex-1">
                <label id="digest-include-quote-resurface-label" for="digest-include-quote-resurface" class="block cursor-pointer text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Include a saved quote</label>
                <p id="digest-include-quote-resurface-description" class="mt-1 text-xs font-normal text-surface-700-300">Resurface one passage from your saved reading history quotes in each weekly digest, rotating through your library.</p>
              </div>
              <SwitchControl
                id="digest-include-quote-resurface"
                name="includeQuoteResurface"
                ariaLabelledBy="digest-include-quote-resurface-label"
                ariaDescribedBy="digest-include-quote-resurface-description"
                class="z-20"
                bind:checked={
                  () => digestIncludeQuoteResurface,
                  (next) => (digestIncludeQuoteResurfaceOverride = next)
                }
              />
            </div>
            <div class="mt-4 border-t border-surface-300-700/40 pt-4">
              <div class="relative flex min-w-0 items-center justify-between gap-4 text-sm font-medium text-surface-800-200">
                <div class="min-w-0 flex-1">
                  <label id="digest-include-deadlines-label" for="digest-include-deadlines" class="block cursor-pointer text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Include upcoming deadlines</label>
                  <p id="digest-include-deadlines-description" class="mt-1 text-xs font-normal text-surface-700-300">Include active loan due dates, ready library hold expirations, and snoozed books waking soon (plus any overdue items). Turning this on sends the names of people and libraries books are loaned to or from in every enabled digest channel.</p>
                </div>
                <SwitchControl
                  id="digest-include-deadlines"
                  name="includeDeadlines"
                  ariaLabelledBy="digest-include-deadlines-label"
                  ariaDescribedBy="digest-include-deadlines-description"
                  class="z-20"
                  bind:checked={
                    () => digestIncludeDeadlines,
                    (next) => (digestIncludeDeadlinesOverride = next)
                  }
                />
              </div>
              {#if digestIncludeDeadlines}
                <label class="mt-3 block min-w-0 max-w-xs text-sm font-medium text-surface-800-200">
                  Deadline lookahead (days)
                  <input
                    class="input mt-2"
                    name="deadlineLookaheadDays"
                    type="number"
                    min="1"
                    max="90"
                    step="1"
                    value={digestDeadlineLookaheadDays}
                    oninput={(event) =>
                      (digestDeadlineLookaheadDaysOverride = (
                        event.currentTarget as HTMLInputElement
                      ).value)}
                    required
                  />
                </label>
              {:else}
                <input
                  type="hidden"
                  name="deadlineLookaheadDays"
                  value={digestDeadlineLookaheadDays}
                />
              {/if}
            </div>
            <div class="relative mt-4 flex min-w-0 items-center justify-between gap-4 border-t border-surface-300-700/40 pt-4 text-sm font-medium text-surface-800-200">
              <div class="min-w-0 flex-1">
                <label id="digest-include-reading-anniversaries-label" for="digest-include-reading-anniversaries" class="block cursor-pointer text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Include reading anniversaries</label>
                <p id="digest-include-reading-anniversaries-description" class="mt-1 text-xs font-normal text-surface-700-300">Include books you finished this week in earlier years, along with star ratings and short review excerpts. Omitted automatically when no completions match.</p>
              </div>
              <SwitchControl
                id="digest-include-reading-anniversaries"
                name="includeReadingAnniversaries"
                ariaLabelledBy="digest-include-reading-anniversaries-label"
                ariaDescribedBy="digest-include-reading-anniversaries-description"
                class="z-20"
                bind:checked={
                  () => digestIncludeReadingAnniversaries,
                  (next) => (digestIncludeReadingAnniversariesOverride = next)
                }
              />
            </div>
          </section>

          <section aria-labelledby="settings-digest-delivery-heading" class="min-w-0">
            <div class="mb-4 min-w-0">
              <h3 id="settings-digest-delivery-heading" class="font-semibold text-surface-950-50">Delivery</h3>
              <p class="mt-1 text-sm text-surface-700-300">Configure and test one or more channels before turning on the schedule. Digests can send book titles, authors, scores, recommendation reasons, and source names. JSON webhooks also include book IDs, release dates, genres, the digest period and generation time, and Bookward and review links.</p>
            </div>
            <div class="grid min-w-0 gap-3">
              <div role="group" aria-labelledby="digest-discord-label" class="relative min-w-0 p-4 rounded-container bg-surface-500/10">
                <div class="relative flex min-w-0 items-center gap-3">
                  <span class="grid size-9 shrink-0 place-items-center preset-tonal-secondary" aria-hidden="true"><MessageCircle size={17} /></span>
                  <div class="min-w-0 flex-1">
                    <label id="digest-discord-label" for="digest-discord" class="block cursor-pointer font-medium text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Discord</label>
                    <p id="digest-discord-description" class="mt-0.5 text-xs text-surface-700-300">Post to a webhook</p>
                  </div>
                  <SwitchControl
                    id="digest-discord"
                    name="channels"
                    value="discord"
                    ariaLabelledBy="digest-discord-label"
                    ariaDescribedBy="digest-discord-description"
                    class="z-20"
                    bind:checked={() => digestDiscord, (next) => (digestDiscordOverride = next)}
                  />
                </div>
                {#if !digestDiscord}
                  <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
                    {#if digestSettings.discord_webhook_set}<span class="badge preset-tonal-surface">Webhook saved · off schedule</span>{/if}
                    <button
                      type="button"
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                      aria-expanded={showDiscordFields}
                      onclick={() => (digestDiscordExpanded = !digestDiscordExpanded)}
                    >
                      {showDiscordFields ? "Hide webhook settings" : digestSettings.discord_webhook_set ? "Edit webhook" : "Configure webhook"}
                    </button>
                  </div>
                {/if}
                {#if showDiscordFields}<div in:slide={{ duration: motionDuration(200) }} out:fade={{ duration: motionDuration(140) }} class="mt-4 min-w-0 space-y-3">
                  <label class="block min-w-0 text-sm font-medium text-surface-800-200">Webhook URL<input class="input mt-2" name="discordWebhook" type="url" value={digestDiscordWebhook} oninput={(event) => (digestDiscordWebhook = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.discord_webhook_set ? "Already configured · leave blank to keep" : "https://discord.com/api/webhooks/…"} /></label>
                  {#if digestSettings.discord_webhook_set || hasUnreadableDigestDiscord}<label class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"><input class="checkbox size-6 shrink-0" type="checkbox" name="clearDiscord" checked={digestClearDiscord} onchange={(event) => (digestClearDiscord = (event.currentTarget as HTMLInputElement).checked)} /> Clear saved webhook</label>{/if}
                </div>{:else}<input type="hidden" name="discordWebhook" value={digestDiscordWebhook} />{#if digestClearDiscord}<input type="hidden" name="clearDiscord" value="on" />{/if}{/if}
              </div>

              <div role="group" aria-labelledby="digest-email-label" class="relative min-w-0 p-4 rounded-container bg-surface-500/10">
                <div class="relative flex min-w-0 items-center gap-3">
                  <span class="grid size-9 shrink-0 place-items-center preset-tonal-tertiary" aria-hidden="true"><Mail size={17} /></span>
                  <div class="min-w-0 flex-1">
                    <label id="digest-email-label" for="digest-email" class="block cursor-pointer font-medium text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Email</label>
                    <p id="digest-email-description" class="mt-0.5 text-xs text-surface-700-300">Send through your SMTP server</p>
                  </div>
                  <SwitchControl
                    id="digest-email"
                    name="channels"
                    value="email"
                    ariaLabelledBy="digest-email-label"
                    ariaDescribedBy="digest-email-description"
                    activeClass="preset-filled-secondary-500"
                    class="z-20"
                    bind:checked={() => digestEmail, (next) => (digestEmailOverride = next)}
                  />
                </div>
                {#if !digestEmail}
                  <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
                    {#if hasSavedDigestChannelCredentials(digestSettings, "email")}<span class="badge preset-tonal-surface">SMTP saved · off schedule</span>{/if}
                    <button
                      type="button"
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                      aria-expanded={showEmailFields}
                      onclick={() => (digestEmailExpanded = !digestEmailExpanded)}
                    >
                      {showEmailFields ? "Hide SMTP settings" : hasSavedDigestChannelCredentials(digestSettings, "email") ? "Edit SMTP settings" : "Configure SMTP"}
                    </button>
                  </div>
                {/if}
                {#if showEmailFields}<div in:slide={{ duration: motionDuration(200) }} out:fade={{ duration: motionDuration(140) }} class="mt-4 min-w-0 space-y-4">
                  <div class="grid min-w-0 gap-4 sm:grid-cols-2">
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">Recipient<input class="input mt-2" name="emailTo" type="email" value={digestEmailTo} oninput={(event) => (digestEmailToOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="you@example.com" /></label>
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">From address<input class="input mt-2" name="emailFrom" type="email" value={digestEmailFrom} oninput={(event) => (digestEmailFromOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="bookward@example.com" /></label>
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200 sm:col-span-2">SMTP host<input class="input mt-2" name="smtpHost" value={digestSmtpHost} oninput={(event) => (digestSmtpHostOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="smtp.example.com" /></label>
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">Port<input class="input mt-2" name="smtpPort" type="number" min="1" max="65535" value={digestSmtpPort} oninput={(event) => (digestSmtpPortOverride = (event.currentTarget as HTMLInputElement).value)} /></label>
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">Security<select class="select mt-2" name="smtpSecurity" value={digestSmtpSecurity} onchange={(event) => (digestSmtpSecurityOverride = (event.currentTarget as HTMLSelectElement).value as "none" | "starttls" | "ssl")}><option value="starttls" selected={digestSmtpSecurity === "starttls"}>STARTTLS</option><option value="ssl" selected={digestSmtpSecurity === "ssl"}>SSL / TLS</option><option value="none" selected={digestSmtpSecurity === "none"}>None</option></select></label>
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">Username<input class="input mt-2" name="smtpUsername" value={digestSmtpUsername} oninput={(event) => (digestSmtpUsername = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.smtp_username_set ? "Already configured · leave blank" : "Optional"} /></label>
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">Password<input class="input mt-2" name="smtpPassword" type="password" value={digestSmtpPassword} oninput={(event) => (digestSmtpPassword = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.smtp_password_set ? "Already configured · leave blank" : "Optional"} /></label>
                  </div>
                  {#if digestSettings.smtp_username_set || digestSettings.smtp_password_set || hasUnreadableDigestSmtp}<label class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"><input class="checkbox size-6 shrink-0" type="checkbox" name="clearSmtpCredentials" checked={digestClearSmtpCredentials} onchange={(event) => (digestClearSmtpCredentials = (event.currentTarget as HTMLInputElement).checked)} /> Clear saved credentials</label>{/if}
                </div>{:else}<input type="hidden" name="emailTo" value={digestEmailTo} /><input type="hidden" name="emailFrom" value={digestEmailFrom} /><input type="hidden" name="smtpHost" value={digestSmtpHost} /><input type="hidden" name="smtpPort" value={digestSmtpPort} /><input type="hidden" name="smtpSecurity" value={digestSmtpSecurity} /><input type="hidden" name="smtpUsername" value={digestSmtpUsername} /><input type="hidden" name="smtpPassword" value={digestSmtpPassword} />{#if digestClearSmtpCredentials}<input type="hidden" name="clearSmtpCredentials" value="on" />{/if}{/if}
              </div>

              <div role="group" aria-labelledby="digest-webhook-label" class="relative min-w-0 p-4 rounded-container bg-surface-500/10">
                <div class="relative flex min-w-0 items-center gap-3">
                  <span class="grid size-9 shrink-0 place-items-center preset-tonal-primary" aria-hidden="true"><Link2 size={17} /></span>
                  <div class="min-w-0 flex-1">
                    <label id="digest-webhook-label" for="digest-webhook" class="block cursor-pointer font-medium text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Webhook</label>
                    <p id="digest-webhook-description" class="mt-0.5 text-xs text-surface-700-300">POST JSON or plain text to an HTTPS endpoint</p>
                  </div>
                  <SwitchControl
                    id="digest-webhook"
                    name="channels"
                    value="webhook"
                    ariaLabelledBy="digest-webhook-label"
                    ariaDescribedBy="digest-webhook-description"
                    class="z-20"
                    bind:checked={() => digestWebhook, (next) => (digestWebhookOverride = next)}
                  />
                </div>
                {#if !digestWebhook}
                  <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
                    {#if digestSettings.webhook_url_set}<span class="badge preset-tonal-surface">Webhook saved · off schedule</span>{/if}
                    <button
                      type="button"
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                      aria-expanded={showWebhookFields}
                      onclick={() => (digestWebhookExpanded = !digestWebhookExpanded)}
                    >
                      {showWebhookFields ? "Hide webhook settings" : digestSettings.webhook_url_set ? "Edit webhook" : "Configure webhook"}
                    </button>
                  </div>
                {/if}
                {#if showWebhookFields}<div in:slide={{ duration: motionDuration(200) }} out:fade={{ duration: motionDuration(140) }} class="mt-4 min-w-0 space-y-3 border-t border-surface-300-700/40 pt-4">
                  <label class="block min-w-0 text-sm font-medium text-surface-800-200">Webhook URL<input class="input mt-2" name="webhookUrl" type="url" value={digestWebhookUrl} oninput={(event) => (digestWebhookUrl = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.webhook_url_set ? "Already configured · leave blank to keep" : "https://ntfy.example.com/bookward"} /></label>
                  <label class="block min-w-0 text-sm font-medium text-surface-800-200">Payload format<select class="select mt-2" name="webhookFormat" value={digestWebhookFormat} onchange={(event) => (digestWebhookFormatOverride = (event.currentTarget as HTMLSelectElement).value as "json" | "text")}><option value="json" selected={digestWebhookFormat === "json"}>Structured JSON</option><option value="text" selected={digestWebhookFormat === "text"}>Plain text</option></select></label>
                  <div class="grid min-w-0 gap-3 sm:grid-cols-2">
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">Authorization header<input class="input mt-2" name="webhookAuthHeader" type="text" autocomplete="off" value={digestWebhookAuthHeader} oninput={(event) => (digestWebhookAuthHeader = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.webhook_auth_header_set ? "Already configured · leave blank" : "Bearer token"} /></label>
                    <label class="block min-w-0 text-sm font-medium text-surface-800-200">Signing secret<input class="input mt-2" name="webhookSecret" type="password" value={digestWebhookSecret} oninput={(event) => (digestWebhookSecret = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.webhook_secret_set ? "Already configured · leave blank" : "HMAC-SHA256 secret"} /></label>
                  </div>
                  <p class="text-xs text-surface-700-300">HTTPS is required for all webhook URLs, including allowlisted local hosts. Configure an authorization header or a signing secret to authenticate deliveries.</p>
                  {#if digestSettings.webhook_url_set || hasUnreadableDigestWebhookUrl}<label class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"><input class="checkbox size-6 shrink-0" type="checkbox" name="clearWebhook" checked={digestClearWebhook} onchange={(event) => (digestClearWebhook = (event.currentTarget as HTMLInputElement).checked)} /> Clear saved webhook URL</label>{/if}
                  {#if digestSettings.webhook_auth_header_set || hasUnreadableDigestWebhookAuthHeader}<label class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"><input class="checkbox size-6 shrink-0" type="checkbox" name="clearWebhookAuthHeader" checked={digestClearWebhookAuthHeader} onchange={(event) => (digestClearWebhookAuthHeader = (event.currentTarget as HTMLInputElement).checked)} /> Clear saved authorization header</label>{/if}
                  {#if digestSettings.webhook_secret_set || hasUnreadableDigestWebhookSecret}<label class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"><input class="checkbox size-6 shrink-0" type="checkbox" name="clearWebhookSecret" checked={digestClearWebhookSecret} onchange={(event) => (digestClearWebhookSecret = (event.currentTarget as HTMLInputElement).checked)} /> Clear saved signing secret</label>{/if}
                </div>{:else}<input type="hidden" name="webhookUrl" value={digestWebhookUrl} /><input type="hidden" name="webhookFormat" value={digestWebhookFormat} /><input type="hidden" name="webhookAuthHeader" value={digestWebhookAuthHeader} /><input type="hidden" name="webhookSecret" value={digestWebhookSecret} />{#if digestClearWebhook}<input type="hidden" name="clearWebhook" value="on" />{/if}{#if digestClearWebhookAuthHeader}<input type="hidden" name="clearWebhookAuthHeader" value="on" />{/if}{#if digestClearWebhookSecret}<input type="hidden" name="clearWebhookSecret" value="on" />{/if}{/if}
              </div>
            </div>
          </section>
        </div>
        <label class="mt-5 block min-w-0 text-sm font-medium text-surface-800-200">Bookward public URL<input class="input mt-2" name="appUrl" type="url" value={digestAppUrl} oninput={(event) => (digestAppUrlOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="https://bookward.example.com" required /></label>
      </div>
      <StatusRegion
        message={digestDirty ? "Save digest settings to apply your edits before sending a test or running the digest." : ""}
        paused={activeView !== "settings"}
      />
      <div class="mt-6 flex flex-col gap-3 border-t border-surface-300-700/40 pt-5 sm:flex-row sm:items-center sm:justify-between">
        {#if digestDirty}
          <p class="text-sm font-medium text-warning-700-300">Save digest settings to apply your edits before sending a test or running the digest.</p>
        {:else if digestEnabled}
          <p class="text-sm text-surface-700-300">Bookward checks this schedule even while the browser is closed.</p>
        {:else}
          <p in:fade={{ duration: motionDuration(180) }} class="text-sm text-surface-700-300">Weekly schedule is off. Save a channel below to test delivery before turning on automatic digests.</p>
        {/if}
        <button class="btn btn-reflow min-h-11 w-full preset-filled-primary-500 sm:w-auto" type="submit" aria-disabled={isPending("digest-settings")} aria-busy={isPending("digest-settings")}>{#if isPending("digest-settings")}<RefreshCw size={16} class="animate-spin" />{:else}<Check size={16} />{/if} Save digest settings</button>
      </div>
    </form>
    <div class="mt-5 flex flex-wrap items-center gap-2 border-t border-surface-300-700/40 pt-5">
      <button
        type="button"
        class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
        onclick={() => void loadDigestPreview()}
        aria-disabled={digestPreviewLoading}
        aria-busy={digestPreviewLoading}
      >
        {#if digestPreviewLoading}<RefreshCw size={15} class="animate-spin" />{:else}<Search size={15} />{/if}
        Preview matching books
      </button>
      {#each ["discord", "email", "webhook"] as const as channel}
        {#if shouldShowDigestTestButton(digestSettings, digestDraft, channel)}<form method="POST" action="?/sendDigestTest" aria-labelledby={`settings-digest-test-${channel}-button`} {@attach enhance(setPending(`digest-test-${channel}`))}>
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <input type="hidden" name="channel" value={channel} />
          <button id={`settings-digest-test-${channel}-button`} class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" type="submit" disabled={!canTestDigestChannel(digestSettings, digestDraft, channel)} aria-disabled={isPending(`digest-test-${channel}`)} aria-busy={isPending(`digest-test-${channel}`)}>{#if isPending(`digest-test-${channel}`)}<RefreshCw size={15} class="animate-spin" />{:else if channel === "discord"}<MessageCircle size={15} />{:else if channel === "webhook"}<Link2 size={15} />{:else}<Mail size={15} />{/if} Send {channel} test</button>
        </form>{/if}
      {/each}
      <form method="POST" action="?/runDigest" aria-labelledby="settings-run-digest-button" {@attach enhance(setPending("digest-run"))} class="sm:ml-auto">
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <button id="settings-run-digest-button" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" type="submit" disabled={!canRunDigestNow(digestSettings, digestDraft)} aria-disabled={isPending("digest-run")} aria-busy={isPending("digest-run")}>{#if isPending("digest-run")}<RefreshCw size={15} class="animate-spin" />{:else}<Send size={15} />{/if} Run digest now</button>
      </form>
    </div>
    <StatusRegion
      message={digestPreviewStatusMessage}
      immediate
      paused={activeView !== "settings"}
    />
    <InlineAlert message={digestPreviewError} size="sm" class="mt-3" />
    {#if digestPreview}
      <div class="mt-4 min-w-0 space-y-3 p-4 text-sm rounded-container bg-surface-500/10">
        <div class="flex min-w-0 flex-wrap items-center justify-between gap-2">
          <p class="min-w-0 font-medium text-surface-950-50">
            {#if digestPreview.count === 0}
              0 matching books{#if digestPreview.filter_preset_name}{` in ${digestPreview.filter_preset_name}`}{/if} (score ≥ {digestPreview.minimum_score})
            {:else}
              {digestPreview.count} matching book{digestPreview.count === 1 ? "" : "s"}{#if digestPreview.filter_preset_name}{` in ${digestPreview.filter_preset_name}`}{/if} (score ≥ {digestPreview.minimum_score}, up to {digestPreview.maximum_books})
            {/if}
          </p>
          <a
            href="/?view=discover&digest=1"
            class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
            onclick={(event) => {
              if (
                event.defaultPrevented ||
                event.button !== 0 ||
                event.metaKey ||
                event.ctrlKey ||
                event.shiftKey ||
                event.altKey
              ) {
                return;
              }
              event.preventDefault();
              void goto("?view=discover&digest=1", { shallow: true });
            }}
          >
            <Compass size={14} /> Open in Discover
          </a>
        </div>
        {#if digestPreview.items.length > 0}
          <ul class="space-y-2 border-t border-surface-300-700/40 pt-3">
            {#each digestPreview.items as item (item.id)}
              <li class="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-surface-800-200">
                <span class="min-w-0 break-words"><strong class="font-medium text-surface-950-50">{item.title}</strong>{#if item.author}{" — "}{item.author}{/if}</span>
                <span class="shrink-0 text-xs text-surface-700-300">Score {Number(item.score).toFixed(0)}</span>
              </li>
            {/each}
          </ul>
        {:else}
          <p class="text-xs text-surface-700-300">
            {#if digestPreview.filter_preset_name}
              No unread recommendations currently match {digestPreview.filter_preset_name} at your saved minimum score.
            {:else}
              No unread recommendations currently clear your saved minimum score.
            {/if}
          </p>
        {/if}
        {#if digestPreview.include_deadlines}
          <div
            data-digest-preview-deadlines
            class="border-t border-surface-300-700/40 pt-3"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Upcoming deadlines (next {digestPreview.deadline_lookahead_days} {digestPreview.deadline_lookahead_days === 1 ? "day" : "days"})
            </p>
            {#if digestPreview.upcoming_deadlines.length > 0}
              <ul class="mt-2 space-y-2">
                {#each digestPreview.upcoming_deadlines as deadline (`${deadline.kind}-${deadline.id}-${deadline.date}`)}
                  <li class="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-surface-800-200">
                    <span class="min-w-0 break-words">
                      {#if deadline.overdue}
                        <span class="badge badge-sm mr-1.5 preset-tonal-warning font-semibold">Overdue</span>
                      {/if}
                      <strong class="font-medium text-surface-950-50">{deadline.title}</strong>{#if deadline.author}{" — "}{deadline.author}{/if}
                    </span>
                    <span class="min-w-0 break-words text-xs text-surface-700-300 tabular-nums">
                      {digestDeadlineKindLabel(deadline)} · {deadline.date}{#if deadline.counterparty}{` · ${deadline.counterparty}`}{/if}
                    </span>
                  </li>
                {/each}
              </ul>
            {:else}
              <p class="mt-1 text-xs text-surface-700-300">
                No loan due dates, hold expirations, or snoozed books due in the next {digestPreview.deadline_lookahead_days} {digestPreview.deadline_lookahead_days === 1 ? "day" : "days"}.
              </p>
            {/if}
          </div>
        {/if}
        {#if digestPreview.include_reading_anniversaries}
          <div
            data-digest-preview-anniversaries
            class="border-t border-surface-300-700/40 pt-3"
          >
            <p class="text-xs font-medium text-surface-700-300">
              On this week in your reading history
            </p>
            {#if digestPreview.reading_anniversaries.length > 0}
              <ul class="mt-2 space-y-2">
                {#each digestPreview.reading_anniversaries as anniversary (`${anniversary.read_id}-${anniversary.completion_id}-${anniversary.read_at}`)}
                  <li class="min-w-0 space-y-1 text-surface-800-200">
                    <div class="flex min-w-0 flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                      <span class="min-w-0 break-words">
                        <strong class="font-medium text-surface-950-50">{anniversary.title}</strong>{#if anniversary.author}{" — "}{anniversary.author}{/if}
                      </span>
                      <span class="shrink-0 text-xs text-surface-700-300 tabular-nums">
                        {anniversary.years_ago} {anniversary.years_ago === 1 ? "year" : "years"} ago{#if anniversary.rating !== null}{` · ${anniversary.rating}/5`}{/if}
                      </span>
                    </div>
                    {#if anniversary.review_excerpt}
                      <p class="text-xs leading-5 text-surface-700-300 break-words">
                        “{anniversary.review_excerpt}”
                      </p>
                    {/if}
                  </li>
                {/each}
              </ul>
            {:else}
              <p class="mt-1 text-xs text-surface-700-300">
                No prior-year completions match this week — this section will be omitted from the digest.
              </p>
            {/if}
          </div>
        {/if}
        {#if digestPreview.include_quote_resurface}
          <div
            data-digest-preview-quote
            class="border-t border-surface-300-700/40 pt-3"
          >
            <p class="text-xs font-medium text-surface-700-300">
              From your saved quotes
            </p>
            {#if digestPreview.resurfaced_quote}
              {const previewQuote = $derived(digestPreview.resurfaced_quote)}
              {const previewQuoteLocation = $derived(formatQuoteLocationBadge(
                previewQuote.location_type,
                previewQuote.location_value,
              ))}
              <blockquote class="mt-1.5 border-l-2 border-primary-500/60 pl-2.5 text-sm leading-5 text-surface-950-50 break-words">
                “{previewQuote.quote_text}”
              </blockquote>
              <div class="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                <span class="font-medium text-surface-900-100">{previewQuote.book_title}</span>
                {#if previewQuote.book_author}
                  <span aria-hidden="true">·</span>
                  <span>{previewQuote.book_author}</span>
                {/if}
                {#if previewQuoteLocation}
                  <span class="badge badge-sm rounded-full preset-tonal-secondary tabular-nums">
                    {previewQuoteLocation}
                  </span>
                {/if}
              </div>
              {#if previewQuote.note}
                <p class="mt-1 text-xs text-surface-700-300 break-words">
                  {previewQuote.note}
                </p>
              {/if}
            {:else}
              <p class="mt-1 text-xs text-surface-700-300">
                No saved quotes yet. Add quotes in Reading History to include one in your weekly digest.
              </p>
            {/if}
          </div>
        {/if}
      </div>
    {/if}
    <StatusRegion
      message={digestDeliveryStatusMessage}
      immediate
      paused={activeView !== "settings"}
    />
    {#if channelDigestDeliveries.length > 0}
      <div class="mt-4 space-y-2">
        {#each channelDigestDeliveries as delivery (delivery.channel)}
          {const channelLabel = $derived(delivery.channel === "discord" ? "Discord" : delivery.channel === "webhook" ? "Webhook" : "Email")}
          <div class={`flex min-w-0 flex-wrap items-center gap-3 border-l-2 p-3 text-sm ${delivery.status === "failed" ? "border-error-500 preset-tonal-error" : delivery.status === "sent" ? "border-success-500 preset-tonal-success" : "border-secondary-500 preset-tonal-secondary"}`}>
            {#if delivery.status === "sent"}<Check size={16} class="shrink-0" />{:else if delivery.status === "failed"}<TriangleAlert size={16} class="shrink-0" />{:else}<Clock size={16} class="shrink-0" aria-hidden="true" />{/if}
            <span class="min-w-0 flex-1 break-words">{channelLabel} weekly delivery{#if delivery.period_key}{` (${delivery.period_key})`}{/if}: <strong>{delivery.status}</strong>{#if delivery.sent_at}{` · ${formatDeliveryDate(delivery.sent_at)}`}{:else if delivery.updated_at}{` · ${formatDeliveryDate(delivery.updated_at)}`}{/if}{#if delivery.error}<span class="mt-1 block text-xs">{delivery.error}</span>{/if}</span>
            {#if delivery.status === "failed"}<form method="POST" action="?/retryDigest" aria-labelledby={`settings-digest-retry-${delivery.channel}-button`} {@attach enhance(setPending(`digest-retry-${delivery.channel}`))}>
              <ProfileField profileId={data.user?.profile_id} view={activeView} /><input type="hidden" name="id" value={delivery.id} /><button id={`settings-digest-retry-${delivery.channel}-button`} class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary" type="submit" aria-label={`Retry ${delivery.channel} delivery`} aria-disabled={isPending(`digest-retry-${delivery.channel}`)} aria-busy={isPending(`digest-retry-${delivery.channel}`)}><RefreshCw size={14} class={isPending(`digest-retry-${delivery.channel}`) ? "animate-spin" : ""} /> Retry</button></form>{/if}
          </div>
        {/each}
      </div>
    {/if}
    {#if sentDigestEditionList.length > 0}
      <div class="mt-4 min-w-0 space-y-2 p-4 text-sm rounded-container bg-surface-500/10">
        <p class="text-xs font-semibold tracking-wider text-surface-700-300 uppercase">Sent weekly editions</p>
        <ul class="space-y-2">
          {#each sentDigestEditionList as edition (edition.period_key)}
            <li class="flex min-w-0 flex-wrap items-center justify-between gap-2 text-surface-800-200">
              <span class="min-w-0 flex-1 break-words">
                <strong class="font-medium text-surface-950-50">{edition.period_key}</strong>{#if edition.channels.length > 0}{` · ${edition.channels.map((channel) => (channel === "discord" ? "Discord" : channel === "webhook" ? "Webhook" : "Email")).join(", ")}`}{/if}{#if edition.sent_at}{` · ${formatDeliveryDate(edition.sent_at)}`}{/if}
              </span>
              <a
                href={edition.href}
                aria-label={`Open digest ${edition.period_key}`}
                class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
              >
                <Compass size={14} /> Open digest
              </a>
            </li>
          {/each}
        </ul>
      </div>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "library"}
    aria-label="Recent reads"
    in:fly={{
      y: 12,
      duration: motionDuration(300),
      delay: motionDelay(5),
    }}
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <div class="mb-5 flex flex-wrap items-center gap-3">
      <span
        class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
        ><BookOpen size={19} /></span
      >
      <h2 class="text-reflow flex-1 text-lg font-semibold text-surface-950-50">Recent reads</h2>
      <button id="recent-reads-view-history" type="button" class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary" onclick={() => go("decisions", "read")}>View full history <ArrowRight size={14} /></button>
    </div>
    {#if !historyHydrated && !restoreFenced}
      {#if historyHydrationError}
        <div class="flex min-h-28 flex-col items-center justify-center gap-3 preset-tonal-surface p-6 text-center">
          <InlineAlert message={historyHydrationError} size="sm" />
          <button
            type="button"
            data-slice-retry="settings"
            class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
            onclick={() => onRetryHistoryHydration?.()}
          ><RefreshCw size={14} /> Try again</button>
        </div>
      {:else}
        <div
          class="flex min-h-28 items-center justify-center gap-3 preset-tonal-surface p-6 text-sm text-surface-700-300"
          aria-busy="true"
        >
          <RefreshCw size={17} class="animate-spin" />Loading recent reads…
        </div>
      {/if}
    {:else if recentReads.length}
      {#if removeReadChunkError}
        <div
          data-remove-read-chunk-error
          class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-container bg-surface-500/10 p-3"
        >
          <InlineAlert message={removeReadChunkError} size="sm" class="flex-1" />
          <button
            type="button"
            data-remove-read-chunk-retry
            class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-filled-primary-500"
            aria-disabled={removeReadChunkLoadingId !== null}
            aria-busy={removeReadChunkLoadingId !== null}
            onclick={() => {
              if (removeReadChunkLoadingId !== null) return;
              retryRemoveRead();
            }}
          >
            <RefreshCw
              size={14}
              class={removeReadChunkLoadingId !== null ? "animate-spin" : ""}
            /> Try again
          </button>
        </div>
      {/if}
      <div
        class="grid min-w-0 gap-2 sm:grid-cols-2 lg:grid-cols-3"
      >
        {#each recentReads as item (item.id)}{const contributors = $derived(formatReadContributors(item.author, item.additional_authors))}<div
            in:fly={{
              y: 8,
              duration: motionDuration(220),
              delay: motionDelay(item.id % 6, 20),
            }}
            out:fade={{ duration: motionDuration(100) }}
            class="flex min-h-16 min-w-0 flex-wrap items-center gap-3 preset-tonal-surface p-3"
          >
            <BookOpen size={15} class="shrink-0 text-primary-500" />
            <div class="min-w-0 flex-1 basis-[8rem]">
              <span
                class="text-reflow block text-sm font-medium text-surface-950-50"
                >{item.title}</span
              ><small
                class="text-reflow mt-0.5 block text-xs text-surface-700-300"
                >{contributors}</small
              >
            </div>
            {#if item.rating !== null && item.rating > 0}<StarRatingBadge
                rating={item.rating}
                class="shrink-0 text-xs font-semibold text-primary-700-300"
              />{/if}
            <div class="flex min-w-0 basis-full flex-wrap items-center justify-between gap-2">
              <StarRating
                value={item.rating}
                label={`Rating for ${item.title}`}
                busy={pendingRatingIds.has(item.id)}
                groupKey={`recent-${item.id}`}
                onchange={(nextRating, trigger, clearedViaButton) =>
                  void ratingSession.controller.update(item, nextRating, "recent", trigger, clearedViaButton)}
              />
              {#if onRequestRemoveRead}
                <button
                  type="button"
                  data-remove-read-trigger={`recent-${item.id}`}
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-error"
                  aria-label={`Remove from read: ${item.title} by ${contributors}`}
                  aria-disabled={removeReadChunkLoadingId === item.id}
                  aria-busy={removeReadChunkLoadingId === item.id}
                  onclick={(event) => {
                    if (removeReadChunkLoadingId === item.id) return;
                    requestRemoveRead({
                      item: {
                        id: item.id,
                        title: item.title,
                        author: contributors,
                        source: "source" in item && typeof item.source === "string" ? item.source : undefined,
                      },
                      listIds: recentReads.map((entry) => entry.id),
                      opener: event.currentTarget,
                    });
                  }}
                >
                  {#if removeReadChunkLoadingId === item.id}
                    <RefreshCw size={13} class="animate-spin" /> Loading…
                  {:else}
                    <Trash size={13} /> Remove from read
                  {/if}
                </button>
              {/if}
            </div>
          </div>{/each}
      </div>{:else}<p
        in:fade={{ duration: motionDuration(220) }}
        class="text-sm text-surface-700-300"
      >
        Import a Goodreads history to start tuning your
        recommendations.
      </p>{/if}
  </section>
  <CustomFieldsManager
    hidden={visibleTab !== "library"}
    paused={activeView !== "settings"}
    {profileHeaders}
    onDefinitionsChange={onCustomFieldDefinitionsChange}
  />
  <section
    hidden={visibleTab !== "library"}
    id="personal-tags-settings"
    tabindex="-1"
    aria-labelledby="settings-personal-tags-heading"
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <div class="mb-4 flex items-start gap-3">
      <span
        class="grid size-10 shrink-0 place-items-center rounded-container bg-surface-500/10 text-surface-700-300"
        aria-hidden="true"
      >
        <Tag size={19} />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2
            id="settings-personal-tags-heading"
            class="text-lg font-semibold text-surface-950-50"
          >
            Personal tags
          </h2>
          {#if personalTagsState === "ready"}
            <span
              class="badge preset-tonal-surface font-mono tabular-nums"
              data-personal-tags-count
            >
              {personalTags.length === 1
                ? "1 tag"
                : `${personalTags.length} tags`}
            </span>
          {/if}
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Rename, merge, or delete personal tags across your reading history,
          shortlist, and saved views.
        </p>
      </div>
    </div>

    <StatusRegion
      message={personalTagsStatus}
      class="sr-only"
    />

    {#if personalTagsState === "loading" && personalTags.length === 0}
      <p class="text-sm text-surface-700-300" data-personal-tags-loading>
        Loading personal tags…
      </p>
    {:else if personalTagsState === "error"}
      <div class="space-y-3" data-personal-tags-error>
        <InlineAlert message={personalTagsError} />
        <button
          type="button"
          class="btn btn-sm min-h-9 preset-tonal-surface"
          onclick={() => void loadPersonalTags({ force: true })}
        >
          <RefreshCw size={14} aria-hidden="true" /> Try again
        </button>
      </div>
    {:else if personalTags.length === 0}
      <p class="text-sm text-surface-700-300" data-personal-tags-empty>
        No personal tags yet. Import a CSV shelf or add tags to any book in your
        reading history or shortlist.
      </p>
    {:else}
      <div class="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center">
        <div class="relative min-w-0 flex-1">
          <label for="settings-personal-tags-filter" class="sr-only">
            Filter personal tags
          </label>
          <Search
            size={16}
            class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-surface-700-300"
            aria-hidden="true"
          />
          <input
            id="settings-personal-tags-filter"
            type="search"
            bind:value={personalTagFilterQuery}
            placeholder="Filter tags..."
            class="input min-h-10 w-full pl-9 pr-3 text-sm preset-tonal-surface"
          />
        </div>
        <div class="sm:w-48">
          <label for="settings-personal-tags-sort" class="sr-only">
            Sort personal tags
          </label>
          <select
            id="settings-personal-tags-sort"
            bind:value={personalTagSort}
            class="select min-h-10 w-full text-sm preset-tonal-surface"
          >
            <option value="most-books">Most books</option>
            <option value="alphabetical">Alphabetical (A–Z)</option>
            <option value="least-books">Least books</option>
          </select>
        </div>
      </div>

      {#if filteredPersonalTags.length === 0}
        <p class="text-sm text-surface-700-300" data-personal-tags-no-matches>
          No tags match "{personalTagFilterQuery.trim()}".
        </p>
      {:else}
        <ul
          class="divide-y divide-surface-300-700/50 overflow-hidden rounded-container bg-surface-500/10"
          aria-label="Personal tags"
          data-personal-tags-list
        >
          {#each filteredPersonalTags as entry (entry.tag.toLowerCase())}
            {const entryKey = $derived(entry.tag.toLowerCase())}
            {const isEditing = $derived(editingTagKey === entryKey)}
            {const isDeleting = $derived(deletingTagKey === entryKey)}
            {#if isEditing}
              {const mergeTarget = $derived(findMergeTarget(entry.tag, renameTagDraft))}
              <li
                class="border-l-2 border-primary-500 bg-surface-100-900/70 px-4 py-3.5"
                data-personal-tag-row={entry.tag}
                data-editing="true"
              >
                <form
                  onsubmit={(event) => {
                    event.preventDefault();
                    void submitTagRename(entry);
                  }}
                >
                  <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                    <div class="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
                      <span
                        class="inline-flex max-w-full items-center rounded-full bg-surface-500/10 px-2.5 py-1 font-mono text-xs text-surface-700-300 line-through"
                      >
                        {entry.tag}
                      </span>
                      <ArrowRight
                        size={15}
                        class="shrink-0 text-surface-700-300"
                        aria-hidden="true"
                      />
                      <div class="min-w-0 flex-1 sm:max-w-xs">
                        <label
                          for="personal-tag-rename-input"
                          class="sr-only"
                        >
                          New tag name
                        </label>
                        <input
                          id="personal-tag-rename-input"
                          type="text"
                          maxlength={MAX_PERSONAL_TAG_LENGTH}
                          bind:value={renameTagDraft}
                          oninput={() => {
                            if (renameTagError) renameTagError = "";
                          }}
                          onkeydown={(event) => {
                            if (event.key === "Escape") {
                              event.preventDefault();
                              cancelTagEditor(entry.tag, "rename");
                            }
                          }}
                          class="input min-h-9 w-full border-primary-500 bg-surface-50-950 px-3 py-1.5 font-mono text-xs text-surface-950-50"
                        />
                      </div>
                    </div>
                    <div class="flex shrink-0 items-center gap-2">
                      <button
                        type="submit"
                        data-pending-trigger
                        data-submit-rename-tag={entry.tag}
                        class="btn btn-sm focus-ring min-h-9 preset-filled-primary-500"
                        disabled={restoreFenced}
                        aria-disabled={personalTagMutating}
                        aria-busy={personalTagMutating}
                      >
                        {#if personalTagMutating}
                          <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                        {/if}
                        {mergeTarget ? "Merge tags" : "Save"}
                      </button>
                      <button
                        type="button"
                        data-cancel-rename-tag={entry.tag}
                        class="btn btn-sm focus-ring min-h-9 preset-tonal-surface"
                        onclick={() => cancelTagEditor(entry.tag, "rename")}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                  {#if mergeTarget}
                    <div
                      class="mt-3 flex items-start gap-2 rounded-container preset-tonal-warning px-3.5 py-2.5 text-xs leading-5"
                      data-tag-merge-notice
                    >
                      <TriangleAlert
                        size={16}
                        class="mt-0.5 shrink-0"
                        aria-hidden="true"
                      />
                      <p class="text-reflow">
                        Matches existing tag
                        <span class="font-mono font-semibold">{mergeTarget.tag}</span>.
                        Saving will merge {formatTagImpactList(entry)} into
                        <span class="font-mono font-semibold">{mergeTarget.tag}</span>.
                      </p>
                    </div>
                  {/if}
                  {#if renameTagError}
                    <div class="mt-2.5">
                      <InlineAlert message={renameTagError} />
                    </div>
                  {/if}
                </form>
              </li>
            {:else if isDeleting}
              <li
                class="border-l-2 border-error-500 bg-error-500/5 px-4 py-3.5"
                data-personal-tag-row={entry.tag}
                data-deleting="true"
              >
                <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <div class="min-w-0 flex-1 space-y-1">
                    <p class="text-reflow text-sm font-medium text-surface-950-50">
                      Delete <span class="font-mono">{entry.tag}</span>?
                    </p>
                    <p class="text-reflow text-xs leading-5 text-surface-700-300" data-tag-delete-impact>
                      This will remove <span class="font-mono font-medium">{entry.tag}</span> from
                      {formatTagImpactList(entry)}{#if entry.preset_count > 0 || entry.smart_list_count > 0}
                        {" "}(affected {#if entry.preset_count > 0}saved views{/if}{#if entry.preset_count > 0 && entry.smart_list_count > 0} and {/if}{#if entry.smart_list_count > 0}smart lists{/if} will stay saved with this tag filter cleared){/if}.
                    </p>
                  </div>
                  <div class="flex shrink-0 items-center gap-2">
                    <button
                      type="button"
                      data-pending-trigger
                      data-confirm-delete-tag={entry.tag}
                      class="btn btn-sm focus-ring min-h-9 preset-filled-error-500"
                      disabled={restoreFenced}
                      aria-disabled={personalTagMutating}
                      aria-busy={personalTagMutating}
                      onclick={() => void submitTagDelete(entry)}
                    >
                      {#if personalTagMutating}
                        <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                      {/if}
                      Delete tag
                    </button>
                    <button
                      type="button"
                      data-cancel-delete-tag={entry.tag}
                      class="btn btn-sm focus-ring min-h-9 preset-tonal-surface"
                      onclick={() => cancelTagEditor(entry.tag, "delete")}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
                {#if deleteTagError}
                  <div class="mt-2.5">
                    <InlineAlert message={deleteTagError} />
                  </div>
                {/if}
              </li>
            {:else}
              <li
                class="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-surface-100-900/50"
                data-personal-tag-row={entry.tag}
              >
                <div class="flex min-w-0 flex-wrap items-center gap-3">
                  <span
                    class="inline-flex max-w-full items-center rounded-full bg-surface-500/10 px-2.5 py-1 font-mono text-xs font-medium text-surface-950-50 text-reflow"
                  >
                    {entry.tag}
                  </span>
                  <span class="text-xs text-surface-700-300 tabular-nums">
                    {formatTagUsageCounts(entry)}
                  </span>
                </div>
                <div class="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    data-pending-trigger
                    data-rename-tag={entry.tag}
                    class="btn btn-sm focus-ring min-h-9 preset-tonal-surface"
                    aria-label={`Rename ${entry.tag}`}
                    disabled={restoreFenced}
                    aria-disabled={personalTagMutating}
                    onclick={() => void startTagRename(entry)}
                  >
                    Rename
                  </button>
                  <button
                    type="button"
                    data-pending-trigger
                    data-delete-tag={entry.tag}
                    class="btn btn-sm focus-ring min-h-9 text-error-700-300 hover:preset-tonal-error"
                    aria-label={`Delete ${entry.tag}`}
                    disabled={restoreFenced}
                    aria-disabled={personalTagMutating}
                    onclick={() => void startTagDelete(entry)}
                  >
                    Delete
                  </button>
                </div>
              </li>
            {/if}
          {/each}
        </ul>
      {/if}
    {/if}
  </section>
  <section
    hidden={visibleTab !== "library"}
    id="metadata-taxonomy-settings"
    tabindex="-1"
    aria-labelledby="settings-metadata-taxonomy-heading"
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <div class="mb-4 flex items-start gap-3">
      <span
        class="grid size-10 shrink-0 place-items-center rounded-container bg-surface-500/10 text-surface-700-300"
        aria-hidden="true"
      >
        <Library size={19} />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2
            id="settings-metadata-taxonomy-heading"
            class="text-lg font-semibold text-surface-950-50"
          >
            Metadata taxonomy
          </h2>
          {#if taxonomyState === "ready"}
            <span
              class="badge preset-tonal-surface font-mono tabular-nums"
              data-taxonomy-count
            >
              {taxonomyEntries.length === 1
                ? `1 ${activeTaxonomyCategory.singularLabel.toLowerCase()}`
                : `${taxonomyEntries.length} ${activeTaxonomyCategory.pluralLabel}`}
            </span>
          {/if}
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          {activeTaxonomyCategory.description}
        </p>
      </div>
    </div>

    <div
      class="mb-4 flex flex-wrap gap-2"
      data-taxonomy-category-switcher
    >
      {#each METADATA_TAXONOMY_CATEGORIES as category (category.field)}
        <button
          type="button"
          data-taxonomy-category={category.field}
          aria-pressed={taxonomyCategory === category.field}
          class={`btn btn-sm btn-reflow focus-ring min-h-10 ${
            taxonomyCategory === category.field
              ? "preset-filled-primary-500"
              : "preset-tonal-surface"
          }`}
          onclick={() => selectTaxonomyCategory(category.field)}
        >
          {category.label}
        </button>
      {/each}
    </div>

    <StatusRegion message={taxonomyStatus} class="sr-only" />

    {#if taxonomyStatus}
      <div
        class="mb-4 flex items-center justify-between gap-3 rounded-container preset-tonal-success px-3.5 py-2.5 text-xs leading-5"
        data-taxonomy-status-summary
      >
        <div class="flex min-w-0 items-center gap-2">
          <Check size={15} class="shrink-0" aria-hidden="true" />
          <p class="text-reflow">{taxonomyStatus}</p>
        </div>
        <button
          type="button"
          class="btn btn-xs focus-ring min-h-9 shrink-0 preset-tonal-surface"
          aria-label="Dismiss taxonomy status message"
          onclick={() => (taxonomyStatus = "")}
        >
          <X size={14} aria-hidden="true" />
        </button>
      </div>
    {/if}

    {#if taxonomyState === "loading" && taxonomyEntries.length === 0}
      <p class="text-sm text-surface-700-300" data-taxonomy-loading>
        Loading {activeTaxonomyCategory.pluralLabel}…
      </p>
    {:else if taxonomyState === "error"}
      <div class="space-y-3" data-taxonomy-error>
        <InlineAlert message={taxonomyError} />
        <button
          type="button"
          class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
          onclick={() =>
            void loadMetadataTaxonomy(taxonomyCategory, { force: true })}
        >
          <RefreshCw size={14} aria-hidden="true" /> Try again
        </button>
      </div>
    {:else if taxonomyEntries.length === 0}
      <p class="text-sm text-surface-700-300" data-taxonomy-empty>
        {activeTaxonomyCategory.emptyHint}
      </p>
    {:else}
      <div class="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center">
        <div class="relative min-w-0 flex-1">
          <label for="settings-metadata-taxonomy-filter" class="sr-only">
            Filter {activeTaxonomyCategory.pluralLabel}
          </label>
          <Search
            size={16}
            class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-surface-700-300"
            aria-hidden="true"
          />
          <input
            id="settings-metadata-taxonomy-filter"
            type="search"
            bind:value={taxonomyFilterQuery}
            placeholder={`Filter ${activeTaxonomyCategory.pluralLabel}...`}
            class="input min-h-10 w-full pl-9 pr-3 text-sm preset-tonal-surface"
          />
        </div>
        <div class="sm:w-48">
          <label for="settings-metadata-taxonomy-sort" class="sr-only">
            Sort {activeTaxonomyCategory.pluralLabel}
          </label>
          <select
            id="settings-metadata-taxonomy-sort"
            bind:value={taxonomySort}
            class="select min-h-10 w-full text-sm preset-tonal-surface"
          >
            <option value="most-books">Most books</option>
            <option value="alphabetical">Alphabetical (A–Z)</option>
            <option value="least-books">Least books</option>
          </select>
        </div>
      </div>

      {#if filteredTaxonomyEntries.length === 0}
        <p class="text-sm text-surface-700-300" data-taxonomy-no-matches>
          No {activeTaxonomyCategory.pluralLabel} match "{taxonomyFilterQuery.trim()}".
        </p>
      {:else}
        <ul
          class="divide-y divide-surface-300-700/50 overflow-hidden rounded-container bg-surface-500/10"
          aria-label={`Metadata taxonomy ${activeTaxonomyCategory.pluralLabel}`}
          data-taxonomy-list
        >
          {#each filteredTaxonomyEntries as entry (entry.value.toLowerCase())}
            {const entryKey = $derived(entry.value.toLowerCase())}
            {const isEditing = $derived(editingTaxonomyKey === entryKey)}
            {#if isEditing}
              {const mergeTarget = $derived(
                findTaxonomyMergeTarget(
                  taxonomyEntries,
                  taxonomyCategory,
                  entry.value,
                  renameTaxonomyDraft,
                ),
              )}
              <li
                class="border-l-2 border-primary-500 bg-surface-100-900/70 px-4 py-3.5"
                data-taxonomy-row={entry.value}
                data-editing="true"
              >
                <form
                  onsubmit={(event) => {
                    event.preventDefault();
                    void submitTaxonomyRename(entry);
                  }}
                >
                  <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                    <div class="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
                      <span
                        class="inline-flex max-w-full items-center rounded-full bg-surface-500/10 px-2.5 py-1 font-mono text-xs text-surface-700-300 line-through"
                      >
                        {entry.value}
                      </span>
                      <ArrowRight
                        size={15}
                        class="shrink-0 text-surface-700-300"
                        aria-hidden="true"
                      />
                      <div class="min-w-0 flex-1 sm:max-w-xs">
                        <label
                          for="metadata-taxonomy-rename-input"
                          class="sr-only"
                        >
                          New {activeTaxonomyCategory.singularLabel.toLowerCase()} name
                        </label>
                        <input
                          id="metadata-taxonomy-rename-input"
                          type="text"
                          maxlength={activeTaxonomyCategory.maxLength}
                          bind:value={renameTaxonomyDraft}
                          oninput={() => {
                            if (renameTaxonomyError) renameTaxonomyError = "";
                          }}
                          onkeydown={(event) => {
                            if (event.key === "Escape") {
                              event.preventDefault();
                              cancelTaxonomyEditor(entry.value);
                            }
                          }}
                          class="input min-h-9 w-full border-primary-500 bg-surface-50-950 px-3 py-1.5 font-mono text-xs text-surface-950-50"
                        />
                      </div>
                    </div>
                    <div class="flex shrink-0 items-center gap-2">
                      <button
                        type="submit"
                        data-pending-trigger
                        data-submit-rename-taxonomy={entry.value}
                        class="btn btn-sm btn-reflow focus-ring min-h-9 preset-filled-primary-500"
                        disabled={restoreFenced}
                        aria-disabled={taxonomyMutating}
                        aria-busy={taxonomyMutating}
                      >
                        {#if taxonomyMutating}
                          <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                        {/if}
                        {mergeTarget ? "Merge values" : "Save"}
                      </button>
                      <button
                        type="button"
                        data-cancel-rename-taxonomy={entry.value}
                        class="btn btn-sm btn-reflow focus-ring min-h-9 preset-tonal-surface"
                        onclick={() => cancelTaxonomyEditor(entry.value)}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                  {#if mergeTarget}
                    <div
                      class="mt-3 flex items-start gap-2 rounded-container preset-tonal-warning px-3.5 py-2.5 text-xs leading-5"
                      data-taxonomy-merge-notice
                    >
                      <TriangleAlert
                        size={16}
                        class="mt-0.5 shrink-0"
                        aria-hidden="true"
                      />
                      <p class="text-reflow">
                        Matches existing {activeTaxonomyCategory.singularLabel.toLowerCase()}
                        <span class="font-mono font-semibold">{mergeTarget.value}</span>.
                        Saving will merge {formatTaxonomyImpactList(entry)} into
                        <span class="font-mono font-semibold">{mergeTarget.value}</span>{#if entry.entity_note_count > 0 || entry.held_series_count > 0}
                          {" "}(existing notes and held series data will be preserved){/if}.
                      </p>
                    </div>
                  {/if}
                  {#if renameTaxonomyError}
                    <div class="mt-2.5">
                      <InlineAlert message={renameTaxonomyError} />
                    </div>
                  {/if}
                </form>
              </li>
            {:else}
              <li
                class="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-surface-100-900/50"
                data-taxonomy-row={entry.value}
              >
                <div class="flex min-w-0 flex-wrap items-center gap-3">
                  <span
                    class="inline-flex max-w-full items-center rounded-full bg-surface-500/10 px-2.5 py-1 font-mono text-xs font-medium text-surface-950-50 text-reflow"
                  >
                    {entry.value}
                  </span>
                  <span class="text-xs text-surface-700-300 tabular-nums">
                    {formatTaxonomyUsageCounts(entry)}
                  </span>
                </div>
                <div class="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    data-pending-trigger
                    data-rename-taxonomy-value={entry.value}
                    class="btn btn-sm btn-reflow focus-ring min-h-9 preset-tonal-surface"
                    aria-label={`Rename ${activeTaxonomyCategory.singularLabel.toLowerCase()} ${entry.value}`}
                    disabled={restoreFenced}
                    aria-disabled={taxonomyMutating}
                    onclick={() => void startTaxonomyRename(entry)}
                  >
                    Rename
                  </button>
                </div>
              </li>
            {/if}
          {/each}
        </ul>
      {/if}
    {/if}
  </section>
  <section
    hidden={visibleTab !== "preferences"}
    id="snooze-settings"
    aria-labelledby="settings-snooze-heading"
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <form
      method="POST"
      action="?/setSnoozeLength"
      aria-label="Set snooze length"
      class="flex flex-wrap items-center gap-3"
      {@attach enhance(setPending("snooze-length"))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary" aria-hidden="true">
        <AlarmClock size={19} />
      </span>
      <div class="min-w-0 flex-1 basis-60">
        <h2 id="settings-snooze-heading" class="text-lg font-semibold text-surface-950-50">Snooze length</h2>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          How long a snoozed book stays away. You can change one book's date in History, under Waiting.
        </p>
      </div>
      <div class="flex flex-wrap gap-2" role="group" aria-labelledby="settings-snooze-heading">
        {#each SNOOZE_MONTHS_CHOICES as months (months)}
          <button
            type="submit"
            name="months"
            value={months}
            aria-pressed={snoozeMonths === months}
            aria-disabled={isPending("snooze-length")}
            disabled={restoreFenced}
            class={`btn btn-sm min-h-10 ${snoozeMonths === months ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
          >{snoozeLengthLabel(months)}</button>
        {/each}
      </div>
    </form>
  </section>
  <section
    hidden={visibleTab !== "preferences"}
    id="followed-authors-settings"
    aria-labelledby="settings-followed-authors-heading"
    tabindex="-1"
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-4 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary" aria-hidden="true">
        <UserCheck size={19} />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2 id="settings-followed-authors-heading" class="text-lg font-semibold text-surface-950-50">
            Followed authors
          </h2>
          <span class={`badge ${followedAuthors.length > 0 ? "preset-tonal-primary" : "preset-tonal-surface"}`}>
            {followedAuthors.length > 0 ? `${followedAuthors.length} followed` : "None followed"}
          </span>
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Filter Discover, Shortlist, saved views, and weekly digests to books by authors you follow. Following a muted author unmutes them automatically.
        </p>
      </div>
    </div>
    {#if followedAuthors.length > 0}
      <ul class="flex flex-wrap gap-2" aria-label="Followed authors" data-followed-authors-list>
        {#each followedAuthors as author (author.key)}
          <li class="inline-flex max-w-full items-center gap-1 rounded-full bg-surface-500/10 pl-3 pr-1 py-1 text-sm text-surface-950-50">
            <span class="text-reflow">{author.name}</span>
            <form
              method="POST"
              action="?/unfollowAuthor"
              class="inline-flex"
              {@attach enhance(setPending(`unfollow-author-${author.key}`))}
            >
              <ProfileField profileId={data.user?.profile_id} view={activeView} />
              <input type="hidden" name="key" value={author.key} />
              <input type="hidden" name="name" value={author.name} />
              <button
                type="submit"
                data-unfollow-author={author.key}
                class="btn-icon btn-icon-sm focus-ring min-h-8 min-w-8 rounded-full preset-tonal-surface hover:preset-tonal-error"
                aria-label={`Unfollow ${author.name}`}
                aria-disabled={restoreFenced || isPending(`unfollow-author-${author.key}`) || undefined}
                aria-busy={isPending(`unfollow-author-${author.key}`)}
              >
                {#if isPending(`unfollow-author-${author.key}`)}
                  <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                {:else}
                  <X size={14} aria-hidden="true" />
                {/if}
              </button>
            </form>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-sm text-surface-700-300" data-followed-authors-empty>
        No authors followed yet. Open <strong>More options</strong> on any Discover book card or click <strong>Follow</strong> next to a Top author in Reading History.
      </p>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "preferences"}
    id="muted-authors-settings"
    aria-labelledby="settings-muted-authors-heading"
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-4 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-error" aria-hidden="true">
        <VolumeX size={19} />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2 id="settings-muted-authors-heading" class="text-lg font-semibold text-surface-950-50">
            Muted authors
          </h2>
          <span class={`badge ${mutedAuthors.length > 0 ? "preset-tonal-warning" : "preset-tonal-surface"}`}>
            {mutedAuthors.length > 0 ? `${mutedAuthors.length} muted` : "None muted"}
          </span>
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Choose <strong>Hide</strong> to remove matching authors from Discover and weekly digests, or <strong>Label</strong> to keep them visible with a personal badge on Discover and Shortlist cards.
        </p>
      </div>
    </div>
    {#if mutedAuthors.length > 0}
      <ul class="space-y-2.5" aria-label="Muted authors" data-muted-authors-list>
        {#each mutedAuthors as author, authorIndex (author.key)}
          {const authorMode = $derived(getMuteRuleMode(author))}
          {const authorLabelDraft = $derived(getMuteRuleLabelDraft("author", author.key, author.label_text))}
          {const authorModePending = $derived(
            isPending(`mute-author-mode-${author.key}-hide`) ||
              isPending(`mute-author-mode-${author.key}-label`),
          )}
          <li
            class="rounded-container bg-surface-500/10 p-3 text-sm text-surface-950-50"
            data-muted-author-rule={author.key}
            data-rule-mode={authorMode}
          >
            <div class="flex flex-wrap items-center gap-2">
              <span class="min-w-0 flex-1 font-medium text-reflow">{author.name}</span>
              <div
                class="inline-flex items-center gap-1"
                role="group"
                aria-label={`Rule mode for ${author.name}`}
              >
                <form
                  method="POST"
                  action="?/muteAuthor"
                  class="inline-flex"
                  {@attach enhance(setPending(
                    `mute-author-mode-${author.key}-hide`,
                    onOptimisticMuteAuthor?.(author.name, undefined, { mode: "hide" }),
                  ))}
                >
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  <input type="hidden" name="author" value={author.name} />
                  <input type="hidden" name="mode" value="hide" />
                  <input type="hidden" name="intent" value="update" />
                  <button
                    type="submit"
                    data-mute-rule-mode="hide"
                    data-mute-author-mode={`${author.key}:hide`}
                    aria-pressed={authorMode === "hide"}
                    aria-label={`Hide books by ${author.name}`}
                    aria-busy={isPending(`mute-author-mode-${author.key}-hide`)}
                    disabled={restoreFenced || authorModePending}
                    class={`btn btn-sm min-h-8 px-2.5 text-xs ${
                      authorMode === "hide"
                        ? "preset-filled-warning-500"
                        : "preset-tonal-surface"
                    }`}
                  >
                    Hide
                  </button>
                </form>
                <form
                  method="POST"
                  action="?/muteAuthor"
                  class="inline-flex"
                  {@attach enhance(setPending(
                    `mute-author-mode-${author.key}-label`,
                    onOptimisticMuteAuthor?.(author.name, undefined, { mode: "label" }),
                  ))}
                >
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  <input type="hidden" name="author" value={author.name} />
                  <input type="hidden" name="mode" value="label" />
                  <input type="hidden" name="intent" value="update" />
                  <button
                    type="submit"
                    data-mute-rule-mode="label"
                    data-mute-author-mode={`${author.key}:label`}
                    aria-pressed={authorMode === "label"}
                    aria-label={`Label books by ${author.name}`}
                    aria-busy={isPending(`mute-author-mode-${author.key}-label`)}
                    disabled={restoreFenced || authorModePending}
                    class={`btn btn-sm min-h-8 px-2.5 text-xs ${
                      authorMode === "label"
                        ? "preset-filled-secondary-500"
                        : "preset-tonal-surface"
                    }`}
                  >
                    Label
                  </button>
                </form>
              </div>
              <form
                method="POST"
                action="?/unmuteAuthor"
                class="inline-flex"
                {@attach enhance(setPending(
                  `unmute-author-${author.key}`,
                  onOptimisticUnmuteAuthor?.(author.key),
                ))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="key" value={author.key} />
                <input type="hidden" name="name" value={author.name} />
                <button
                  type="submit"
                  data-unmute-author={author.key}
                  class="btn-icon btn-icon-sm focus-ring min-h-8 min-w-8 rounded-full preset-tonal-surface hover:preset-tonal-error"
                  aria-label={`Unmute ${author.name}`}
                  aria-busy={isPending(`unmute-author-${author.key}`)}
                  disabled={restoreFenced || isPending(`unmute-author-${author.key}`)}
                >
                  {#if isPending(`unmute-author-${author.key}`)}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <X size={14} aria-hidden="true" />
                  {/if}
                </button>
              </form>
            </div>
            {#if authorMode === "label"}
              <form
                method="POST"
                action="?/muteAuthor"
                class="mt-2.5 flex flex-wrap items-end gap-2 border-t border-surface-300-700/50 pt-2.5"
                {@attach enhance(setPending(
                  `mute-author-label-${author.key}`,
                  onOptimisticMuteAuthor?.(
                    author.name,
                    () => clearMuteRuleLabelDraft("author", author.key),
                    {
                      mode: "label",
                      label_text: normalizeMuteRuleLabelText(authorLabelDraft),
                    },
                  ),
                ))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="author" value={author.name} />
                <input type="hidden" name="mode" value="label" />
                <input type="hidden" name="intent" value="update" />
                <div class="min-w-0 flex-1">
                  <label
                    for={`settings-muted-author-label-${authorIndex}`}
                    class="mb-1 block text-xs font-medium text-surface-700-300"
                  >
                    Badge text for {author.name} (optional)
                  </label>
                  <input
                    id={`settings-muted-author-label-${authorIndex}`}
                    name="label_text"
                    type="text"
                    maxlength={MAX_MUTE_RULE_LABEL_TEXT_LENGTH}
                    value={authorLabelDraft}
                    oninput={(event) =>
                      setMuteRuleLabelDraft("author", author.key, event.currentTarget.value)}
                    placeholder={`Defaults to "${author.name}"`}
                    data-mute-rule-label-input={`author:${author.key}`}
                    disabled={restoreFenced || isPending(`mute-author-label-${author.key}`)}
                    class="input min-h-9 w-full text-xs preset-tonal-surface"
                  />
                </div>
                <button
                  type="submit"
                  data-mute-rule-label-save={`author:${author.key}`}
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                  aria-label={`Save badge text for ${author.name}`}
                  aria-busy={isPending(`mute-author-label-${author.key}`)}
                  disabled={restoreFenced || isPending(`mute-author-label-${author.key}`)}
                >
                  {#if isPending(`mute-author-label-${author.key}`)}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <Tag size={14} aria-hidden="true" />
                  {/if}
                  Save badge
                </button>
              </form>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-sm text-surface-700-300" data-muted-authors-empty>
        No authors muted yet. Open <strong>More options</strong> on any Discover book card to mute or label an author.
      </p>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "preferences"}
    id="muted-series-settings"
    aria-labelledby="settings-muted-series-heading"
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-4 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-error" aria-hidden="true">
        <VolumeX size={19} />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2 id="settings-muted-series-heading" class="text-lg font-semibold text-surface-950-50">
            Muted series
          </h2>
          <span class={`badge ${mutedSeries.length > 0 ? "preset-tonal-warning" : "preset-tonal-surface"}`}>
            {mutedSeries.length > 0 ? `${mutedSeries.length} muted` : "None muted"}
          </span>
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Choose <strong>Hide</strong> to remove matching series from Started series, Discover, and digests, or <strong>Label</strong> to keep them visible with a personal badge on Discover and Shortlist cards.
        </p>
      </div>
    </div>
    {#if mutedSeries.length > 0}
      <ul class="space-y-2.5" aria-label="Muted series" data-muted-series-list>
        {#each mutedSeries as series, seriesIndex (series.key)}
          {const seriesMode = $derived(getMuteRuleMode(series))}
          {const seriesLabelDraft = $derived(getMuteRuleLabelDraft("series", series.key, series.label_text))}
          {const seriesModePending = $derived(
            isPending(`mute-series-mode-${series.key}-hide`) ||
              isPending(`mute-series-mode-${series.key}-label`),
          )}
          <li
            class="rounded-container bg-surface-500/10 p-3 text-sm text-surface-950-50"
            data-muted-series-rule={series.key}
            data-rule-mode={seriesMode}
          >
            <div class="flex flex-wrap items-center gap-2">
              <span class="min-w-0 flex-1 font-medium text-reflow">{series.name}</span>
              <div
                class="inline-flex items-center gap-1"
                role="group"
                aria-label={`Rule mode for ${series.name}`}
              >
                <form
                  method="POST"
                  action="?/muteSeries"
                  class="inline-flex"
                  {@attach enhance(setPending(
                    `mute-series-mode-${series.key}-hide`,
                    onOptimisticMuteSeries?.(series.name, undefined, undefined, { mode: "hide" }),
                  ))}
                >
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  <input type="hidden" name="series" value={series.name} />
                  <input type="hidden" name="mode" value="hide" />
                  <input type="hidden" name="intent" value="update" />
                  <button
                    type="submit"
                    data-mute-rule-mode="hide"
                    data-mute-series-mode={`${series.key}:hide`}
                    aria-pressed={seriesMode === "hide"}
                    aria-label={`Hide books in ${series.name}`}
                    aria-busy={isPending(`mute-series-mode-${series.key}-hide`)}
                    disabled={restoreFenced || seriesModePending}
                    class={`btn btn-sm min-h-8 px-2.5 text-xs ${
                      seriesMode === "hide"
                        ? "preset-filled-warning-500"
                        : "preset-tonal-surface"
                    }`}
                  >
                    Hide
                  </button>
                </form>
                <form
                  method="POST"
                  action="?/muteSeries"
                  class="inline-flex"
                  {@attach enhance(setPending(
                    `mute-series-mode-${series.key}-label`,
                    onOptimisticMuteSeries?.(series.name, undefined, undefined, { mode: "label" }),
                  ))}
                >
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  <input type="hidden" name="series" value={series.name} />
                  <input type="hidden" name="mode" value="label" />
                  <input type="hidden" name="intent" value="update" />
                  <button
                    type="submit"
                    data-mute-rule-mode="label"
                    data-mute-series-mode={`${series.key}:label`}
                    aria-pressed={seriesMode === "label"}
                    aria-label={`Label books in ${series.name}`}
                    aria-busy={isPending(`mute-series-mode-${series.key}-label`)}
                    disabled={restoreFenced || seriesModePending}
                    class={`btn btn-sm min-h-8 px-2.5 text-xs ${
                      seriesMode === "label"
                        ? "preset-filled-secondary-500"
                        : "preset-tonal-surface"
                    }`}
                  >
                    Label
                  </button>
                </form>
              </div>
              <form
                method="POST"
                action="?/unmuteSeries"
                class="inline-flex"
                {@attach enhance(setPending(
                  `unmute-series-${series.key}`,
                  onOptimisticUnmuteSeries?.(series.key),
                ))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="key" value={series.key} />
                <input type="hidden" name="name" value={series.name} />
                <button
                  type="submit"
                  data-unmute-series={series.key}
                  class="btn-icon btn-icon-sm focus-ring min-h-8 min-w-8 rounded-full preset-tonal-surface hover:preset-tonal-error"
                  aria-label={`Unmute ${series.name}`}
                  aria-busy={isPending(`unmute-series-${series.key}`)}
                  disabled={restoreFenced || isPending(`unmute-series-${series.key}`)}
                >
                  {#if isPending(`unmute-series-${series.key}`)}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <X size={14} aria-hidden="true" />
                  {/if}
                </button>
              </form>
            </div>
            {#if seriesMode === "label"}
              <form
                method="POST"
                action="?/muteSeries"
                class="mt-2.5 flex flex-wrap items-end gap-2 border-t border-surface-300-700/50 pt-2.5"
                {@attach enhance(setPending(
                  `mute-series-label-${series.key}`,
                  onOptimisticMuteSeries?.(
                    series.name,
                    undefined,
                    () => clearMuteRuleLabelDraft("series", series.key),
                    {
                      mode: "label",
                      label_text: normalizeMuteRuleLabelText(seriesLabelDraft),
                    },
                  ),
                ))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="series" value={series.name} />
                <input type="hidden" name="mode" value="label" />
                <input type="hidden" name="intent" value="update" />
                <div class="min-w-0 flex-1">
                  <label
                    for={`settings-muted-series-label-${seriesIndex}`}
                    class="mb-1 block text-xs font-medium text-surface-700-300"
                  >
                    Badge text for {series.name} (optional)
                  </label>
                  <input
                    id={`settings-muted-series-label-${seriesIndex}`}
                    name="label_text"
                    type="text"
                    maxlength={MAX_MUTE_RULE_LABEL_TEXT_LENGTH}
                    value={seriesLabelDraft}
                    oninput={(event) =>
                      setMuteRuleLabelDraft("series", series.key, event.currentTarget.value)}
                    placeholder={`Defaults to "${series.name}"`}
                    data-mute-rule-label-input={`series:${series.key}`}
                    disabled={restoreFenced || isPending(`mute-series-label-${series.key}`)}
                    class="input min-h-9 w-full text-xs preset-tonal-surface"
                  />
                </div>
                <button
                  type="submit"
                  data-mute-rule-label-save={`series:${series.key}`}
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                  aria-label={`Save badge text for ${series.name}`}
                  aria-busy={isPending(`mute-series-label-${series.key}`)}
                  disabled={restoreFenced || isPending(`mute-series-label-${series.key}`)}
                >
                  {#if isPending(`mute-series-label-${series.key}`)}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <Tag size={14} aria-hidden="true" />
                  {/if}
                  Save badge
                </button>
              </form>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-sm text-surface-700-300" data-muted-series-empty>
        No series muted yet. Mute or label a series from <strong>Started series</strong> in Reading History or <strong>More options</strong> on a Discover book card.
      </p>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "preferences"}
    id="muted-genres-settings"
    aria-labelledby="settings-muted-genres-heading"
    tabindex="-1"
    class="card bg-surface-50-950/60 p-5 sm:p-6"
  >
    <div class="mb-4 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-error" aria-hidden="true">
        <VolumeX size={19} />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2 id="settings-muted-genres-heading" class="text-lg font-semibold text-surface-950-50">
            Muted genres
          </h2>
          <span class={`badge ${mutedGenres.length > 0 ? "preset-tonal-warning" : "preset-tonal-surface"}`}>
            {mutedGenres.length > 0 ? `${mutedGenres.length} muted` : "None muted"}
          </span>
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Choose <strong>Hide</strong> to remove matching genres from Discover and weekly digests, or <strong>Label</strong> to keep them visible with a personal badge on Discover and Shortlist cards.
        </p>
      </div>
    </div>
    <form
      method="POST"
      action="?/muteGenre"
      aria-label="Mute a genre or subject"
      class="mb-4 space-y-2.5"
      {@attach enhance(setPending(
        "mute-genre-settings",
        onOptimisticMuteGenre?.(
          muteGenreInput,
          () => {
            muteGenreInput = "";
            muteGenreLabelInput = "";
          },
          {
            mode: muteGenreMode,
            label_text: muteGenreMode === "label" ? muteGenreLabelInput : undefined,
          },
        ),
      ))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <input type="hidden" name="mode" value={muteGenreMode} />
      <div class="flex flex-wrap items-end gap-2">
        <div class="min-w-0 flex-1 sm:max-w-sm">
          <label
            for="settings-mute-genre-input"
            class="mb-1 block text-xs font-medium text-surface-700-300"
          >
            Mute or label a genre or subject
          </label>
          <input
            id="settings-mute-genre-input"
            name="genre"
            type="text"
            maxlength="256"
            bind:value={muteGenreInput}
            placeholder="e.g. Horror, Romance, True Crime"
            disabled={restoreFenced || isPending("mute-genre-settings")}
            class="input min-h-10 w-full preset-tonal-surface"
          />
        </div>
        <div
          class="inline-flex items-center gap-1"
          role="group"
          aria-label="New genre rule mode"
        >
          <button
            type="button"
            aria-pressed={muteGenreMode === "hide"}
            onclick={() => (muteGenreMode = "hide")}
            class={`btn btn-sm min-h-10 px-3 text-xs ${
              muteGenreMode === "hide"
                ? "preset-filled-warning-500"
                : "preset-tonal-surface"
            }`}
          >
            Hide
          </button>
          <button
            type="button"
            aria-pressed={muteGenreMode === "label"}
            onclick={() => (muteGenreMode = "label")}
            class={`btn btn-sm min-h-10 px-3 text-xs ${
              muteGenreMode === "label"
                ? "preset-filled-secondary-500"
                : "preset-tonal-surface"
            }`}
          >
            Label
          </button>
        </div>
        <button
          type="submit"
          data-mute-genre-submit
          class={`btn btn-sm btn-reflow min-h-10 ${
            muteGenreMode === "label" ? "preset-tonal-secondary" : "preset-tonal-error"
          }`}
          aria-busy={isPending("mute-genre-settings")}
          disabled={restoreFenced || isPending("mute-genre-settings") || !muteGenreInput.trim()}
        >
          {#if isPending("mute-genre-settings")}
            <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
          {:else if muteGenreMode === "label"}
            <Tag size={14} aria-hidden="true" />
          {:else}
            <VolumeX size={14} aria-hidden="true" />
          {/if}
          {muteGenreMode === "label" ? "Label genre" : "Mute genre"}
        </button>
      </div>
      {#if muteGenreMode === "label"}
        <div class="sm:max-w-sm">
          <label
            for="settings-mute-genre-label-input"
            class="mb-1 block text-xs font-medium text-surface-700-300"
          >
            Badge text (optional)
          </label>
          <input
            id="settings-mute-genre-label-input"
            name="label_text"
            type="text"
            maxlength={MAX_MUTE_RULE_LABEL_TEXT_LENGTH}
            bind:value={muteGenreLabelInput}
            placeholder="e.g. Moody winter read"
            disabled={restoreFenced || isPending("mute-genre-settings")}
            class="input min-h-9 w-full text-xs preset-tonal-surface"
          />
        </div>
      {/if}
    </form>
    {#if mutedGenres.length > 0}
      <ul class="space-y-2.5" aria-label="Muted genres" data-muted-genres-list>
        {#each mutedGenres as genre, genreIndex (genre.key)}
          {const genreMode = $derived(getMuteRuleMode(genre))}
          {const genreLabelDraft = $derived(getMuteRuleLabelDraft("genre", genre.key, genre.label_text))}
          {const genreModePending = $derived(
            isPending(`mute-genre-mode-${genre.key}-hide`) ||
              isPending(`mute-genre-mode-${genre.key}-label`),
          )}
          <li
            class="rounded-container bg-surface-500/10 p-3 text-sm text-surface-950-50"
            data-muted-genre-rule={genre.key}
            data-rule-mode={genreMode}
          >
            <div class="flex flex-wrap items-center gap-2">
              <span class="min-w-0 flex-1 font-medium text-reflow">{genre.name}</span>
              <div
                class="inline-flex items-center gap-1"
                role="group"
                aria-label={`Rule mode for ${genre.name}`}
              >
                <form
                  method="POST"
                  action="?/muteGenre"
                  class="inline-flex"
                  {@attach enhance(setPending(
                    `mute-genre-mode-${genre.key}-hide`,
                    onOptimisticMuteGenre?.(genre.name, undefined, { mode: "hide" }),
                  ))}
                >
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  <input type="hidden" name="genre" value={genre.name} />
                  <input type="hidden" name="mode" value="hide" />
                  <input type="hidden" name="intent" value="update" />
                  <button
                    type="submit"
                    data-mute-rule-mode="hide"
                    data-mute-genre-mode={`${genre.key}:hide`}
                    aria-pressed={genreMode === "hide"}
                    aria-label={`Hide books tagged ${genre.name}`}
                    aria-busy={isPending(`mute-genre-mode-${genre.key}-hide`)}
                    disabled={restoreFenced || genreModePending}
                    class={`btn btn-sm min-h-8 px-2.5 text-xs ${
                      genreMode === "hide"
                        ? "preset-filled-warning-500"
                        : "preset-tonal-surface"
                    }`}
                  >
                    Hide
                  </button>
                </form>
                <form
                  method="POST"
                  action="?/muteGenre"
                  class="inline-flex"
                  {@attach enhance(setPending(
                    `mute-genre-mode-${genre.key}-label`,
                    onOptimisticMuteGenre?.(genre.name, undefined, { mode: "label" }),
                  ))}
                >
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  <input type="hidden" name="genre" value={genre.name} />
                  <input type="hidden" name="mode" value="label" />
                  <input type="hidden" name="intent" value="update" />
                  <button
                    type="submit"
                    data-mute-rule-mode="label"
                    data-mute-genre-mode={`${genre.key}:label`}
                    aria-pressed={genreMode === "label"}
                    aria-label={`Label books tagged ${genre.name}`}
                    aria-busy={isPending(`mute-genre-mode-${genre.key}-label`)}
                    disabled={restoreFenced || genreModePending}
                    class={`btn btn-sm min-h-8 px-2.5 text-xs ${
                      genreMode === "label"
                        ? "preset-filled-secondary-500"
                        : "preset-tonal-surface"
                    }`}
                  >
                    Label
                  </button>
                </form>
              </div>
              <form
                method="POST"
                action="?/unmuteGenre"
                aria-label={`Unmute ${genre.name}`}
                class="inline-flex"
                {@attach enhance(setPending(
                  `unmute-genre-${genre.key}`,
                  onOptimisticUnmuteGenre?.(genre.key),
                ))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="key" value={genre.key} />
                <input type="hidden" name="name" value={genre.name} />
                <button
                  type="submit"
                  data-unmute-genre={genre.key}
                  class="btn-icon btn-icon-sm focus-ring min-h-8 min-w-8 rounded-full preset-tonal-surface hover:preset-tonal-error"
                  aria-label={`Unmute ${genre.name}`}
                  aria-busy={isPending(`unmute-genre-${genre.key}`)}
                  disabled={restoreFenced || isPending(`unmute-genre-${genre.key}`)}
                >
                  {#if isPending(`unmute-genre-${genre.key}`)}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <X size={14} aria-hidden="true" />
                  {/if}
                </button>
              </form>
            </div>
            {#if genreMode === "label"}
              <form
                method="POST"
                action="?/muteGenre"
                class="mt-2.5 flex flex-wrap items-end gap-2 border-t border-surface-300-700/50 pt-2.5"
                {@attach enhance(setPending(
                  `mute-genre-label-${genre.key}`,
                  onOptimisticMuteGenre?.(
                    genre.name,
                    () => clearMuteRuleLabelDraft("genre", genre.key),
                    {
                      mode: "label",
                      label_text: normalizeMuteRuleLabelText(genreLabelDraft),
                    },
                  ),
                ))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="genre" value={genre.name} />
                <input type="hidden" name="mode" value="label" />
                <input type="hidden" name="intent" value="update" />
                <div class="min-w-0 flex-1">
                  <label
                    for={`settings-muted-genre-label-${genreIndex}`}
                    class="mb-1 block text-xs font-medium text-surface-700-300"
                  >
                    Badge text for {genre.name} (optional)
                  </label>
                  <input
                    id={`settings-muted-genre-label-${genreIndex}`}
                    name="label_text"
                    type="text"
                    maxlength={MAX_MUTE_RULE_LABEL_TEXT_LENGTH}
                    value={genreLabelDraft}
                    oninput={(event) =>
                      setMuteRuleLabelDraft("genre", genre.key, event.currentTarget.value)}
                    placeholder={`Defaults to "${genre.name}"`}
                    data-mute-rule-label-input={`genre:${genre.key}`}
                    disabled={restoreFenced || isPending(`mute-genre-label-${genre.key}`)}
                    class="input min-h-9 w-full text-xs preset-tonal-surface"
                  />
                </div>
                <button
                  type="submit"
                  data-mute-rule-label-save={`genre:${genre.key}`}
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                  aria-label={`Save badge text for ${genre.name}`}
                  aria-busy={isPending(`mute-genre-label-${genre.key}`)}
                  disabled={restoreFenced || isPending(`mute-genre-label-${genre.key}`)}
                >
                  {#if isPending(`mute-genre-label-${genre.key}`)}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <Tag size={14} aria-hidden="true" />
                  {/if}
                  Save badge
                </button>
              </form>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-sm text-surface-700-300" data-muted-genres-empty>
        No genres muted yet. Open <strong>More options</strong> on any Discover book card to mute or label a genre, or add one above.
      </p>
    {/if}
  </section>
  <section
    hidden={visibleTab !== "preferences"}
    id="content-warnings-settings"
    aria-labelledby="settings-content-warnings-heading"
    class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
  >
    <div class="mb-4 flex items-start gap-3">
      <span class="grid size-10 shrink-0 place-items-center preset-tonal-warning" aria-hidden="true">
        <TriangleAlert size={19} />
      </span>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-3">
          <h2 id="settings-content-warnings-heading" class="text-lg font-semibold text-surface-950-50">
            Content warnings
          </h2>
          <span class={`badge ${contentWarningTerms.length > 0 ? "preset-tonal-warning" : "preset-tonal-surface"}`}>
            {contentWarningTerms.length > 0
              ? `${contentWarningTerms.length} ${contentWarningTerms.length === 1 ? "term" : "terms"}`
              : "None configured"}
          </span>
          <span class="badge preset-tonal-surface" data-content-warning-mode-badge>
            {contentWarningMode === "hide" ? "Hide mode" : "Flag mode"}
          </span>
        </div>
        <p class="mt-1 text-sm leading-6 text-surface-700-300">
          Add personal themes or terms to screen locally against book descriptions, subjects, and your own warning notes. Shortlist and read books are never hidden.
        </p>
      </div>
    </div>
    <div
      class="mb-4 flex flex-wrap items-center gap-2 rounded-container bg-surface-500/10 p-3"
      role="group"
      aria-label="Content warning display mode"
      data-content-warning-mode-group
    >
      <span class="mr-1 text-xs font-semibold text-surface-800-200">When a book matches:</span>
      <form
        method="POST"
        action="?/setContentWarningMode"
        aria-label="Set content warning mode to flag"
        class="inline-flex"
        {@attach enhance(setPending(
          "content-warning-mode-flag",
          onOptimisticSetContentWarningMode?.("flag"),
        ))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <input type="hidden" name="mode" value="flag" />
        <button
          type="submit"
          data-content-warning-mode="flag"
          aria-pressed={contentWarningMode === "flag"}
          aria-busy={isPending("content-warning-mode-flag")}
          disabled={restoreFenced || isPending("content-warning-mode-flag") || isPending("content-warning-mode-hide")}
          class={`btn btn-sm btn-reflow min-h-9 ${
            contentWarningMode === "flag"
              ? "preset-filled-secondary-500"
              : "preset-tonal-surface"
          }`}
        >
          {#if isPending("content-warning-mode-flag")}
            <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
          {/if}
          Flag with collapsed badge
        </button>
      </form>
      <form
        method="POST"
        action="?/setContentWarningMode"
        aria-label="Set content warning mode to hide"
        class="inline-flex"
        {@attach enhance(setPending(
          "content-warning-mode-hide",
          onOptimisticSetContentWarningMode?.("hide"),
        ))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <input type="hidden" name="mode" value="hide" />
        <button
          type="submit"
          data-content-warning-mode="hide"
          aria-pressed={contentWarningMode === "hide"}
          aria-busy={isPending("content-warning-mode-hide")}
          disabled={restoreFenced || isPending("content-warning-mode-flag") || isPending("content-warning-mode-hide")}
          class={`btn btn-sm btn-reflow min-h-9 ${
            contentWarningMode === "hide"
              ? "preset-filled-warning-500"
              : "preset-tonal-surface"
          }`}
        >
          {#if isPending("content-warning-mode-hide")}
            <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
          {/if}
          Hide from Discover &amp; digests
        </button>
      </form>
    </div>
    <form
      method="POST"
      action="?/addContentWarning"
      aria-label="Add a personal content warning term"
      class="mb-4 flex flex-wrap items-end gap-2"
      {@attach enhance(setPending(
        "add-content-warning-settings",
        onOptimisticAddContentWarning?.(contentWarningInput, () => {
          contentWarningInput = "";
        }),
      ))}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <div class="min-w-0 flex-1 sm:max-w-sm">
        <label
          for="settings-content-warning-input"
          class="mb-1 block text-xs font-medium text-surface-700-300"
        >
          Add a personal warning term
        </label>
        <input
          id="settings-content-warning-input"
          name="term"
          type="text"
          maxlength="256"
          bind:value={contentWarningInput}
          placeholder="e.g. animal harm, medical trauma, war"
          disabled={restoreFenced || isPending("add-content-warning-settings")}
          class="input min-h-10 w-full preset-tonal-surface"
        />
      </div>
      <button
        type="submit"
        data-add-content-warning-submit
        class="btn btn-sm btn-reflow min-h-10 preset-tonal-warning"
        aria-busy={isPending("add-content-warning-settings")}
        disabled={restoreFenced || isPending("add-content-warning-settings") || !contentWarningInput.trim()}
      >
        {#if isPending("add-content-warning-settings")}
          <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
        {:else}
          <TriangleAlert size={14} aria-hidden="true" />
        {/if}
        Add warning term
      </button>
    </form>
    {#if contentWarningTerms.length > 0}
      <ul class="flex flex-wrap gap-2" aria-label="Personal content warning terms" data-content-warning-terms-list>
        {#each contentWarningTerms as term (term.key)}
          <li class="inline-flex max-w-full items-center gap-1 rounded-full bg-surface-500/10 pl-3 pr-1 py-1 text-sm text-surface-950-50">
            <span class="text-reflow">{term.name}</span>
            <form
              method="POST"
              action="?/removeContentWarning"
              aria-label={`Remove ${term.name}`}
              class="inline-flex"
              {@attach enhance(setPending(
                `remove-content-warning-${term.key}`,
                onOptimisticRemoveContentWarning?.(term.key),
              ))}
            >
              <ProfileField profileId={data.user?.profile_id} view={activeView} />
              <input type="hidden" name="key" value={term.key} />
              <input type="hidden" name="name" value={term.name} />
              <button
                type="submit"
                data-remove-content-warning={term.key}
                class="btn-icon btn-icon-sm focus-ring min-h-8 min-w-8 rounded-full preset-tonal-surface hover:preset-tonal-error"
                aria-label={`Remove ${term.name}`}
                aria-busy={isPending(`remove-content-warning-${term.key}`)}
                disabled={restoreFenced || isPending(`remove-content-warning-${term.key}`)}
              >
                {#if isPending(`remove-content-warning-${term.key}`)}
                  <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                {:else}
                  <X size={14} aria-hidden="true" />
                {/if}
              </button>
            </form>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-sm text-surface-700-300" data-content-warning-terms-empty>
        No personal content warning terms yet. Add a term above to flag or hide matching books without muting whole genres.
      </p>
    {/if}
  </section>
  </div>
</div>

<style>
  /* Runs each time a tab reveals its sections, which stay mounted to keep unsaved input. */
  .settings-panel > :global(:not([hidden])) {
    animation: settings-reveal 220ms ease-out;
  }

  @keyframes settings-reveal {
    from {
      opacity: 0;
      translate: 0 10px;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .settings-panel > :global(:not([hidden])) {
      animation: none;
    }
  }
</style>
