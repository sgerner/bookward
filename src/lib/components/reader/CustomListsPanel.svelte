<script lang="ts">
  import {
    ArrowUpToLine,
    Check,
    ChevronDown,
    ChevronUp,
    Copy,
    ListOrdered,
    NotebookPen,
    Pencil,
    Plus,
    Printer,
    Quote,
    RefreshCw,
    Sparkles,
    Trash2,
    X,
  } from "@lucide/svelte";
  import { onDestroy, tick } from "svelte";
  import CopyCitationControl from "#lib/components/reader/CopyCitationControl.svelte";
  import ExportReferencesControl from "#lib/components/reader/ExportReferencesControl.svelte";
  import PrintableChecklistSheet from "#lib/components/reader/PrintableChecklistSheet.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import { resolveFocusTarget } from "#lib/actions/modal-focus.js";
  import { isDocumentFocusLost } from "#lib/pending-focus.js";
  import {
    BOOK_FORMAT_OPTIONS,
    formatBookFormatLabel,
    type BookFormat,
  } from "#lib/book-format.js";
  import {
    copyCitationText,
    formatBibliography,
  } from "#lib/citations.js";
  import { clientFetchErrorMessage, payloadErrorMessage } from "#lib/client-errors.js";
  import {
    DEFAULT_SMART_LIST_RULES,
    formatSmartListRuleChips,
    isSmartList,
    MAX_CUSTOM_LIST_DESCRIPTION_LENGTH,
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    MAX_CUSTOM_LIST_NAME_LENGTH,
    normalizeCustomListDetail,
    parseListPositionInput,
    parseTagInput,
    SMART_LIST_SCOPE_OPTIONS,
    SMART_LIST_SORT_OPTIONS,
    type CustomListDetail,
    type CustomListItem,
    type CustomListKind,
    type CustomListSummary,
    type SmartListRules,
    type SmartListScope,
    type SmartListSort,
  } from "#lib/custom-lists.js";
  import {
    buildCustomListChecklistItems,
    copyChecklistMarkdown,
    createChecklistPrintController,
    formatChecklistMarkdown,
  } from "#lib/printable-checklist.js";

  type Props = {
    lists: readonly CustomListSummary[];
    listsLoading?: boolean;
    listsError?: string;
    selectedListId: number | null;
    profileHeaders: Record<string, string>;
    onSelectList: (listId: number | null) => void;
    onListsChanged: () => Promise<void> | void;
    onRetryLists?: () => Promise<void> | void;
    onFindSimilarList?: (list: {
      id: number;
      name: string;
      itemCount: number;
    }) => void;
    onClose?: () => void;
  };

  let {
    lists,
    listsLoading = false,
    listsError = "",
    selectedListId,
    profileHeaders,
    onSelectList,
    onListsChanged,
    onRetryLists,
    onFindSimilarList,
    onClose,
  }: Props = $props();

  let detail = $state<CustomListDetail | null>(null);
  let detailLoading = $state(false);
  let detailError = $state("");
  let actionError = $state("");
  let announcement = $state("");
  let announcementSeq = $state(0);

  type RuleDraftState = {
    scope: SmartListScope;
    bookFormat: "" | BookFormat;
    ownedOnly: boolean;
    includeTags: string;
    excludeTags: string;
    minRating: string;
    yearMin: string;
    yearMax: string;
    sort: SmartListSort;
  };

  function makeRuleDraft(rules: SmartListRules | null = null): RuleDraftState {
    const resolved = rules ?? DEFAULT_SMART_LIST_RULES;
    return {
      scope: resolved.scope,
      bookFormat: resolved.book_format ?? "",
      ownedOnly: resolved.owned === true,
      includeTags: resolved.include_tags.join(", "),
      excludeTags: resolved.exclude_tags.join(", "),
      minRating: resolved.min_rating !== null ? String(resolved.min_rating) : "",
      yearMin: resolved.year_min !== null ? String(resolved.year_min) : "",
      yearMax: resolved.year_max !== null ? String(resolved.year_max) : "",
      sort: resolved.sort,
    };
  }

  function buildRulesPayload(
    draft: RuleDraftState,
  ): { ok: true; rules: SmartListRules } | { ok: false; message: string } {
    const parseYear = (
      raw: string,
      label: string,
    ): { ok: true; value: number | null } | { ok: false; message: string } => {
      const cleaned = raw.trim();
      if (!cleaned) return { ok: true, value: null };
      if (!/^\d{4}$/.test(cleaned)) {
        return { ok: false, message: `${label} must be a 4-digit year.` };
      }
      const parsed = Number.parseInt(cleaned, 10);
      if (parsed < 1000 || parsed > 2100) {
        return {
          ok: false,
          message: `${label} must be between 1000 and 2100.`,
        };
      }
      return { ok: true, value: parsed };
    };

    const parsedYearMin = parseYear(draft.yearMin, "Minimum year");
    if (!parsedYearMin.ok) return parsedYearMin;
    const parsedYearMax = parseYear(draft.yearMax, "Maximum year");
    if (!parsedYearMax.ok) return parsedYearMax;
    if (
      parsedYearMin.value !== null &&
      parsedYearMax.value !== null &&
      parsedYearMin.value > parsedYearMax.value
    ) {
      return {
        ok: false,
        message: "Minimum publication year cannot exceed maximum year.",
      };
    }

    const parsedRating = draft.minRating.trim()
      ? Number.parseFloat(draft.minRating)
      : null;

    if (draft.scope === "shortlist" && parsedRating !== null) {
      return {
        ok: false,
        message: "Shortlist books have no rating. Choose another scope or set minimum rating to Any.",
      };
    }

    return {
      ok: true,
      rules: {
        scope: draft.scope,
        book_format: draft.bookFormat || null,
        owned: draft.ownedOnly ? true : null,
        include_tags: parseTagInput(draft.includeTags),
        exclude_tags: parseTagInput(draft.excludeTags),
        min_rating:
          parsedRating !== null && Number.isFinite(parsedRating)
            ? parsedRating
            : null,
        year_min: parsedYearMin.value,
        year_max: parsedYearMax.value,
        sort: draft.sort,
      },
    };
  }

  let showCreateForm = $state(false);
  let createName = $state("");
  let createDescription = $state("");
  let createKind = $state<CustomListKind>("manual");
  let createRuleDraft = $state<RuleDraftState>(makeRuleDraft());
  let createPending = $state(false);

  let editingList = $state(false);
  let editName = $state("");
  let editDescription = $state("");
  let editRuleDraft = $state<RuleDraftState>(makeRuleDraft());
  let editPending = $state(false);

  let confirmingDelete = $state(false);
  let deletePending = $state(false);

  let pendingReorder = $state(false);
  let positionDrafts = $state<Record<number, string>>({});
  let positionErrors = $state<Record<number, string>>({});

  let editingItemNoteId = $state<number | null>(null);
  let itemNoteDraft = $state("");
  let itemNotePending = $state(false);
  let removingItemId = $state<number | null>(null);

  let checklistIncludeNotes = $state(false);
  let checklistPrintActive = $state(false);

  const checklistPrintController = createChecklistPrintController({
    setActive: (active) => {
      checklistPrintActive = active;
    },
  });

  onDestroy(() => {
    checklistPrintController.cleanup();
  });

  const detailSmart = $derived(isSmartList(detail));

  const detailRuleChips = $derived(
    detail && detailSmart && detail.rules
      ? formatSmartListRuleChips(detail.rules)
      : [],
  );

  const checklistFilterSummary = $derived(
    detailSmart && detailRuleChips.length > 0
      ? `Smart list · ${detailRuleChips.join(" · ")}`
      : "Personal list · Manual order",
  );

  const checklistItems = $derived(
    detail
      ? buildCustomListChecklistItems(detail.items, {
          includeNotes: detailSmart ? false : checklistIncludeNotes,
        })
      : [],
  );

  async function handlePrintChecklist() {
    if (!detail || checklistItems.length === 0) return;
    await checklistPrintController.trigger(() => tick());
  }

  async function handleCopyChecklist() {
    if (!detail || checklistItems.length === 0) return;
    const markdown = formatChecklistMarkdown({
      heading: detail.name,
      filterSummary: checklistFilterSummary,
      items: checklistItems,
      includeNotes: detailSmart ? false : checklistIncludeNotes,
    });
    const clipboard =
      typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    const result = await copyChecklistMarkdown(
      markdown,
      checklistItems.length,
      clipboard,
    );
    if (result.error) {
      actionError = result.message;
    } else {
      actionError = "";
    }
    announce(result.message);
  }

  async function handleCopyBibliography() {
    if (!detail || detail.items.length === 0) return;
    const bibliography = formatBibliography(detail.items, "apa");
    const noun = detail.items.length === 1 ? "book" : "books";
    const clipboard =
      typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    const result = await copyCitationText(
      bibliography,
      `Copied APA bibliography for ${detail.items.length} ${noun}.`,
      clipboard,
    );
    if (result.error) {
      actionError = result.message;
    } else {
      actionError = "";
    }
    announce(result.message);
  }

  let detailFetchSeq = 0;

  function announce(message: string) {
    announcement = message;
    announcementSeq += 1;
  }

  let effectiveListId = $derived.by(() => {
    if (
      selectedListId !== null &&
      lists.some((entry) => entry.id === selectedListId)
    ) {
      return selectedListId;
    }
    return lists[0]?.id ?? null;
  });

  export async function reloadDetail(targetId: number | null = effectiveListId) {
    const resolvedId = targetId ?? effectiveListId;
    if (resolvedId === null) {
      detailFetchSeq += 1;
      detail = null;
      detailError = "";
      detailLoading = false;
      return;
    }
    const seq = ++detailFetchSeq;
    detailLoading = true;
    detailError = "";
    try {
      const response = await fetch(`/api/lists/${resolvedId}`, {
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as Record<
        string,
        unknown
      >;
      if (seq !== detailFetchSeq) return;
      if (!response.ok) {
        detailError = payloadErrorMessage(
          payload,
          "Custom list could not be loaded.",
        );
        detail = null;
        return;
      }
      detail = normalizeCustomListDetail(payload);
      positionDrafts = {};
      positionErrors = {};
    } catch (error) {
      if (seq !== detailFetchSeq) return;
      detailError = clientFetchErrorMessage(
        error,
        "Custom list could not be loaded.",
      );
      detail = null;
    } finally {
      if (seq === detailFetchSeq) {
        detailLoading = false;
      }
    }
  }

  $effect(() => {
    const id = effectiveListId;
    void reloadDetail(id);
  });

  let panelEl = $state<HTMLElement | null>(null);

  // Retrying removes the pressed button, so put focus back inside the panel.
  async function retryKeepingFocus(retry: () => Promise<void> | void) {
    await retry();
    await tick();
    if (!panelEl || !isDocumentFocusLost(document)) return;
    resolveFocusTarget(
      [
        "[data-custom-lists-retry]",
        "[data-custom-list-detail-retry]",
        '[data-custom-list-tab][aria-pressed="true"]',
        "[data-custom-lists-new-button]",
      ],
      panelEl,
    )?.focus({ preventScroll: true });
  }

  async function handleCreateList(event: SubmitEvent) {
    event.preventDefault();
    if (createPending) return;
    const trimmedName = createName.trim();
    const trimmedDesc = createDescription.trim();
    if (!trimmedName) {
      actionError = "List name is required.";
      return;
    }
    if (trimmedName.length > MAX_CUSTOM_LIST_NAME_LENGTH) {
      actionError = `List name must be ${MAX_CUSTOM_LIST_NAME_LENGTH} characters or fewer.`;
      return;
    }
    if (trimmedDesc.length > MAX_CUSTOM_LIST_DESCRIPTION_LENGTH) {
      actionError = `List description must be ${MAX_CUSTOM_LIST_DESCRIPTION_LENGTH} characters or fewer.`;
      return;
    }

    const requestBody: Record<string, unknown> = {
      name: trimmedName,
      description: trimmedDesc,
      list_kind: createKind,
    };
    if (createKind === "smart") {
      const built = buildRulesPayload(createRuleDraft);
      if (!built.ok) {
        actionError = built.message;
        return;
      }
      requestBody.rules = built.rules;
    }

    createPending = true;
    actionError = "";
    try {
      const response = await fetch("/api/lists", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(requestBody),
      });
      const payload = (await response.json().catch(() => ({}))) as Record<
        string,
        unknown
      >;
      if (!response.ok) {
        actionError = payloadErrorMessage(
          payload,
          "Custom list could not be created.",
        );
        return;
      }
      const created = normalizeCustomListDetail(payload);
      createName = "";
      createDescription = "";
      createKind = "manual";
      createRuleDraft = makeRuleDraft();
      showCreateForm = false;
      await onListsChanged();
      if (created) {
        onSelectList(created.id);
        detail = created;
        announce(`Created list ${created.name}.`);
      }
    } catch (error) {
      actionError = clientFetchErrorMessage(
        error,
        "Custom list could not be created.",
      );
    } finally {
      createPending = false;
    }
  }

  function startEditingList() {
    if (!detail) return;
    editName = detail.name;
    editDescription = detail.description;
    if (isSmartList(detail)) {
      editRuleDraft = makeRuleDraft(detail.rules);
    }
    editingList = true;
    confirmingDelete = false;
    actionError = "";
  }

  async function handleSaveListMetadata(event: SubmitEvent) {
    event.preventDefault();
    if (!detail || editPending) return;
    const trimmedName = editName.trim();
    const trimmedDesc = editDescription.trim();
    if (!trimmedName) {
      actionError = "List name is required.";
      return;
    }
    if (trimmedName.length > MAX_CUSTOM_LIST_NAME_LENGTH) {
      actionError = `List name must be ${MAX_CUSTOM_LIST_NAME_LENGTH} characters or fewer.`;
      return;
    }
    if (trimmedDesc.length > MAX_CUSTOM_LIST_DESCRIPTION_LENGTH) {
      actionError = `List description must be ${MAX_CUSTOM_LIST_DESCRIPTION_LENGTH} characters or fewer.`;
      return;
    }
    const requestBody: Record<string, unknown> = {
      name: trimmedName,
      description: trimmedDesc,
    };
    if (isSmartList(detail)) {
      const built = buildRulesPayload(editRuleDraft);
      if (!built.ok) {
        actionError = built.message;
        return;
      }
      requestBody.rules = built.rules;
    }
    editPending = true;
    actionError = "";
    try {
      const response = await fetch(`/api/lists/${detail.id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(requestBody),
      });
      const payload = (await response.json().catch(() => ({}))) as Record<
        string,
        unknown
      >;
      if (!response.ok) {
        actionError = payloadErrorMessage(
          payload,
          "Custom list could not be updated.",
        );
        return;
      }
      const updated = normalizeCustomListDetail(payload);
      if (updated) {
        detail = updated;
      }
      editingList = false;
      await onListsChanged();
      announce(`Updated list ${trimmedName}.`);
    } catch (error) {
      actionError = clientFetchErrorMessage(
        error,
        "Custom list could not be updated.",
      );
    } finally {
      editPending = false;
    }
  }

  async function handleDeleteList() {
    if (!detail || deletePending) return;
    const deletedId = detail.id;
    const deletedName = detail.name;
    deletePending = true;
    actionError = "";
    try {
      const response = await fetch(`/api/lists/${deletedId}`, {
        method: "DELETE",
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as Record<
        string,
        unknown
      >;
      if (!response.ok) {
        actionError = payloadErrorMessage(
          payload,
          "Custom list could not be deleted.",
        );
        return;
      }
      confirmingDelete = false;
      detail = null;
      await onListsChanged();
      const remaining = lists.find((entry) => entry.id !== deletedId);
      onSelectList(remaining?.id ?? null);
      announce(`Deleted list ${deletedName}.`);
    } catch (error) {
      actionError = clientFetchErrorMessage(
        error,
        "Custom list could not be deleted.",
      );
    } finally {
      deletePending = false;
    }
  }

  function clearPositionDraft(itemId: number) {
    if (!(itemId in positionDrafts)) return;
    const next = { ...positionDrafts };
    delete next[itemId];
    positionDrafts = next;
  }

  function clearPositionError(itemId: number) {
    if (!(itemId in positionErrors)) return;
    const next = { ...positionErrors };
    delete next[itemId];
    positionErrors = next;
  }

  async function updateItemPosition(
    item: CustomListItem,
    targetPosition: number,
    source: "top" | "up" | "down" | "input",
  ) {
    if (!detail || pendingReorder) return;
    const total = detail.items.length;
    const clamped = Math.max(1, Math.min(targetPosition, total));
    if (clamped === item.position) {
      clearPositionDraft(item.id);
      clearPositionError(item.id);
      return;
    }

    pendingReorder = true;
    clearPositionError(item.id);
    actionError = "";
    try {
      const response = await fetch(
        `/api/lists/${detail.id}/items/${item.id}/position`,
        {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify({ position: clamped }),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        position?: number;
        positions?: Array<{ id: number; position: number }>;
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        positionErrors = {
          ...positionErrors,
          [item.id]: payloadErrorMessage(
            payload,
            `Could not move ${item.title}.`,
          ),
        };
        return;
      }
      clearPositionDraft(item.id);
      const posById = new Map<number, number>();
      if (Array.isArray(payload.positions)) {
        for (const entry of payload.positions) {
          posById.set(entry.id, entry.position);
        }
      }
      const nextItems = detail.items
        .map((entry) => ({
          ...entry,
          position: posById.get(entry.id) ?? entry.position,
        }))
        .sort((a, b) => a.position - b.position || a.id - b.id);
      detail = { ...detail, items: nextItems };
      await onListsChanged();
      const finalPos = payload.position ?? clamped;
      announce(`Moved ${item.title} to position #${finalPos}.`);
      await tick();
      const focusSelector =
        source === "input"
          ? `[data-list-position-input="${item.id}"]`
          : source === "top"
            ? `[data-list-move-top="${item.id}"]`
            : source === "up"
              ? `[data-list-move-up="${item.id}"]`
              : `[data-list-move-down="${item.id}"]`;
      const targetEl = document.querySelector<HTMLElement>(focusSelector);
      if (targetEl && !targetEl.hasAttribute("disabled")) {
        targetEl.focus();
      } else {
        document
          .querySelector<HTMLElement>(`[data-list-position-input="${item.id}"]`)
          ?.focus();
      }
    } catch (error) {
      positionErrors = {
        ...positionErrors,
        [item.id]: clientFetchErrorMessage(
          error,
          `Could not move ${item.title}.`,
        ),
      };
    } finally {
      pendingReorder = false;
    }
  }

  function commitPositionDraft(item: CustomListItem) {
    if (!(item.id in positionDrafts)) return;
    const raw = positionDrafts[item.id] ?? "";
    const parsed = parseListPositionInput(raw);
    if (parsed === null) {
      positionErrors = {
        ...positionErrors,
        [item.id]: "Enter a positive position number.",
      };
      return;
    }
    void updateItemPosition(item, parsed, "input");
  }

  async function saveItemNote(item: CustomListItem) {
    if (!detail || itemNotePending) return;
    const trimmed = itemNoteDraft.trim();
    if (trimmed.length > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH) {
      actionError = `List item note must be ${MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH} characters or fewer.`;
      return;
    }
    itemNotePending = true;
    actionError = "";
    try {
      const response = await fetch(`/api/lists/${detail.id}/items/${item.id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ note: trimmed }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        list?: unknown;
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        actionError = payloadErrorMessage(
          payload,
          `Could not save note for ${item.title}.`,
        );
        return;
      }
      const updatedDetail = normalizeCustomListDetail(payload.list);
      if (updatedDetail) {
        detail = updatedDetail;
      }
      editingItemNoteId = null;
      await onListsChanged();
      announce(`Saved note for ${item.title}.`);
    } catch (error) {
      actionError = clientFetchErrorMessage(
        error,
        `Could not save note for ${item.title}.`,
      );
    } finally {
      itemNotePending = false;
    }
  }

  async function removeItem(item: CustomListItem) {
    if (!detail || removingItemId !== null) return;
    removingItemId = item.id;
    actionError = "";
    try {
      const response = await fetch(`/api/lists/${detail.id}/items/${item.id}`, {
        method: "DELETE",
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as {
        positions?: Array<{ id: number; position: number }>;
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        actionError = payloadErrorMessage(
          payload,
          `Could not remove ${item.title} from ${detail.name}.`,
        );
        return;
      }
      const posById = new Map<number, number>();
      if (Array.isArray(payload.positions)) {
        for (const entry of payload.positions) {
          posById.set(entry.id, entry.position);
        }
      }
      const remaining = detail.items
        .filter((entry) => entry.id !== item.id)
        .map((entry) => ({
          ...entry,
          position: posById.get(entry.id) ?? entry.position,
        }))
        .sort((a, b) => a.position - b.position || a.id - b.id);
      detail = { ...detail, items: remaining, item_count: remaining.length };
      await onListsChanged();
      announce(`Removed ${item.title} from ${detail.name}.`);
    } catch (error) {
      actionError = clientFetchErrorMessage(
        error,
        `Could not remove ${item.title} from ${detail.name}.`,
      );
    } finally {
      removingItemId = null;
    }
  }

  function statusBadgeLabel(item: CustomListItem): string {
    if (item.book_type === "read") return "Read";
    if (item.status === "saved" || item.status === "imported") return "Shortlist";
    return item.status ? item.status.replace(/_/g, " ") : "Book";
  }
</script>

<section
  bind:this={panelEl}
  data-custom-lists-panel
  aria-label="Curated personal lists"
  class="mb-6 rounded-container bg-surface-50-950/60 p-4 shadow-sm sm:p-5"
>
  <StatusRegion
    message={announcement}
    immediate={true}
    announceOnMount={true}
    contextKey={`custom-lists-${announcementSeq}`}
    class="sr-only"
  />

  <div class="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-surface-300-700/50 pb-3">
    <div class="flex items-center gap-2">
      <ListOrdered size={18} class="text-primary-700-300" aria-hidden="true" />
      <h2 class="text-base font-semibold text-surface-950-50 sm:text-lg">
        Personal Lists
      </h2>
      <span class="rounded-full bg-surface-200-800 px-2 py-0.5 text-xs font-medium text-surface-700-300">
        {lists.length}
      </span>
    </div>
    <div class="flex items-center gap-2">
      <button
        type="button"
        data-custom-lists-new-button
        class="btn btn-xs min-h-9 gap-1.5 preset-tonal-primary"
        onclick={() => {
          showCreateForm = !showCreateForm;
          actionError = "";
        }}
      >
        <Plus size={14} aria-hidden="true" />
        <span>New list</span>
      </button>
      {#if onClose}
        <button
          type="button"
          data-custom-lists-close
          class="btn btn-icon btn-xs min-h-9 min-w-9 preset-tonal-surface"
          aria-label="Close personal lists"
          onclick={onClose}
        >
          <X size={15} aria-hidden="true" />
        </button>
      {/if}
    </div>
  </div>

  {#if actionError}
    <p
      role="alert"
      data-custom-lists-error
      class="mb-3 rounded-container bg-error-500/10 px-3 py-2 text-xs font-medium text-error-700-300"
    >
      {actionError}
    </p>
  {/if}

  {#if showCreateForm}
    <form
      novalidate
      data-custom-lists-create-form
      class="mb-4 grid gap-3 rounded-container bg-surface-500/10 p-3.5"
      onsubmit={handleCreateList}
    >
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-xs font-medium text-surface-800-200">List type</span>
        <div
          role="group"
          aria-label="List type"
          class="inline-flex rounded-lg bg-surface-200-800/70 p-0.5"
        >
          <button
            type="button"
            data-custom-list-kind-manual
            aria-pressed={createKind === "manual"}
            class={`btn btn-xs min-h-8 rounded-md px-3 ${
              createKind === "manual"
                ? "preset-filled-primary-500"
                : "preset-tonal-surface"
            }`}
            onclick={() => {
              createKind = "manual";
              actionError = "";
            }}
          >
            Manual list
          </button>
          <button
            type="button"
            data-custom-list-kind-smart
            aria-pressed={createKind === "smart"}
            class={`btn btn-xs min-h-8 rounded-md px-3 ${
              createKind === "smart"
                ? "preset-filled-primary-500"
                : "preset-tonal-surface"
            }`}
            onclick={() => {
              createKind = "smart";
              actionError = "";
            }}
          >
            Smart list
          </button>
        </div>
      </div>

      <div class="grid gap-3 sm:grid-cols-2">
        <div>
          <label
            for="custom-list-create-name"
            class="mb-1 block text-xs font-medium text-surface-800-200"
          >
            List name
          </label>
          <input
            id="custom-list-create-name"
            data-custom-list-create-name
            type="text"
            maxlength={MAX_CUSTOM_LIST_NAME_LENGTH}
            placeholder={createKind === "smart"
              ? "e.g. Unread Owned Ebooks"
              : "e.g. 2026 Favorite Sci-Fi"}
            bind:value={createName}
            readonly={createPending}
            aria-busy={createPending}
            class="input min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
          />
        </div>
        <div>
          <label
            for="custom-list-create-description"
            class="mb-1 block text-xs font-medium text-surface-800-200"
          >
            Description (optional)
          </label>
          <input
            id="custom-list-create-description"
            data-custom-list-create-description
            type="text"
            maxlength={MAX_CUSTOM_LIST_DESCRIPTION_LENGTH}
            placeholder="What brings these books together?"
            bind:value={createDescription}
            readonly={createPending}
            class="input min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
          />
        </div>
      </div>

      {#if createKind === "smart"}
        <div
          data-custom-list-create-rules
          class="grid gap-3 rounded-container border border-surface-300-700/60 bg-surface-50-950/60 p-3 sm:grid-cols-2"
        >
          <div>
            <label
              for="custom-list-create-scope"
              class="mb-1 block text-xs font-medium text-surface-800-200"
            >
              Scope
            </label>
            <select
              id="custom-list-create-scope"
              data-custom-list-rule-scope
              bind:value={createRuleDraft.scope}
              disabled={createPending}
              class="select min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
            >
              {#each SMART_LIST_SCOPE_OPTIONS as option (option.value)}
                <option value={option.value}>{option.label}</option>
              {/each}
            </select>
          </div>
          <div>
            <label
              for="custom-list-create-format"
              class="mb-1 block text-xs font-medium text-surface-800-200"
            >
              Format
            </label>
            <select
              id="custom-list-create-format"
              data-custom-list-rule-format
              bind:value={createRuleDraft.bookFormat}
              disabled={createPending}
              class="select min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
            >
              <option value="">Any format</option>
              {#each BOOK_FORMAT_OPTIONS as option (option.value)}
                <option value={option.value}>{option.label}</option>
              {/each}
            </select>
          </div>
          <div>
            <label
              for="custom-list-create-include-tags"
              class="mb-1 block text-xs font-medium text-surface-800-200"
            >
              Include tags
            </label>
            <input
              id="custom-list-create-include-tags"
              data-custom-list-rule-include-tags
              type="text"
              placeholder="e.g. sci-fi, essays"
              bind:value={createRuleDraft.includeTags}
              readonly={createPending}
              class="input min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
            />
          </div>
          <div>
            <label
              for="custom-list-create-exclude-tags"
              class="mb-1 block text-xs font-medium text-surface-800-200"
            >
              Exclude tags
            </label>
            <input
              id="custom-list-create-exclude-tags"
              data-custom-list-rule-exclude-tags
              type="text"
              placeholder="e.g. dnf, textbook"
              bind:value={createRuleDraft.excludeTags}
              readonly={createPending}
              class="input min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
            />
          </div>
          <div>
            <label
              for="custom-list-create-min-rating"
              class="mb-1 block text-xs font-medium text-surface-800-200"
            >
              Minimum rating
            </label>
            <select
              id="custom-list-create-min-rating"
              data-custom-list-rule-min-rating
              bind:value={createRuleDraft.minRating}
              disabled={createPending}
              class="select min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
            >
              <option value="">Any</option>
              <option value="3">3.0+</option>
              <option value="3.5">3.5+</option>
              <option value="4">4.0+</option>
              <option value="4.5">4.5+</option>
              <option value="5">5.0</option>
            </select>
          </div>
          <div>
            <label
              for="custom-list-create-sort"
              class="mb-1 block text-xs font-medium text-surface-800-200"
            >
              Sort by
            </label>
            <select
              id="custom-list-create-sort"
              data-custom-list-rule-sort
              bind:value={createRuleDraft.sort}
              disabled={createPending}
              class="select min-h-10 w-full rounded-lg px-3 py-1.5 text-sm preset-tonal-surface"
            >
              {#each SMART_LIST_SORT_OPTIONS as option (option.value)}
                <option value={option.value}>{option.label}</option>
              {/each}
            </select>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <div>
              <label
                for="custom-list-create-year-min"
                class="mb-1 block text-xs font-medium text-surface-800-200"
              >
                Year from
              </label>
              <input
                id="custom-list-create-year-min"
                data-custom-list-rule-year-min
                type="text"
                inputmode="numeric"
                maxlength={4}
                placeholder="e.g. 2000"
                bind:value={createRuleDraft.yearMin}
                readonly={createPending}
                class="input min-h-10 w-full rounded-lg px-3 py-1.5 text-sm tabular-nums preset-tonal-surface"
              />
            </div>
            <div>
              <label
                for="custom-list-create-year-max"
                class="mb-1 block text-xs font-medium text-surface-800-200"
              >
                Year to
              </label>
              <input
                id="custom-list-create-year-max"
                data-custom-list-rule-year-max
                type="text"
                inputmode="numeric"
                maxlength={4}
                placeholder="e.g. 2026"
                bind:value={createRuleDraft.yearMax}
                readonly={createPending}
                class="input min-h-10 w-full rounded-lg px-3 py-1.5 text-sm tabular-nums preset-tonal-surface"
              />
            </div>
          </div>
          <div class="flex items-end pb-1">
            <label class="inline-flex min-h-10 cursor-pointer items-center gap-2 text-sm text-surface-900-100">
              <input
                id="custom-list-create-owned"
                data-custom-list-rule-owned
                type="checkbox"
                class="checkbox size-5"
                bind:checked={createRuleDraft.ownedOnly}
                disabled={createPending}
              />
              <span>Owned only</span>
            </label>
          </div>
        </div>
      {/if}
      <div class="flex justify-end gap-2">
        <button
          type="button"
          class="btn btn-sm min-h-9 preset-tonal-surface"
          onclick={() => {
            showCreateForm = false;
            actionError = "";
          }}
        >
          Cancel
        </button>
        <button
          type="submit"
          data-custom-list-create-submit
          aria-disabled={createPending}
          aria-busy={createPending}
          class="btn btn-sm min-h-9 gap-1.5 preset-filled-primary-500"
        >
          <Plus size={14} aria-hidden="true" />
          <span>Create list</span>
        </button>
      </div>
    </form>
  {/if}

  {#if lists.length === 0}
    {#if listsLoading}
      <p
        data-custom-lists-loading
        class="rounded-xl border border-dashed border-surface-300-700/70 p-4 text-sm text-surface-700-300"
      >
        Loading personal lists…
      </p>
    {:else if listsError}
      <div
        role="alert"
        data-custom-lists-load-error
        class="flex flex-wrap items-center justify-between gap-3 rounded-container bg-error-500/10 px-3 py-2.5 text-xs font-medium text-error-700-300"
      >
        <p class="min-w-0 flex-1">{listsError}</p>
        {#if onRetryLists}
          <button
            type="button"
            data-custom-lists-retry
            class="btn btn-xs min-h-9 shrink-0 gap-1.5 preset-tonal-surface"
            onclick={() => void retryKeepingFocus(onRetryLists)}
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Retry</span>
          </button>
        {/if}
      </div>
    {:else}
      <p class="rounded-xl border border-dashed border-surface-300-700/70 p-4 text-sm text-surface-700-300">
        Create your first curated list to combine shortlisted books and finished reads in a custom order with personal notes.
      </p>
    {/if}
  {:else}
    {#if listsError}
      <div
        role="alert"
        data-custom-lists-load-error
        class="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-container bg-error-500/10 px-3 py-2 text-xs font-medium text-error-700-300"
      >
        <p class="min-w-0 flex-1">{listsError}</p>
        {#if onRetryLists}
          <button
            type="button"
            data-custom-lists-retry
            disabled={listsLoading}
            aria-busy={listsLoading}
            class="btn btn-xs min-h-9 shrink-0 gap-1.5 preset-tonal-surface"
            onclick={() => void retryKeepingFocus(onRetryLists)}
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Retry</span>
          </button>
        {/if}
      </div>
    {/if}
    <div
      role="group"
      aria-label="Select a personal list"
      class="mb-4 flex flex-wrap gap-2"
    >
      {#each lists as list (list.id)}
        {const active = $derived(list.id === effectiveListId)}
        <button
          type="button"
          data-custom-list-tab={list.id}
          aria-pressed={active}
          class={`btn btn-sm min-h-9 gap-1.5 ${
            active
              ? "border-secondary-500/60 preset-filled-secondary-500"
              : "preset-tonal-surface"
          }`}
          onclick={() => {
            onSelectList(list.id);
            editingList = false;
            confirmingDelete = false;
            editingItemNoteId = null;
            actionError = "";
          }}
        >
          <span>{list.name}</span>
          <span class="rounded-full bg-surface-950/15 px-1.5 py-0.5 text-xs tabular-nums">
            {list.item_count}
          </span>
          {#if isSmartList(list)}
            <span
              data-custom-list-smart-badge
              class="rounded bg-surface-950/15 px-1.5 py-0.5 text-[11px] font-medium"
            >
              Smart
            </span>
          {/if}
        </button>
      {/each}
    </div>

    {#if detailLoading && !detail}
      <p class="py-4 text-sm text-surface-700-300">Loading list…</p>
    {:else if detailError}
      <div
        role="alert"
        data-custom-list-detail-error
        class="flex flex-wrap items-center justify-between gap-3 rounded-container bg-error-500/10 px-3 py-2.5 text-xs font-medium text-error-700-300"
      >
        <p class="min-w-0 flex-1">{detailError}</p>
        <button
          type="button"
          data-custom-list-detail-retry
          disabled={detailLoading}
          aria-busy={detailLoading}
          class="btn btn-xs min-h-9 shrink-0 gap-1.5 preset-tonal-surface"
          onclick={() => void retryKeepingFocus(reloadDetail)}
        >
          <RefreshCw size={14} aria-hidden="true" />
          <span>Retry</span>
        </button>
      </div>
    {:else if detail}
      <div
        data-custom-list-detail={detail.id}
        class="rounded-container bg-surface-500/10 p-4"
      >
        {#if editingList}
          <form
            novalidate
            data-custom-list-edit-form
            class="mb-4 grid gap-3 rounded-container border border-surface-300-700/60 bg-surface-50-950/60 p-3.5"
            onsubmit={handleSaveListMetadata}
          >
            {#if detailSmart}
              <h4 class="text-sm font-semibold text-surface-950-50">
                Edit Smart Rules
              </h4>
            {/if}
            <div class="grid gap-3 sm:grid-cols-2">
              <div>
                <label
                  for="custom-list-edit-name"
                  class="mb-1 block text-xs font-medium text-surface-800-200"
                >
                  List name
                </label>
                <input
                  id="custom-list-edit-name"
                  data-custom-list-edit-name
                  type="text"
                  maxlength={MAX_CUSTOM_LIST_NAME_LENGTH}
                  bind:value={editName}
                  readonly={editPending}
                  class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                />
              </div>
              <div>
                <label
                  for="custom-list-edit-description"
                  class="mb-1 block text-xs font-medium text-surface-800-200"
                >
                  Description
                </label>
                <input
                  id="custom-list-edit-description"
                  data-custom-list-edit-description
                  type="text"
                  maxlength={MAX_CUSTOM_LIST_DESCRIPTION_LENGTH}
                  bind:value={editDescription}
                  readonly={editPending}
                  class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                />
              </div>
            </div>
            {#if detailSmart}
              <div
                data-custom-list-edit-rules
                class="grid gap-3 sm:grid-cols-2"
              >
                <div>
                  <label
                    for="custom-list-edit-scope"
                    class="mb-1 block text-xs font-medium text-surface-800-200"
                  >
                    Scope
                  </label>
                  <select
                    id="custom-list-edit-scope"
                    data-custom-list-edit-rule-scope
                    bind:value={editRuleDraft.scope}
                    disabled={editPending}
                    class="select min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                  >
                    {#each SMART_LIST_SCOPE_OPTIONS as option (option.value)}
                      <option value={option.value}>{option.label}</option>
                    {/each}
                  </select>
                </div>
                <div>
                  <label
                    for="custom-list-edit-format"
                    class="mb-1 block text-xs font-medium text-surface-800-200"
                  >
                    Format
                  </label>
                  <select
                    id="custom-list-edit-format"
                    data-custom-list-edit-rule-format
                    bind:value={editRuleDraft.bookFormat}
                    disabled={editPending}
                    class="select min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                  >
                    <option value="">Any format</option>
                    {#each BOOK_FORMAT_OPTIONS as option (option.value)}
                      <option value={option.value}>{option.label}</option>
                    {/each}
                  </select>
                </div>
                <div>
                  <label
                    for="custom-list-edit-include-tags"
                    class="mb-1 block text-xs font-medium text-surface-800-200"
                  >
                    Include tags
                  </label>
                  <input
                    id="custom-list-edit-include-tags"
                    data-custom-list-edit-rule-include-tags
                    type="text"
                    placeholder="e.g. sci-fi, essays"
                    bind:value={editRuleDraft.includeTags}
                    readonly={editPending}
                    class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                  />
                </div>
                <div>
                  <label
                    for="custom-list-edit-exclude-tags"
                    class="mb-1 block text-xs font-medium text-surface-800-200"
                  >
                    Exclude tags
                  </label>
                  <input
                    id="custom-list-edit-exclude-tags"
                    data-custom-list-edit-rule-exclude-tags
                    type="text"
                    placeholder="e.g. dnf, textbook"
                    bind:value={editRuleDraft.excludeTags}
                    readonly={editPending}
                    class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                  />
                </div>
                <div>
                  <label
                    for="custom-list-edit-min-rating"
                    class="mb-1 block text-xs font-medium text-surface-800-200"
                  >
                    Minimum rating
                  </label>
                  <select
                    id="custom-list-edit-min-rating"
                    data-custom-list-edit-rule-min-rating
                    bind:value={editRuleDraft.minRating}
                    disabled={editPending}
                    class="select min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                  >
                    <option value="">Any</option>
                    <option value="3">3.0+</option>
                    <option value="3.5">3.5+</option>
                    <option value="4">4.0+</option>
                    <option value="4.5">4.5+</option>
                    <option value="5">5.0</option>
                  </select>
                </div>
                <div>
                  <label
                    for="custom-list-edit-sort"
                    class="mb-1 block text-xs font-medium text-surface-800-200"
                  >
                    Sort by
                  </label>
                  <select
                    id="custom-list-edit-sort"
                    data-custom-list-edit-rule-sort
                    bind:value={editRuleDraft.sort}
                    disabled={editPending}
                    class="select min-h-9 w-full rounded-lg px-2.5 py-1 text-sm preset-tonal-surface"
                  >
                    {#each SMART_LIST_SORT_OPTIONS as option (option.value)}
                      <option value={option.value}>{option.label}</option>
                    {/each}
                  </select>
                </div>
                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <label
                      for="custom-list-edit-year-min"
                      class="mb-1 block text-xs font-medium text-surface-800-200"
                    >
                      Year from
                    </label>
                    <input
                      id="custom-list-edit-year-min"
                      data-custom-list-edit-rule-year-min
                      type="text"
                      inputmode="numeric"
                      maxlength={4}
                      placeholder="e.g. 2000"
                      bind:value={editRuleDraft.yearMin}
                      readonly={editPending}
                      class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-sm tabular-nums preset-tonal-surface"
                    />
                  </div>
                  <div>
                    <label
                      for="custom-list-edit-year-max"
                      class="mb-1 block text-xs font-medium text-surface-800-200"
                    >
                      Year to
                    </label>
                    <input
                      id="custom-list-edit-year-max"
                      data-custom-list-edit-rule-year-max
                      type="text"
                      inputmode="numeric"
                      maxlength={4}
                      placeholder="e.g. 2026"
                      bind:value={editRuleDraft.yearMax}
                      readonly={editPending}
                      class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-sm tabular-nums preset-tonal-surface"
                    />
                  </div>
                </div>
                <div class="flex items-end pb-1">
                  <label class="inline-flex min-h-9 cursor-pointer items-center gap-2 text-sm text-surface-900-100">
                    <input
                      id="custom-list-edit-owned"
                      data-custom-list-edit-rule-owned
                      type="checkbox"
                      class="checkbox size-5"
                      bind:checked={editRuleDraft.ownedOnly}
                      disabled={editPending}
                    />
                    <span>Owned only</span>
                  </label>
                </div>
              </div>
            {/if}
            <div class="flex justify-end gap-2">
              <button
                type="button"
                class="btn btn-xs min-h-8 preset-tonal-surface"
                onclick={() => (editingList = false)}
              >
                Cancel
              </button>
              <button
                type="submit"
                data-custom-list-edit-save
                aria-disabled={editPending}
                aria-busy={editPending}
                class="btn btn-xs min-h-8 gap-1 preset-filled-primary-500"
              >
                <Check size={13} aria-hidden="true" />
                <span>{detailSmart ? "Save rules" : "Save list"}</span>
              </button>
            </div>
          </form>
        {:else}
          <div class="mb-3 flex flex-wrap items-start justify-between gap-3 border-b border-surface-300-700/50 pb-3">
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-2">
                <h3 class="text-base font-semibold text-surface-950-50">
                  {detail.name}
                </h3>
                {#if detailSmart}
                  <span
                    data-custom-list-detail-smart-badge
                    class="rounded bg-surface-200-800 px-2 py-0.5 text-xs font-medium text-secondary-700-300"
                  >
                    Smart
                  </span>
                {/if}
              </div>
              {#if detail.description}
                <p class="mt-1 text-sm text-surface-700-300">
                  {detail.description}
                </p>
              {/if}
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                data-custom-list-print-checklist-btn
                disabled={checklistItems.length === 0}
                class="btn btn-xs min-h-8 gap-1 preset-tonal-surface"
                onclick={() => void handlePrintChecklist()}
              >
                <Printer size={12} aria-hidden="true" />
                <span>Print checklist</span>
              </button>
              <button
                type="button"
                data-custom-list-copy-checklist-btn
                disabled={checklistItems.length === 0}
                class="btn btn-xs min-h-8 gap-1 preset-tonal-surface"
                onclick={() => void handleCopyChecklist()}
              >
                <Copy size={12} aria-hidden="true" />
                <span>Copy checklist</span>
              </button>
              <button
                type="button"
                data-custom-list-copy-bibliography-btn
                disabled={detail.items.length === 0}
                class="btn btn-xs min-h-8 gap-1 preset-tonal-surface"
                onclick={() => void handleCopyBibliography()}
              >
                <Quote size={12} aria-hidden="true" />
                <span>Copy bibliography</span>
              </button>
              <ExportReferencesControl
                books={detail.items}
                exportName={detail.name}
                controlId={`custom-list-${detail.id}`}
                loadedCount={detail.items.length}
                totalCount={detail.item_count}
                partial={detail.item_count > detail.items.length}
                scopeNoun="list"
                includeCopyBibliography={false}
                compact
                triggerVariant="primary"
                onSuccess={(message) => {
                  actionError = "";
                  announce(message);
                }}
                onError={(message) => {
                  actionError = message;
                  announce(message);
                }}
              />
              {#if onFindSimilarList}
                <button
                  type="button"
                  data-custom-list-find-similar-button
                  disabled={detail.items.length === 0}
                  class="btn btn-xs min-h-8 gap-1 preset-tonal-primary"
                  onclick={() =>
                    detail &&
                    onFindSimilarList({
                      id: detail.id,
                      name: detail.name,
                      itemCount: detail.items.length,
                    })}
                >
                  <Sparkles size={12} aria-hidden="true" />
                  <span>Find similar</span>
                </button>
              {/if}
              <button
                type="button"
                data-custom-list-edit-button
                class="btn btn-xs min-h-8 gap-1 preset-tonal-surface"
                onclick={startEditingList}
              >
                <Pencil size={12} aria-hidden="true" />
                <span>{detailSmart ? "Edit rules" : "Edit"}</span>
              </button>
              {#if confirmingDelete}
                <button
                  type="button"
                  data-custom-list-delete-confirm
                  aria-disabled={deletePending}
                  aria-busy={deletePending}
                  class="btn btn-xs min-h-8 gap-1 preset-filled-error-500"
                  onclick={() => void handleDeleteList()}
                >
                  <Trash2 size={12} aria-hidden="true" />
                  <span>Confirm delete</span>
                </button>
                <button
                  type="button"
                  class="btn btn-xs min-h-8 preset-tonal-surface"
                  onclick={() => (confirmingDelete = false)}
                >
                  Cancel
                </button>
              {:else}
                <button
                  type="button"
                  data-custom-list-delete-button
                  class="btn btn-xs min-h-8 gap-1 preset-tonal-error"
                  onclick={() => (confirmingDelete = true)}
                >
                  <Trash2 size={12} aria-hidden="true" />
                  <span>Delete</span>
                </button>
              {/if}
            </div>
          </div>

          {#if detailSmart && detailRuleChips.length > 0}
            <div
              data-custom-list-rule-summary
              class="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-surface-100-900/60 px-3 py-2"
            >
              <div class="flex flex-wrap items-center gap-1.5">
                {#each detailRuleChips as chip (chip)}
                  <span class="rounded bg-surface-200-800 px-2 py-0.5 text-xs font-medium text-surface-800-200">
                    {chip}
                  </span>
                {/each}
              </div>
              <span class="text-xs text-surface-600-400">
                Updates automatically
              </span>
            </div>
          {/if}

          {#if !detailSmart && detail.items.length > 0}
            <div class="mb-3 flex flex-wrap items-center gap-3 text-xs text-surface-700-300">
              <label class="inline-flex min-h-10 cursor-pointer items-center gap-2">
                <input
                  type="checkbox"
                  data-custom-list-checklist-include-notes
                  class="checkbox size-6"
                  bind:checked={checklistIncludeNotes}
                />
                <span>Include personal notes in checklist</span>
              </label>
            </div>
          {/if}
        {/if}

        {#if detail.items.length === 0}
          <p class="text-sm text-surface-700-300">
            {#if detailSmart}
              No books match these rules yet. Adjust the rules or update books in your library.
            {:else}
              This list has no books yet. Use “Add to list” on any Shortlist or Reading History card.
            {/if}
          </p>
        {:else}
          <ol data-custom-list-items class="grid gap-2.5">
            {#each detail.items as item (item.id)}
              {const totalItems = $derived(detail.items.length)}
              {const posInputValue =
                $derived(item.id in positionDrafts
                  ? positionDrafts[item.id]
                  : `#${item.position}`)}
              {const noteEditing = $derived(editingItemNoteId === item.id)}
              <li
                data-custom-list-item={item.id}
                class="rounded-container bg-surface-500/10 p-3"
              >
                {#if detailSmart}
                  <div class="flex flex-wrap items-center justify-between gap-3">
                    <div class="min-w-0 flex-1">
                      <p class="text-sm font-semibold text-surface-950-50">
                        {item.title}
                      </p>
                      <p class="text-xs text-surface-700-300">
                        {item.author}
                        {#if item.rating !== null}
                          <span> · {item.rating}★</span>
                        {/if}
                      </p>
                      <div class="mt-1.5 flex flex-wrap items-center gap-2">
                        <span
                          class={`rounded-full px-2 py-0.5 text-xs font-medium ${
                            item.book_type === "read"
                              ? "preset-tonal-success"
                              : "preset-tonal-secondary"
                          }`}
                        >
                          {statusBadgeLabel(item)}
                        </span>
                        {#if item.book_format}
                          <span class="text-xs text-surface-600-400">
                            {formatBookFormatLabel(item.book_format)}
                          </span>
                        {/if}
                      </div>
                    </div>
                    <div class="shrink-0">
                      <CopyCitationControl
                        book={item}
                        controlId={`custom-list-item-${item.id}`}
                        compact
                        onSuccess={(message) => {
                          actionError = "";
                          announce(message);
                        }}
                        onError={(message) => {
                          actionError = message;
                          announce(message);
                        }}
                      />
                    </div>
                  </div>
                {:else}
                <div class="flex flex-wrap items-center justify-between gap-2 border-b border-surface-300-700/40 pb-2">
                  <div
                    data-list-reorder-bar={item.id}
                    class="flex items-center gap-1.5"
                  >
                    <input
                      data-list-position-input={item.id}
                      type="text"
                      inputmode="numeric"
                      aria-label={`List position for ${item.title}`}
                      class="input min-h-9 w-14 rounded-lg px-1.5 py-1 text-center text-sm font-semibold tabular-nums preset-tonal-surface focus-ring"
                      value={posInputValue}
                      readonly={pendingReorder}
                      aria-disabled={pendingReorder}
                      aria-busy={pendingReorder}
                      onfocus={(event) => {
                        if (pendingReorder) return;
                        positionDrafts = {
                          ...positionDrafts,
                          [item.id]: `#${item.position}`,
                        };
                        const inputEl = event.currentTarget;
                        requestAnimationFrame(() => inputEl.select());
                      }}
                      oninput={(event) => {
                        if (pendingReorder) return;
                        positionDrafts = {
                          ...positionDrafts,
                          [item.id]: event.currentTarget.value,
                        };
                        clearPositionError(item.id);
                      }}
                      onkeydown={(event) => {
                        if (pendingReorder) return;
                        if (event.key === "Enter") {
                          event.preventDefault();
                          commitPositionDraft(item);
                        } else if (event.key === "Escape") {
                          event.preventDefault();
                          clearPositionDraft(item.id);
                          clearPositionError(item.id);
                          event.currentTarget.blur();
                        }
                      }}
                      onblur={() => commitPositionDraft(item)}
                    />
                    <button
                      type="button"
                      data-list-move-top={item.id}
                      class="btn btn-icon min-h-9 min-w-9 rounded-lg preset-tonal-surface focus-ring"
                      aria-label={`Move ${item.title} to top`}
                      title="Move to top"
                      disabled={item.position <= 1}
                      aria-disabled={pendingReorder}
                      aria-busy={pendingReorder}
                      onclick={() => void updateItemPosition(item, 1, "top")}
                    >
                      <ArrowUpToLine size={16} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      data-list-move-up={item.id}
                      class="btn btn-icon min-h-9 min-w-9 rounded-lg preset-tonal-surface focus-ring"
                      aria-label={`Move ${item.title} up`}
                      title="Move up"
                      disabled={item.position <= 1}
                      aria-disabled={pendingReorder}
                      aria-busy={pendingReorder}
                      onclick={() =>
                        void updateItemPosition(item, item.position - 1, "up")}
                    >
                      <ChevronUp size={16} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      data-list-move-down={item.id}
                      class="btn btn-icon min-h-9 min-w-9 rounded-lg preset-tonal-surface focus-ring"
                      aria-label={`Move ${item.title} down`}
                      title="Move down"
                      disabled={item.position >= totalItems}
                      aria-disabled={pendingReorder}
                      aria-busy={pendingReorder}
                      onclick={() =>
                        void updateItemPosition(
                          item,
                          item.position + 1,
                          "down",
                        )}
                    >
                      <ChevronDown size={16} aria-hidden="true" />
                    </button>
                  </div>

                  <div class="flex items-center gap-1.5">
                    <span
                      class={`rounded-full px-2 py-0.5 text-xs font-medium ${
                        item.book_type === "read"
                          ? "preset-tonal-success"
                          : "preset-tonal-secondary"
                      }`}
                    >
                      {statusBadgeLabel(item)}
                    </span>
                    <CopyCitationControl
                      book={item}
                      controlId={`custom-list-item-${item.id}`}
                      compact
                      onSuccess={(message) => {
                        actionError = "";
                        announce(message);
                      }}
                      onError={(message) => {
                        actionError = message;
                        announce(message);
                      }}
                    />
                    <button
                      type="button"
                      data-list-item-edit-note={item.id}
                      aria-label={`Edit note for ${item.title}`}
                      class="btn btn-xs min-h-8 gap-1 preset-tonal-surface"
                      onclick={() => {
                        if (noteEditing) {
                          editingItemNoteId = null;
                        } else {
                          editingItemNoteId = item.id;
                          itemNoteDraft = item.note;
                          actionError = "";
                        }
                      }}
                    >
                      <NotebookPen size={12} aria-hidden="true" />
                      <span>{item.note ? "Edit note" : "Add note"}</span>
                    </button>
                    <button
                      type="button"
                      data-list-item-remove={item.id}
                      aria-label={`Remove ${item.title} from ${detail.name}`}
                      aria-disabled={removingItemId !== null}
                      aria-busy={removingItemId === item.id}
                      class="btn btn-xs min-h-8 gap-1 preset-tonal-error"
                      onclick={() => void removeItem(item)}
                    >
                      <Trash2 size={12} aria-hidden="true" />
                      <span>Remove</span>
                    </button>
                  </div>
                </div>

                {#if positionErrors[item.id]}
                  <p role="alert" class="mt-1.5 text-xs text-error-700-300">
                    {positionErrors[item.id]}
                  </p>
                {/if}

                <div class="mt-2">
                  <p class="text-sm font-semibold text-surface-950-50">
                    {item.title}
                  </p>
                  <p class="text-xs text-surface-700-300">
                    {item.author}
                    {#if item.rating !== null}
                      <span> · {item.rating}★</span>
                    {/if}
                  </p>
                </div>

                {#if item.note && !noteEditing}
                  <p
                    data-list-item-note={item.id}
                    class="mt-2 rounded-lg bg-surface-100-900/70 px-2.5 py-1.5 text-xs text-surface-800-200"
                  >
                    {item.note}
                  </p>
                {/if}

                {#if noteEditing}
                  <form
                    novalidate
                    data-list-item-note-form={item.id}
                    class="mt-2 grid gap-2"
                    onsubmit={(event) => {
                      event.preventDefault();
                      void saveItemNote(item);
                    }}
                  >
                    <label
                      for={`list-item-note-${item.id}`}
                      class="sr-only"
                    >
                      Personal note for {item.title}
                    </label>
                    <input
                      id={`list-item-note-${item.id}`}
                      data-list-item-note-input={item.id}
                      type="text"
                      maxlength={MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}
                      placeholder="Add a personal note for this book…"
                      bind:value={itemNoteDraft}
                      readonly={itemNotePending}
                      aria-busy={itemNotePending}
                      class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                    />
                    <div class="flex justify-end gap-1.5">
                      <button
                        type="button"
                        class="btn btn-xs min-h-8 preset-tonal-surface"
                        onclick={() => (editingItemNoteId = null)}
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        data-list-item-note-save={item.id}
                        aria-disabled={itemNotePending}
                        aria-busy={itemNotePending}
                        class="btn btn-xs min-h-8 gap-1 preset-filled-primary-500"
                      >
                        <Check size={12} aria-hidden="true" />
                        <span>Save note</span>
                      </button>
                    </div>
                  </form>
                {/if}
                {/if}
              </li>
            {/each}
          </ol>
        {/if}
      </div>
    {/if}
  {/if}

  {#if detail && checklistItems.length > 0}
    <PrintableChecklistSheet
      active={checklistPrintActive}
      source="custom-list"
      heading={detail.name}
      description={detail.description}
      filterSummary={checklistFilterSummary}
      items={checklistItems}
      numbered={!detailSmart}
      includeNotes={detailSmart ? false : checklistIncludeNotes}
    />
  {/if}
</section>
