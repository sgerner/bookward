<script lang="ts">
  import { tick } from "svelte";
  import {
    Check,
    ListPlus,
    NotebookPen,
    Plus,
    Trash2,
    X,
  } from "@lucide/svelte";
  import {
    findMemberInList,
    isSmartList,
    MAX_CUSTOM_LIST_DESCRIPTION_LENGTH,
    MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH,
    MAX_CUSTOM_LIST_NAME_LENGTH,
    type CustomListBookTarget,
    type CustomListSummary,
  } from "#lib/custom-lists.js";
  import { clientFetchErrorMessage, payloadErrorMessage } from "#lib/client-errors.js";

  type Props = {
    target: CustomListBookTarget;
    lists: readonly CustomListSummary[];
    profileHeaders: Record<string, string>;
    onListsChanged: () => Promise<void> | void;
    onOpenList?: (listId: number) => void;
  };

  let { target, lists, profileHeaders, onListsChanged, onOpenList }: Props = $props();

  let open = $state(false);
  let busyKey = $state<string | null>(null);
  let errorMessage = $state("");
  let noteDrafts = $state<Record<number, string>>({});
  let editingNoteListId = $state<number | null>(null);
  let showCreateForm = $state(false);
  let newListName = $state("");
  let newListDescription = $state("");
  let newItemNote = $state("");

  let manualLists = $derived(lists.filter((list) => !isSmartList(list)));

  let membershipListIds = $derived.by(() => {
    const ids: number[] = [];
    for (const list of manualLists) {
      if (findMemberInList(list, target)) {
        ids.push(list.id);
      }
    }
    return ids;
  });

  function isBusy() {
    return busyKey !== null;
  }

  async function restoreFocusIfLost(selector: string) {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    document.querySelector<HTMLElement>(selector)?.focus();
  }

  async function closeNoteEditor(listId: number) {
    editingNoteListId = null;
    errorMessage = "";
    await restoreFocusIfLost(
      `[data-custom-list-picker="${target.kind}-${target.id}"] [data-picker-edit-note="${listId}"]`,
    );
  }

  async function closeCreateForm() {
    showCreateForm = false;
    errorMessage = "";
    await restoreFocusIfLost(
      `[data-custom-list-picker="${target.kind}-${target.id}"] [data-picker-new-list-toggle]`,
    );
  }

  async function closePicker() {
    open = false;
    errorMessage = "";
    editingNoteListId = null;
    showCreateForm = false;
    await restoreFocusIfLost(
      `[data-add-to-list-trigger="${target.kind}-${target.id}"]`,
    );
  }

  function toggleOpen() {
    if (open) {
      void closePicker();
      return;
    }
    open = true;
    errorMessage = "";
  }

  function handleRootKeydown(event: KeyboardEvent) {
    if (
      !open ||
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (isBusy()) return;
    if (editingNoteListId !== null) {
      void closeNoteEditor(editingNoteListId);
      return;
    }
    if (showCreateForm) {
      void closeCreateForm();
      return;
    }
    void closePicker();
  }

  async function addBookToList(list: CustomListSummary) {
    if (isBusy()) return;
    busyKey = `add-${list.id}`;
    errorMessage = "";
    try {
      const body =
        target.kind === "candidate"
          ? { candidate_id: target.id, note: "" }
          : { read_id: target.id, note: "" };
      const response = await fetch(`/api/lists/${list.id}/items`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(body),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        errorMessage = payloadErrorMessage(
          payload,
          `Could not add ${target.title} to ${list.name}.`,
        );
        return;
      }
      await onListsChanged();
    } catch (error) {
      errorMessage = clientFetchErrorMessage(
        error,
        `Could not add ${target.title} to ${list.name}.`,
      );
    } finally {
      busyKey = null;
    }
  }

  async function removeBookFromList(list: CustomListSummary, itemId: number) {
    if (isBusy()) return;
    busyKey = `remove-${list.id}`;
    errorMessage = "";
    try {
      const response = await fetch(`/api/lists/${list.id}/items/${itemId}`, {
        method: "DELETE",
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        errorMessage = payloadErrorMessage(
          payload,
          `Could not remove ${target.title} from ${list.name}.`,
        );
        return;
      }
      if (editingNoteListId === list.id) {
        editingNoteListId = null;
      }
      await onListsChanged();
    } catch (error) {
      errorMessage = clientFetchErrorMessage(
        error,
        `Could not remove ${target.title} from ${list.name}.`,
      );
    } finally {
      busyKey = null;
    }
  }

  function startEditingNote(list: CustomListSummary, currentNote: string) {
    editingNoteListId = list.id;
    noteDrafts = { ...noteDrafts, [list.id]: currentNote };
    errorMessage = "";
  }

  async function saveNoteForList(list: CustomListSummary, itemId: number) {
    if (isBusy()) return;
    const draft = (noteDrafts[list.id] ?? "").trim();
    if (draft.length > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH) {
      errorMessage = `List item note must be ${MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH} characters or fewer.`;
      return;
    }
    busyKey = `note-${list.id}`;
    errorMessage = "";
    try {
      const response = await fetch(`/api/lists/${list.id}/items/${itemId}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ note: draft }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        errorMessage = payloadErrorMessage(
          payload,
          `Could not save note for ${target.title}.`,
        );
        return;
      }
      editingNoteListId = null;
      await onListsChanged();
    } catch (error) {
      errorMessage = clientFetchErrorMessage(
        error,
        `Could not save note for ${target.title}.`,
      );
    } finally {
      busyKey = null;
    }
  }

  async function createListAndAdd(event: SubmitEvent) {
    event.preventDefault();
    if (isBusy()) return;
    const trimmedName = newListName.trim();
    const trimmedDesc = newListDescription.trim();
    const trimmedNote = newItemNote.trim();
    if (!trimmedName) {
      errorMessage = "List name is required.";
      return;
    }
    if (trimmedName.length > MAX_CUSTOM_LIST_NAME_LENGTH) {
      errorMessage = `List name must be ${MAX_CUSTOM_LIST_NAME_LENGTH} characters or fewer.`;
      return;
    }
    if (trimmedDesc.length > MAX_CUSTOM_LIST_DESCRIPTION_LENGTH) {
      errorMessage = `List description must be ${MAX_CUSTOM_LIST_DESCRIPTION_LENGTH} characters or fewer.`;
      return;
    }
    if (trimmedNote.length > MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH) {
      errorMessage = `List item note must be ${MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH} characters or fewer.`;
      return;
    }

    busyKey = "create-and-add";
    errorMessage = "";
    try {
      const createRes = await fetch("/api/lists", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          name: trimmedName,
          description: trimmedDesc,
        }),
      });
      const createPayload = (await createRes.json().catch(() => ({}))) as {
        id?: number;
        message?: string;
        detail?: string;
      };
      if (!createRes.ok || typeof createPayload.id !== "number") {
        errorMessage = payloadErrorMessage(
          createPayload,
          "Custom list could not be created.",
        );
        return;
      }
      const addBody =
        target.kind === "candidate"
          ? { candidate_id: target.id, note: trimmedNote }
          : { read_id: target.id, note: trimmedNote };
      const addRes = await fetch(`/api/lists/${createPayload.id}/items`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(addBody),
      });
      const addPayload = (await addRes.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (!addRes.ok) {
        errorMessage = payloadErrorMessage(
          addPayload,
          "List was created, but the book could not be added.",
        );
        await onListsChanged();
        return;
      }
      newListName = "";
      newListDescription = "";
      newItemNote = "";
      showCreateForm = false;
      await onListsChanged();
    } catch (error) {
      errorMessage = clientFetchErrorMessage(
        error,
        "Custom list could not be created.",
      );
    } finally {
      busyKey = null;
    }
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
  data-custom-list-picker={`${target.kind}-${target.id}`}
  onkeydown={handleRootKeydown}
>
  <button
    type="button"
    data-add-to-list-trigger={`${target.kind}-${target.id}`}
    aria-expanded={open}
    aria-label={membershipListIds.length > 0
      ? `Add to list (${membershipListIds.length} active) for ${target.title}`
      : `Add ${target.title} to a list`}
    class={`btn btn-xs btn-reflow min-h-9 ${
      membershipListIds.length > 0
        ? "preset-tonal-primary"
        : "preset-tonal-surface"
    }`}
    onclick={toggleOpen}
  >
    <ListPlus size={13} aria-hidden="true" />
    <span>
      {membershipListIds.length > 0
        ? `Lists (${membershipListIds.length})`
        : "Add to list"}
    </span>
  </button>

  {#if open}
    <div
      data-custom-list-picker-panel={`${target.kind}-${target.id}`}
      class="mt-2 rounded-container bg-surface-500/10 p-3 text-xs"
    >
      <div class="mb-2 flex items-center justify-between gap-2">
        <span class="font-semibold text-surface-900-100">Curated lists</span>
        <button
          type="button"
          class="focus-ring inline-flex size-7 items-center justify-center rounded-md text-surface-700-300 hover:text-surface-950-50"
          aria-label={`Close list picker for ${target.title}`}
          onclick={toggleOpen}
        >
          <X size={13} aria-hidden="true" />
        </button>
      </div>

      {#if errorMessage}
        <p
          role="alert"
          data-custom-list-picker-error
          class="mb-2 rounded-container bg-error-500/10 px-2.5 py-1.5 text-xs font-medium text-error-700-300"
        >
          {errorMessage}
        </p>
      {/if}

      {#if manualLists.length === 0}
        <p class="mb-2 text-surface-700-300">
          No manual lists yet. Create one below to organize books across statuses.
        </p>
      {:else}
        <ul class="mb-2 grid gap-1.5">
          {#each manualLists as list (list.id)}
            {const member = $derived(findMemberInList(list, target))}
            {const noteOpen = $derived(editingNoteListId === list.id)}
            <li
              data-picker-list-row={list.id}
              class="rounded-container bg-surface-500/10 p-2"
            >
              <div class="flex flex-wrap items-center justify-between gap-1.5">
                <div class="min-w-0 flex-1">
                  {#if onOpenList}
                    <button
                      type="button"
                      class="focus-ring max-w-full truncate rounded text-left font-medium text-surface-900-100 hover:underline"
                      onclick={() => onOpenList(list.id)}
                    >
                      {list.name}
                    </button>
                  {:else}
                    <span class="block truncate font-medium text-surface-900-100">
                      {list.name}
                    </span>
                  {/if}
                  {#if member}
                    <span class="ml-1 text-xs text-primary-700-300">
                      #{member.position}
                    </span>
                  {/if}
                </div>
                <div class="flex items-center gap-1">
                  {#if member}
                    <button
                      type="button"
                      data-picker-edit-note={list.id}
                      aria-label={`Edit note for ${target.title} in ${list.name}`}
                      aria-disabled={isBusy()}
                      aria-busy={busyKey === `note-${list.id}`}
                      class="btn btn-xs min-h-7 gap-1 preset-tonal-surface"
                      onclick={() =>
                        noteOpen
                          ? (editingNoteListId = null)
                          : startEditingNote(list, member.note)}
                    >
                      <NotebookPen size={12} aria-hidden="true" />
                      <span>{member.note ? "Edit note" : "Note"}</span>
                    </button>
                    <button
                      type="button"
                      data-picker-remove-from-list={list.id}
                      aria-label={`Remove ${target.title} from ${list.name}`}
                      aria-disabled={isBusy()}
                      aria-busy={busyKey === `remove-${list.id}`}
                      class="btn btn-xs min-h-7 gap-1 preset-tonal-error"
                      onclick={() => void removeBookFromList(list, member.id)}
                    >
                      <Trash2 size={12} aria-hidden="true" />
                      <span>Remove</span>
                    </button>
                  {:else}
                    <button
                      type="button"
                      data-picker-add-to-list={list.id}
                      aria-label={`Add ${target.title} to ${list.name}`}
                      aria-disabled={isBusy()}
                      aria-busy={busyKey === `add-${list.id}`}
                      class="btn btn-xs min-h-7 gap-1 preset-tonal-primary"
                      onclick={() => void addBookToList(list)}
                    >
                      <Plus size={12} aria-hidden="true" />
                      <span>Add</span>
                    </button>
                  {/if}
                </div>
              </div>

              {#if member && member.note && !noteOpen}
                <p class="mt-1 text-xs italic text-surface-700-300">
                  “{member.note}”
                </p>
              {/if}

              {#if member && noteOpen}
                <form
                  novalidate
                  data-picker-note-form={list.id}
                  class="mt-2 grid gap-1.5"
                  onsubmit={(event) => {
                    event.preventDefault();
                    void saveNoteForList(list, member.id);
                  }}
                >
                  <label class="sr-only" for={`picker-note-${target.kind}-${target.id}-${list.id}`}>
                    Personal note for {target.title} in {list.name}
                  </label>
                  <input
                    id={`picker-note-${target.kind}-${target.id}-${list.id}`}
                    data-picker-note-input={list.id}
                    type="text"
                    maxlength={MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}
                    placeholder="Why this book belongs on the list…"
                    value={noteDrafts[list.id] ?? ""}
                    readonly={isBusy()}
                    aria-busy={busyKey === `note-${list.id}`}
                    class="input min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
                    oninput={(event) => {
                      if (isBusy()) return;
                      noteDrafts = {
                        ...noteDrafts,
                        [list.id]: event.currentTarget.value,
                      };
                    }}
                  />
                  <div class="flex justify-end gap-1.5">
                    <button
                      type="button"
                      class="btn btn-xs min-h-7 preset-tonal-surface"
                      onclick={() => void closeNoteEditor(list.id)}
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      data-picker-save-note={list.id}
                      aria-disabled={isBusy()}
                      aria-busy={busyKey === `note-${list.id}`}
                      class="btn btn-xs min-h-7 gap-1 preset-filled-primary-500"
                    >
                      <Check size={12} aria-hidden="true" />
                      <span>Save note</span>
                    </button>
                  </div>
                </form>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}

      {#if !showCreateForm}
        <button
          type="button"
          data-picker-new-list-toggle
          class="btn btn-xs min-h-8 w-full justify-center gap-1 preset-tonal-surface"
          onclick={() => {
            showCreateForm = true;
            errorMessage = "";
          }}
        >
          <Plus size={12} aria-hidden="true" />
          <span>New list</span>
        </button>
      {:else}
        <form
          novalidate
          data-picker-create-list-form
          class="grid gap-2 rounded-container bg-surface-500/10 p-2.5"
          onsubmit={createListAndAdd}
        >
          <div>
            <label
              class="mb-1 block text-xs font-medium text-surface-700-300"
              for={`new-list-name-${target.kind}-${target.id}`}
            >
              List name
            </label>
            <input
              id={`new-list-name-${target.kind}-${target.id}`}
              data-picker-new-list-name
              type="text"
              maxlength={MAX_CUSTOM_LIST_NAME_LENGTH}
              placeholder="e.g. 2026 Favorite Sci-Fi"
              bind:value={newListName}
              readonly={isBusy()}
              aria-busy={busyKey === "create-and-add"}
              class="input min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
            />
          </div>
          <div>
            <label
              class="mb-1 block text-xs font-medium text-surface-700-300"
              for={`new-list-desc-${target.kind}-${target.id}`}
            >
              Description (optional)
            </label>
            <input
              id={`new-list-desc-${target.kind}-${target.id}`}
              data-picker-new-list-description
              type="text"
              maxlength={MAX_CUSTOM_LIST_DESCRIPTION_LENGTH}
              placeholder="Theme or reading goal…"
              bind:value={newListDescription}
              readonly={isBusy()}
              class="input min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
            />
          </div>
          <div>
            <label
              class="mb-1 block text-xs font-medium text-surface-700-300"
              for={`new-list-note-${target.kind}-${target.id}`}
            >
              Note for this book (optional)
            </label>
            <input
              id={`new-list-note-${target.kind}-${target.id}`}
              data-picker-new-list-note
              type="text"
              maxlength={MAX_CUSTOM_LIST_ITEM_NOTE_LENGTH}
              placeholder="Personal note…"
              bind:value={newItemNote}
              readonly={isBusy()}
              class="input min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
            />
          </div>
          <div class="flex justify-end gap-1.5">
            <button
              type="button"
              class="btn btn-xs min-h-7 preset-tonal-surface"
              onclick={() => void closeCreateForm()}
            >
              Cancel
            </button>
            <button
              type="submit"
              data-picker-create-list-submit
              aria-disabled={isBusy()}
              aria-busy={busyKey === "create-and-add"}
              class="btn btn-xs min-h-7 gap-1 preset-filled-primary-500"
            >
              <Plus size={12} aria-hidden="true" />
              <span>Create &amp; add</span>
            </button>
          </div>
        </form>
      {/if}
    </div>
  {/if}
</div>
