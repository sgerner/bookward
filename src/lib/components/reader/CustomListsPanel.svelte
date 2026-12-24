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
    Sparkles,
    Trash2,
    X,
  } from "@lucide/svelte";
  import { onDestroy, tick } from "svelte";
  import CopyCitationControl from "#lib/components/reader/CopyCitationControl.svelte";
  import ExportReferencesControl from "#lib/components/reader/ExportReferencesControl.svelte";
  import PrintableChecklistSheet from "#lib/components/reader/PrintableChecklistSheet.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import {
    copyCitationText,
    formatBibliography,
  } from "#lib/citations.js";
  import { clientFetchErrorMessage, payloadErrorMessage } from "#lib/client-errors.js";
  import {
    MAX_CUSTOM_LIST_DESCRIPTION_LENGTH,
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    MAX_CUSTOM_LIST_NAME_LENGTH,
    normalizeCustomListDetail,
    parseListPositionInput,
    type CustomListDetail,
    type CustomListItem,
    type CustomListSummary,
  } from "#lib/custom-lists.js";
  import {
    buildCustomListChecklistItems,
    copyChecklistMarkdown,
    createChecklistPrintController,
    formatChecklistMarkdown,
  } from "#lib/printable-checklist.js";

  type Props = {
    lists: readonly CustomListSummary[];
    selectedListId: number | null;
    profileHeaders: Record<string, string>;
    onSelectList: (listId: number | null) => void;
    onListsChanged: () => Promise<void> | void;
    onFindSimilarList?: (list: {
      id: number;
      name: string;
      itemCount: number;
    }) => void;
    onClose?: () => void;
  };

  let {
    lists,
    selectedListId,
    profileHeaders,
    onSelectList,
    onListsChanged,
    onFindSimilarList,
    onClose,
  }: Props = $props();

  let detail = $state<CustomListDetail | null>(null);
  let detailLoading = $state(false);
  let detailError = $state("");
  let actionError = $state("");
  let announcement = $state("");
  let announcementSeq = $state(0);

  let showCreateForm = $state(false);
  let createName = $state("");
  let createDescription = $state("");
  let createPending = $state(false);

  let editingList = $state(false);
  let editName = $state("");
  let editDescription = $state("");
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

  const checklistItems = $derived(
    detail
      ? buildCustomListChecklistItems(detail.items, {
          includeNotes: checklistIncludeNotes,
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
      filterSummary: "Personal list · Manual order",
      items: checklistItems,
      includeNotes: checklistIncludeNotes,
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

    createPending = true;
    actionError = "";
    try {
      const response = await fetch("/api/lists", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ name: trimmedName, description: trimmedDesc }),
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
    editPending = true;
    actionError = "";
    try {
      const response = await fetch(`/api/lists/${detail.id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ name: trimmedName, description: trimmedDesc }),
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
  data-custom-lists-panel
  aria-label="Curated personal lists"
  class="mb-6 rounded-2xl border border-surface-300-700/70 bg-surface-50-950/90 p-4 shadow-sm sm:p-5"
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
      <ListOrdered size={18} class="text-primary-600-400" aria-hidden="true" />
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
      class="mb-3 rounded-xl border border-error-500/40 bg-error-500/10 px-3 py-2 text-xs font-medium text-error-700-300"
    >
      {actionError}
    </p>
  {/if}

  {#if showCreateForm}
    <form
      novalidate
      data-custom-lists-create-form
      class="mb-4 grid gap-3 rounded-xl border border-surface-300-700/60 bg-surface-100-900/60 p-3.5"
      onsubmit={handleCreateList}
    >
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
            placeholder="e.g. 2026 Favorite Sci-Fi"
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
    <p class="rounded-xl border border-dashed border-surface-300-700/70 p-4 text-sm text-surface-600-400">
      Create your first curated list to combine shortlisted books and finished reads in a custom order with personal notes.
    </p>
  {:else}
    <div
      role="group"
      aria-label="Select a personal list"
      class="mb-4 flex flex-wrap gap-2"
    >
      {#each lists as list (list.id)}
        {@const active = list.id === effectiveListId}
        <button
          type="button"
          data-custom-list-tab={list.id}
          aria-pressed={active}
          class={`btn btn-sm min-h-9 gap-1.5 border ${
            active
              ? "border-primary-500/60 preset-filled-primary-500"
              : "border-surface-300-700/60 preset-tonal-surface"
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
          <span class="rounded-full bg-surface-950/15 px-1.5 py-0.5 text-[11px] tabular-nums">
            {list.item_count}
          </span>
        </button>
      {/each}
    </div>

    {#if detailLoading && !detail}
      <p class="py-4 text-sm text-surface-600-400">Loading list…</p>
    {:else if detailError}
      <p role="alert" class="rounded-xl border border-error-500/40 bg-error-500/10 px-3 py-2 text-xs font-medium text-error-700-300">
        {detailError}
      </p>
    {:else if detail}
      <div
        data-custom-list-detail={detail.id}
        class="rounded-xl border border-surface-300-700/60 bg-surface-100-900/40 p-4"
      >
        {#if editingList}
          <form
            novalidate
            data-custom-list-edit-form
            class="mb-4 grid gap-3 rounded-xl border border-surface-300-700/60 bg-surface-50-950/70 p-3"
            onsubmit={handleSaveListMetadata}
          >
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
                <span>Save list</span>
              </button>
            </div>
          </form>
        {:else}
          <div class="mb-4 flex flex-wrap items-start justify-between gap-3 border-b border-surface-300-700/50 pb-3">
            <div class="min-w-0 flex-1">
              <h3 class="text-base font-semibold text-surface-950-50">
                {detail.name}
              </h3>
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
                <span>Edit</span>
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
          {#if detail.items.length > 0}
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
          <p class="text-sm text-surface-600-400">
            This list has no books yet. Use “Add to list” on any Shortlist or Reading History card.
          </p>
        {:else}
          <ol data-custom-list-items class="grid gap-2.5">
            {#each detail.items as item (item.id)}
              {@const totalItems = detail.items.length}
              {@const posInputValue =
                item.id in positionDrafts
                  ? positionDrafts[item.id]
                  : `#${item.position}`}
              {@const noteEditing = editingItemNoteId === item.id}
              <li
                data-custom-list-item={item.id}
                class="rounded-xl border border-surface-300-700/60 bg-surface-50-950/90 p-3"
              >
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
                      class={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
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
                  <p class="text-xs text-surface-600-400">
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
      filterSummary="Personal list · Manual order"
      items={checklistItems}
      numbered={true}
      includeNotes={checklistIncludeNotes}
    />
  {/if}
</section>
