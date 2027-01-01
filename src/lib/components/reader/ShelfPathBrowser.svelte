<script lang="ts">
  import { tick } from "svelte";
  import { Pencil, RefreshCw, ScanBarcode, X } from "@lucide/svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import { payloadErrorMessage } from "#lib/client-errors.js";
  import {
    buildShelfLocationTree,
    MAX_SHELF_LOCATION_LENGTH,
    parseShelfLocationPath,
    parseShelfLocationPayload,
    SHELF_FILTER_UNASSIGNED,
    SHELF_PATH_JOINER,
    type ShelfTreeNode,
  } from "#lib/shelf-acquisition.js";

  export type ShelfRenameResult = {
    from_path: string;
    to_path: string;
    include_descendants: boolean;
    updated_copies: number;
    updated_reads: number;
    updated_candidates: number;
    total_updated: number;
  };

  type Props = {
    scope: "history" | "shortlist";
    shelfLocations: readonly (string | null | undefined)[];
    activePath: string;
    activeMode: "substring" | "branch";
    profileHeaders?: Record<string, string>;
    onSelectPath: (path: string, mode: "branch" | "substring") => void;
    onRenamed?: (result: ShelfRenameResult) => void;
    onScanShelf?: (branchPath: string, opener: HTMLElement | null) => void;
  };

  let {
    scope,
    shelfLocations,
    activePath,
    activeMode,
    profileHeaders = {},
    onSelectPath,
    onRenamed = undefined,
    onScanShelf = undefined,
  }: Props = $props();

  let renameOpen = $state(false);
  let renameDraft = $state("");
  let renamePending = $state(false);
  let renameError = $state("");
  let browserSection = $state<HTMLElement | null>(null);
  let renameInput = $state<HTMLInputElement | null>(null);

  const tree = $derived(buildShelfLocationTree(shelfLocations));

  const isUnassignedActive = $derived(
    activePath.trim() === SHELF_FILTER_UNASSIGNED,
  );

  const selectedSegments = $derived(
    isUnassignedActive ? [] : parseShelfLocationPath(activePath),
  );

  const activeRoomNode = $derived.by((): ShelfTreeNode | null => {
    const target = selectedSegments[0]?.toLowerCase();
    if (!target) return null;
    return (
      tree.rooms.find((node) => node.label.toLowerCase() === target) ?? null
    );
  });

  const activeBookcaseNode = $derived.by((): ShelfTreeNode | null => {
    const target = selectedSegments[1]?.toLowerCase();
    if (!activeRoomNode || !target) return null;
    return (
      activeRoomNode.children.find(
        (node) => node.label.toLowerCase() === target,
      ) ?? null
    );
  });

  const activeShelfNode = $derived.by((): ShelfTreeNode | null => {
    const target = selectedSegments[2]?.toLowerCase();
    if (!activeBookcaseNode || !target) return null;
    return (
      activeBookcaseNode.children.find(
        (node) => node.label.toLowerCase() === target,
      ) ?? null
    );
  });

  const activeBranchNode = $derived(
    activeShelfNode ?? activeBookcaseNode ?? activeRoomNode,
  );

  const activeBranchPath = $derived(
    activeBranchNode
      ? activeBranchNode.path
      : selectedSegments.length > 0 && activeMode === "branch"
        ? selectedSegments.join(SHELF_PATH_JOINER)
        : "",
  );

  const activeBranchCount = $derived.by(() => {
    if (isUnassignedActive) return tree.unassignedCount;
    if (activeBranchNode) return activeBranchNode.count;
    return tree.totalAssignedCount + tree.unassignedCount;
  });

  const activeBranchLabel = $derived.by(() => {
    if (isUnassignedActive) return "Unassigned";
    if (activeBranchPath) return activeBranchPath;
    return "All shelves";
  });

  const canRenameActiveBranch = $derived(
    !isUnassignedActive && Boolean(activeBranchPath),
  );
  const canScanActiveBranch = $derived(
    !isUnassignedActive && Boolean(activeBranchPath) && Boolean(onScanShelf),
  );

  function selectNode(node: ShelfTreeNode) {
    renameOpen = false;
    renameError = "";
    if (
      activeMode === "branch" &&
      activePath.trim().toLowerCase() === node.path.toLowerCase()
    ) {
      if (node.level === 2 && activeBookcaseNode) {
        onSelectPath(activeBookcaseNode.path, "branch");
      } else if (node.level === 1 && activeRoomNode) {
        onSelectPath(activeRoomNode.path, "branch");
      } else {
        onSelectPath("", "substring");
      }
      return;
    }
    onSelectPath(node.path, "branch");
  }

  function selectUnassigned() {
    renameOpen = false;
    renameError = "";
    if (isUnassignedActive) {
      onSelectPath("", "substring");
      return;
    }
    onSelectPath(SHELF_FILTER_UNASSIGNED, "branch");
  }

  function focusLostToBody(): boolean {
    return !document.activeElement || document.activeElement === document.body;
  }

  async function focusInsideBrowser(
    resolveTarget: () => HTMLElement | null | undefined,
  ) {
    await tick();
    if (!focusLostToBody()) {
      return;
    }
    resolveTarget()?.focus();
  }

  async function restoreRenameTriggerFocus() {
    await focusInsideBrowser(
      () =>
        browserSection?.querySelector<HTMLElement>(
          "[data-shelf-browser-rename-trigger]",
        ) ??
        browserSection?.querySelector<HTMLElement>(
          "[data-shelf-browser-clear]",
        ) ??
        browserSection?.querySelector<HTMLElement>(
          "[data-shelf-browser-room], [data-shelf-browser-unassigned]",
        ),
    );
  }

  async function focusFirstTreeControl() {
    await focusInsideBrowser(
      () =>
        browserSection?.querySelector<HTMLElement>(
          "[data-shelf-browser-room]",
        ) ??
        browserSection?.querySelector<HTMLElement>(
          "[data-shelf-browser-unassigned]",
        ),
    );
  }

  async function clearSelection() {
    renameOpen = false;
    renameError = "";
    onSelectPath("", "substring");
    await focusFirstTreeControl();
  }

  async function openRename() {
    if (!activeBranchPath) return;
    renameDraft = activeBranchPath;
    renameError = "";
    renameOpen = true;
    await tick();
    if (renameOpen) {
      renameInput?.focus();
    }
  }

  async function cancelRename() {
    if (renamePending) return;
    renameOpen = false;
    renameError = "";
    await restoreRenameTriggerFocus();
  }

  function handleRenameKeydown(event: KeyboardEvent) {
    if (
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented ||
      renamePending
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    void cancelRename();
  }

  async function submitRename(event: SubmitEvent) {
    event.preventDefault();
    if (renamePending || !activeBranchPath) return;
    const parsed = parseShelfLocationPayload(renameDraft);
    if (!parsed.ok) {
      renameError = parsed.message;
      return;
    }
    const nextSegments = parseShelfLocationPath(parsed.value);
    if (nextSegments.length === 0) {
      renameError = "Enter a new shelf path.";
      return;
    }
    const nextPath = nextSegments.join(SHELF_PATH_JOINER);
    if (nextPath === activeBranchPath) {
      renameOpen = false;
      renameError = "";
      await restoreRenameTriggerFocus();
      return;
    }

    renamePending = true;
    renameError = "";
    let renamed = false;
    try {
      const response = await fetch("/api/shelf-locations/rename", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          from_path: activeBranchPath,
          to_path: nextPath,
          include_descendants: true,
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<
        ShelfRenameResult
      > & { message?: string; detail?: string };
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Shelf location rename could not be saved.",
          ),
        );
      }
      renameOpen = false;
      renamed = true;
      onRenamed?.({
        from_path: payload.from_path ?? activeBranchPath,
        to_path: payload.to_path ?? nextPath,
        include_descendants: Boolean(payload.include_descendants ?? true),
        updated_copies: Number(payload.updated_copies ?? 0),
        updated_reads: Number(payload.updated_reads ?? 0),
        updated_candidates: Number(payload.updated_candidates ?? 0),
        total_updated: Number(payload.total_updated ?? 0),
      });
    } catch (error) {
      renameError =
        error instanceof Error
          ? error.message
          : "Shelf location rename could not be saved.";
    } finally {
      renamePending = false;
    }
    if (renamed) {
      await restoreRenameTriggerFocus();
    }
  }
</script>

<section
  bind:this={browserSection}
  data-shelf-path-browser={scope}
  aria-label="Shelf browser"
  class="card mb-4 border border-surface-300-700 bg-surface-50-950 p-4"
>
  <div
    class="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-surface-200-800 pb-2.5"
  >
    <div class="flex flex-wrap items-center gap-2">
      <span
        data-shelf-browser-active-label={scope}
        class="text-sm font-semibold text-surface-950-50"
      >
        {activeBranchLabel}
      </span>
      {#if canRenameActiveBranch && !renameOpen}
        <button
          type="button"
          data-shelf-browser-rename-trigger={scope}
          class="btn btn-xs btn-reflow min-h-8 gap-1 preset-tonal-primary"
          onclick={() => void openRename()}
        >
          <Pencil size={13} aria-hidden="true" />
          <span>Rename</span>
        </button>
      {/if}
      {#if canScanActiveBranch && !renameOpen}
        <button
          type="button"
          data-shelf-browser-scan-trigger={scope}
          class="btn btn-xs btn-reflow min-h-8 gap-1 preset-tonal-secondary"
          onclick={(event) => onScanShelf?.(activeBranchPath, event.currentTarget)}
        >
          <ScanBarcode size={13} aria-hidden="true" />
          <span>Scan shelf</span>
        </button>
      {/if}
      {#if activePath.trim()}
        <button
          type="button"
          data-shelf-browser-clear={scope}
          class="btn btn-xs btn-reflow min-h-8 gap-1 preset-tonal-surface"
          onclick={() => void clearSelection()}
        >
          <X size={13} aria-hidden="true" />
          <span>Clear</span>
        </button>
      {/if}
    </div>
    <span
      data-shelf-browser-branch-count={scope}
      class="text-xs font-medium text-surface-700-300 tabular-nums"
    >
      {activeBranchCount} {activeBranchCount === 1 ? "book" : "books"}{activeBranchPath || isUnassignedActive ? " in branch" : " total"}
    </span>
  </div>

  {#if renameOpen && canRenameActiveBranch}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <form
      data-shelf-browser-rename-form={scope}
      class="mb-3 flex flex-wrap items-end gap-2 rounded-container bg-surface-500/10 p-3"
      onkeydown={handleRenameKeydown}
      onsubmit={(event) => void submitRename(event)}
    >
      <label class="block min-w-[min(100%,16rem)] flex-1 text-xs font-medium text-surface-800-200">
        <span>Rename “{activeBranchPath}” across your library</span>
        <input
          bind:this={renameInput}
          type="text"
          data-shelf-browser-rename-input={scope}
          maxlength={MAX_SHELF_LOCATION_LENGTH}
          placeholder="Room > Bookcase > Shelf"
          bind:value={renameDraft}
          readonly={renamePending}
          class="input mt-1 min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </label>
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="submit"
          data-shelf-browser-rename-save={scope}
          data-pending-trigger
          aria-disabled={renamePending}
          aria-busy={renamePending}
          class="btn btn-sm btn-reflow min-h-9 preset-filled-primary-500"
        >
          {#if renamePending}
            <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
          {/if}
          Save rename
        </button>
        <button
          type="button"
          data-shelf-browser-rename-cancel={scope}
          class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
          onclick={() => void cancelRename()}
        >
          Cancel
        </button>
      </div>
      {#if renameError}
        <div class="w-full">
          <InlineAlert size="sm" message={renameError} />
        </div>
      {/if}
    </form>
  {/if}

  {#if tree.rooms.length === 0 && tree.unassignedCount === 0}
    <p class="text-xs text-surface-700-300">
      No shelf locations recorded yet. Assign a shelf like “Living Room &gt; Bookcase A &gt; Shelf 1” to browse by room, bookcase, and shelf.
    </p>
  {:else}
    <div class="grid grid-cols-1 gap-4 md:grid-cols-3">
      <div class="space-y-1">
        <p class="px-2 pb-1 text-xs font-medium text-surface-700-300">Rooms</p>
        {#each tree.rooms as room (room.path)}
          <button
            type="button"
            data-shelf-browser-room={room.path}
            aria-pressed={activeRoomNode?.path.toLowerCase() === room.path.toLowerCase()}
            class={`flex min-h-9 w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
              activeRoomNode?.path.toLowerCase() === room.path.toLowerCase()
                ? "preset-tonal-primary font-semibold"
                : "text-surface-900-100 hover:bg-surface-200-800/60"
            }`}
            onclick={() => selectNode(room)}
          >
            <span class="truncate">{room.label}</span>
            <span class="shrink-0 tabular-nums opacity-80">{room.count}</span>
          </button>
        {/each}
        {#if tree.unassignedCount > 0}
          <button
            type="button"
            data-shelf-browser-unassigned={scope}
            aria-pressed={isUnassignedActive}
            class={`flex min-h-9 w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
              isUnassignedActive
                ? "preset-tonal-primary font-semibold"
                : "text-surface-700-300 hover:bg-surface-200-800/60"
            }`}
            onclick={selectUnassigned}
          >
            <span class="truncate">Unassigned</span>
            <span class="shrink-0 tabular-nums opacity-80">{tree.unassignedCount}</span>
          </button>
        {/if}
      </div>

      <div
        class="space-y-1 md:border-l md:border-surface-200-800 md:pl-4"
      >
        <p class="px-2 pb-1 text-xs font-medium text-surface-700-300">
          {#if activeRoomNode}
            Bookcases under {activeRoomNode.label}
          {:else}
            Bookcases
          {/if}
        </p>
        {#if activeRoomNode && activeRoomNode.children.length > 0}
          {#each activeRoomNode.children as bookcase (bookcase.path)}
            <button
              type="button"
              data-shelf-browser-bookcase={bookcase.path}
              aria-pressed={activeBookcaseNode?.path.toLowerCase() === bookcase.path.toLowerCase()}
              class={`flex min-h-9 w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                activeBookcaseNode?.path.toLowerCase() === bookcase.path.toLowerCase()
                  ? "preset-tonal-primary font-semibold"
                  : "text-surface-900-100 hover:bg-surface-200-800/60"
              }`}
              onclick={() => selectNode(bookcase)}
            >
              <span class="truncate">{bookcase.label}</span>
              <span class="shrink-0 tabular-nums opacity-80">{bookcase.count}</span>
            </button>
          {/each}
        {:else if activeRoomNode}
          <p class="px-2 py-1.5 text-xs text-surface-600-400">
            No nested bookcases under {activeRoomNode.label}.
          </p>
        {:else}
          <p class="px-2 py-1.5 text-xs text-surface-600-400">
            Select a room to view bookcases.
          </p>
        {/if}
      </div>

      <div
        class="space-y-1 md:border-l md:border-surface-200-800 md:pl-4"
      >
        <p class="px-2 pb-1 text-xs font-medium text-surface-700-300">
          {#if activeBookcaseNode}
            Shelves under {activeBookcaseNode.label}
          {:else}
            Shelves
          {/if}
        </p>
        {#if activeBookcaseNode && activeBookcaseNode.children.length > 0}
          {#each activeBookcaseNode.children as shelf (shelf.path)}
            <button
              type="button"
              data-shelf-browser-shelf={shelf.path}
              aria-pressed={activeShelfNode?.path.toLowerCase() === shelf.path.toLowerCase()}
              class={`flex min-h-9 w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                activeShelfNode?.path.toLowerCase() === shelf.path.toLowerCase()
                  ? "preset-tonal-primary font-semibold"
                  : "text-surface-900-100 hover:bg-surface-200-800/60"
              }`}
              onclick={() => selectNode(shelf)}
            >
              <span class="truncate">{shelf.label}</span>
              <span class="shrink-0 tabular-nums opacity-80">{shelf.count}</span>
            </button>
          {/each}
        {:else if activeBookcaseNode}
          <p class="px-2 py-1.5 text-xs text-surface-600-400">
            No nested shelves under {activeBookcaseNode.label}.
          </p>
        {:else}
          <p class="px-2 py-1.5 text-xs text-surface-600-400">
            Select a bookcase to view shelves.
          </p>
        {/if}
      </div>
    </div>
  {/if}
</section>
