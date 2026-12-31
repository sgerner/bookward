<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import {
    AlertTriangle,
    Archive,
    ArchiveRestore,
    ArrowDown,
    ArrowUp,
    BookOpen,
    Check,
    ChevronDown,
    LayoutGrid,
    List,
    ListChecks,
    Pencil,
    Plus,
    RefreshCw,
    Search,
    Sparkles,
    Trash,
    Trophy,
    X,
  } from "@lucide/svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import type {
    BingoGridSize,
    ChallengeShortlistOption,
    ChecklistFilterMode,
    ReadingChallenge,
    ReadingChallengeLayoutMode,
    ReadingChallengePrompt,
  } from "#lib/reading-challenges.js";
  import {
    buildChallengePromptSearchHref,
    isPromptInCompletedBingoLine,
    normalizeChallengeShortlistOptions,
    normalizeReadingChallenges,
  } from "#lib/reading-challenges.js";
  import type { ReadingHistoryItem } from "./types.js";

  let {
    challenges = [],
    shortlistBooks = [],
    readBooks = [],
    defaultYear = "",
    profileId,
    activeView,
    onChallengesUpdated,
    onSearchPrompt,
    onSuccess,
    onError,
  }: {
    challenges: ReadingChallenge[];
    shortlistBooks: ChallengeShortlistOption[];
    readBooks: readonly ReadingHistoryItem[];
    defaultYear?: string;
    profileId?: string | null;
    activeView: string;
    onChallengesUpdated?: (payload: {
      challenges: ReadingChallenge[];
      shortlistBooks?: ChallengeShortlistOption[];
    }) => void;
    onSearchPrompt?: (
      targetView: "saved" | "discover",
      promptTitle: string,
    ) => void;
    onSuccess?: (message: string) => void;
    onError?: (message: string) => void;
  } = $props();

  function handlePromptSearchClick(
    event: MouseEvent,
    targetView: "saved" | "discover",
    promptTitle: string,
  ) {
    if (
      !onSearchPrompt ||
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
    onSearchPrompt(targetView, promptTitle);
  }

  let sectionOpen = $state(false);
  let incompleteOnly = $state(false);
  let showArchived = $state(false);
  let createFormOpen = $state(false);
  let newTitle = $state("");
  let newYear = $state("");
  let newDescription = $state("");
  let newPromptsText = $state("");
  let newLayoutMode = $state<ReadingChallengeLayoutMode>("list");
  let newGridSize = $state<BingoGridSize>(5);
  let newFreeCenter = $state(true);
  let formError = $state("");
  let pendingKey = $state<string | null>(null);
  let bingoViewModes = $state<Record<number, "grid" | "list">>({});
  let checklistFilters = $state<Record<number, ChecklistFilterMode>>({});

  let editingChallengeId = $state<number | null>(null);
  let editChallengeTitle = $state("");
  let editChallengeYear = $state("");
  let editChallengeDescription = $state("");

  let editingPromptId = $state<number | null>(null);
  let editPromptTitle = $state("");

  let assigningPromptId = $state<number | null>(null);
  let assignShortlistId = $state("");
  let assignReadId = $state("");

  let newPromptDrafts = $state<Record<number, string>>({});

  const activeChallenges = $derived(challenges.filter((c) => !c.archived));
  const archivedChallenges = $derived(challenges.filter((c) => c.archived));
  const visibleChallenges = $derived(
    showArchived ? challenges : activeChallenges,
  );

  const summaryCounts = $derived.by(() => {
    let total = 0;
    let completed = 0;
    for (const c of activeChallenges) {
      total += c.total_prompts;
      completed += c.completed_prompts;
    }
    return {
      activeCount: activeChallenges.length,
      total,
      completed,
    };
  });

  function openCreateForm() {
    formError = "";
    newTitle = "";
    newYear = defaultYear;
    newDescription = "";
    newPromptsText = "";
    newLayoutMode = "list";
    newGridSize = 5;
    newFreeCenter = true;
    createFormOpen = true;
    sectionOpen = true;
  }

  function getChallengeViewMode(challenge: ReadingChallenge): "grid" | "list" {
    if (challenge.layout_mode !== "bingo" || !challenge.grid_size) return "list";
    return bingoViewModes[challenge.id] ?? "grid";
  }

  function toggleBingoViewMode(challengeId: number) {
    const current = bingoViewModes[challengeId] ?? "grid";
    bingoViewModes = {
      ...bingoViewModes,
      [challengeId]: current === "grid" ? "list" : "grid",
    };
  }

  function hasDuplicateBooks(challenge: ReadingChallenge): boolean {
    return (
      challenge.duplicate_read_ids.length > 0 ||
      challenge.duplicate_candidate_ids.length > 0
    );
  }

  function wouldDuplicateInChallenge(
    challenge: ReadingChallenge,
    promptId: number,
    selectedShortlistId: string,
    selectedReadId: string,
  ): boolean {
    if (challenge.layout_mode !== "bingo") return false;
    const candId = selectedShortlistId ? Number(selectedShortlistId) : null;
    const readId = selectedReadId ? Number(selectedReadId) : null;
    return challenge.prompts.some(
      (p) =>
        p.id !== promptId &&
        ((candId !== null && p.candidate_id === candId) ||
          (readId !== null && p.read_id === readId)),
    );
  }

  function startEditChallenge(challenge: ReadingChallenge) {
    formError = "";
    editingChallengeId = challenge.id;
    editChallengeTitle = challenge.title;
    editChallengeYear = challenge.year ?? "";
    editChallengeDescription = challenge.description;
  }

  function startEditPrompt(
    prompt: ReadingChallengePrompt,
    layoutMode: ReadingChallengeLayoutMode = "list",
  ) {
    formError = "";
    editingPromptId = prompt.id;
    if (layoutMode === "checklist") {
      const displayTitle = prompt.target_title ?? prompt.title;
      editPromptTitle = prompt.target_author
        ? `${displayTitle} - ${prompt.target_author}`
        : displayTitle;
    } else {
      editPromptTitle = prompt.title;
    }
  }

  function getChecklistFilter(challengeId: number): ChecklistFilterMode {
    return checklistFilters[challengeId] ?? "all";
  }

  function setChecklistFilter(challengeId: number, filter: ChecklistFilterMode) {
    checklistFilters = { ...checklistFilters, [challengeId]: filter };
  }

  function filteredChecklistPrompts(
    challenge: ReadingChallenge,
    filter: ChecklistFilterMode = getChecklistFilter(challenge.id),
  ): ReadingChallengePrompt[] {
    return challenge.prompts.filter((prompt) => {
      if (filter === "read") return prompt.completed;
      if (filter === "owned") return prompt.owned;
      if (filter === "shortlisted") return prompt.status === "planned";
      if (filter === "missing") return prompt.status === "missing";
      return incompleteOnly ? !prompt.completed : true;
    });
  }

  function startAssignPrompt(prompt: ReadingChallengePrompt) {
    formError = "";
    if (assigningPromptId === prompt.id) {
      assigningPromptId = null;
      return;
    }
    assigningPromptId = prompt.id;
    assignShortlistId = prompt.candidate_id ? String(prompt.candidate_id) : "";
    assignReadId = prompt.read_id ? String(prompt.read_id) : "";
  }

  function filteredPrompts(challenge: ReadingChallenge): ReadingChallengePrompt[] {
    if (!incompleteOnly) return challenge.prompts;
    return challenge.prompts.filter((prompt) => !prompt.completed);
  }

  function reorderedIds(
    prompts: readonly ReadingChallengePrompt[],
    index: number,
    delta: -1 | 1,
  ): string {
    const nextIndex = index + delta;
    if (nextIndex < 0 || nextIndex >= prompts.length) {
      return prompts.map((p) => p.id).join(",");
    }
    const copy = prompts.map((p) => p.id);
    const [moved] = copy.splice(index, 1);
    copy.splice(nextIndex, 0, moved);
    return copy.join(",");
  }

  function createSubmitEnhance(
    key: string,
    afterSuccess?: () => void,
  ): SubmitFunction {
    return ({ cancel }) => {
      if (pendingKey !== null) {
        cancel();
        return;
      }
      formError = "";
      pendingKey = key;
      return async ({ result }) => {
        pendingKey = null;
        if (result.type === "success") {
          const data = result.data as
            | {
                message?: string;
                delta?: {
                  readingChallenges?: unknown;
                  challengeShortlistBooks?: unknown;
                };
              }
            | undefined;
          if (Array.isArray(data?.delta?.readingChallenges)) {
            onChallengesUpdated?.({
              challenges: normalizeReadingChallenges(
                data.delta.readingChallenges,
              ),
              ...(Array.isArray(data.delta.challengeShortlistBooks)
                ? {
                    shortlistBooks: normalizeChallengeShortlistOptions(
                      data.delta.challengeShortlistBooks,
                    ),
                  }
                : {}),
            });
          }
          afterSuccess?.();
          if (typeof data?.message === "string" && data.message) {
            onSuccess?.(data.message);
          }
        } else if (result.type === "failure") {
          const data = result.data as { message?: string } | undefined;
          const err = data?.message || "Could not update reading challenge.";
          formError = err;
          onError?.(err);
        } else if (result.type === "error") {
          const err = "Could not update reading challenge.";
          formError = err;
          onError?.(err);
        }
      };
    };
  }
</script>

<div
  data-reading-challenges-section
  class="mt-4 border-t border-surface-300-700/40 pt-4"
>
  <div class="flex flex-wrap items-center justify-between gap-2">
    <div class="flex min-w-0 flex-wrap items-center gap-2">
      <ListChecks size={15} class="shrink-0 text-primary-700-300" aria-hidden="true" />
      <h3 class="text-sm font-semibold text-surface-950-50">Reading challenges</h3>
      {#if summaryCounts.activeCount > 0}
        <span
          class="rounded-full bg-surface-200-800 px-2 py-0.5 text-xs text-surface-700-300 tabular-nums"
          data-reading-challenges-summary
        >
          {summaryCounts.completed} / {summaryCounts.total} prompts · {summaryCounts.activeCount} {summaryCounts.activeCount === 1 ? "challenge" : "challenges"}
        </span>
      {:else}
        <span class="text-xs text-surface-700-300">
          Organize personal reading around themed prompts
        </span>
      {/if}
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <button
        type="button"
        data-new-challenge-toggle
        class="btn btn-xs btn-reflow min-h-9 preset-tonal-primary"
        onclick={() => {
          if (createFormOpen) {
            createFormOpen = false;
          } else {
            openCreateForm();
          }
        }}
      >
        <Plus size={14} aria-hidden="true" />
        <span>New challenge</span>
      </button>
      <button
        type="button"
        id="reading-challenges-toggle"
        data-reading-challenges-toggle
        class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
        aria-expanded={sectionOpen}
        aria-controls="reading-challenges-body"
        onclick={() => (sectionOpen = !sectionOpen)}
      >
        <span>{sectionOpen ? "Hide challenges" : "Show challenges"}</span>
        <ChevronDown
          size={14}
          aria-hidden="true"
          class={sectionOpen
            ? "rotate-180 transition-transform"
            : "transition-transform"}
        />
      </button>
    </div>
  </div>

  {#if sectionOpen}
    <div id="reading-challenges-body" class="mt-3 space-y-3">
      {#if formError}
        <InlineAlert message={formError} />
      {/if}

      {#if createFormOpen}
        <form
          method="POST"
          action="?/createReadingChallenge"
          novalidate
          {@attach enhance(createSubmitEnhance("create-challenge", () => {
            createFormOpen = false;
            newTitle = "";
            newYear = "";
            newDescription = "";
            newPromptsText = "";
            newLayoutMode = "list";
            newGridSize = 5;
            newFreeCenter = true;
          }))}
          data-create-challenge-form
          class="space-y-3 rounded-container bg-surface-500/10 p-3"
        >
          <ProfileField {profileId} view={activeView} />
          <div class="grid grid-cols-1 gap-2.5 sm:grid-cols-4">
            <div class="flex flex-col gap-1 sm:col-span-3">
              <label for="new-challenge-title" class="text-xs font-medium text-surface-700-300">
                Challenge title
              </label>
              <input
                id="new-challenge-title"
                name="title"
                type="text"
                required
                maxlength="120"
                placeholder="e.g. 2026 Speculative Bingo"
                class="input input-sm min-h-9"
                bind:value={newTitle}
              />
            </div>
            <div class="flex flex-col gap-1">
              <label for="new-challenge-year" class="text-xs font-medium text-surface-700-300">
                Year (optional)
              </label>
              <input
                id="new-challenge-year"
                name="year"
                type="text"
                inputmode="numeric"
                maxlength="4"
                placeholder="2026"
                class="input input-sm min-h-9"
                bind:value={newYear}
              />
            </div>
          </div>
          <div class="flex flex-col gap-1">
            <label for="new-challenge-description" class="text-xs font-medium text-surface-700-300">
              Short description (optional)
            </label>
            <input
              id="new-challenge-description"
              name="description"
              type="text"
              maxlength="500"
              placeholder="Themed reading goals for the year"
              class="input input-sm min-h-9"
              bind:value={newDescription}
            />
          </div>
          <div class="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <div class="flex flex-col gap-1">
              <label for="new-challenge-layout" class="text-xs font-medium text-surface-700-300">
                Challenge format
              </label>
              <select
                id="new-challenge-layout"
                name="layout_mode"
                data-new-challenge-layout
                class="select select-sm min-h-9 text-xs"
                bind:value={newLayoutMode}
              >
                <option value="list">Prompt list</option>
                <option value="bingo">Bingo board</option>
                <option value="checklist">Fixed book checklist</option>
              </select>
            </div>
            {#if newLayoutMode === "bingo"}
              <div class="flex flex-col gap-1">
                <label for="new-challenge-grid-size" class="text-xs font-medium text-surface-700-300">
                  Board size
                </label>
                <select
                  id="new-challenge-grid-size"
                  name="grid_size"
                  data-new-challenge-grid-size
                  class="select select-sm min-h-9 text-xs"
                  bind:value={newGridSize}
                >
                  <option value={3}>3×3 (9 squares)</option>
                  <option value={4}>4×4 (16 squares)</option>
                  <option value={5}>5×5 (25 squares)</option>
                </select>
              </div>
              <div class="flex flex-col justify-end gap-1">
                {#if newGridSize === 3 || newGridSize === 5}
                  <label
                    for="new-challenge-free-center"
                    class="inline-flex min-h-9 cursor-pointer items-center gap-2 text-xs font-medium text-surface-800-200"
                  >
                    <input
                      id="new-challenge-free-center"
                      name="free_center"
                      type="checkbox"
                      value="1"
                      data-new-challenge-free-center
                      class="size-4 rounded border-surface-400-600"
                      bind:checked={newFreeCenter}
                    />
                    <span>Center free space</span>
                  </label>
                {:else}
                  <p class="min-h-9 py-2 text-xs text-surface-700-300">
                    4×4 boards do not have a center square.
                  </p>
                {/if}
              </div>
            {/if}
          </div>
          <div class="flex flex-col gap-1">
            <label for="new-challenge-prompts" class="text-xs font-medium text-surface-700-300">
              {newLayoutMode === "bingo"
                ? `Square prompts (optional, one per line — auto-fills to ${newGridSize * newGridSize} squares)`
                : newLayoutMode === "checklist"
                  ? "Books to track (optional, one per line — Title | Author, Title - Author, or Title by Author)"
                  : "Initial prompts (optional, one per line)"}
            </label>
            <textarea
              id="new-challenge-prompts"
              name="prompts"
              rows="3"
              placeholder={newLayoutMode === "checklist"
                ? "The Left Hand of Darkness | Ursula K. Le Guin\nDune - Frank Herbert\nHyperion by Dan Simmons"
                : "A book in translation\nA debut novel\nA novella under 200 pages"}
              class="textarea text-xs"
              bind:value={newPromptsText}
            ></textarea>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="submit"
              data-create-challenge-submit
              class="btn btn-xs min-h-9 preset-filled-primary-500"
              aria-disabled={pendingKey !== null || undefined}
              aria-busy={pendingKey === "create-challenge" || undefined}
            >
              {#if pendingKey === "create-challenge"}
                <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
              {:else}
                <Check size={13} aria-hidden="true" />
              {/if}
              <span>Create challenge</span>
            </button>
            <button
              type="button"
              class="btn btn-xs min-h-9 preset-tonal-surface"
              onclick={() => (createFormOpen = false)}
            >
              Cancel
            </button>
          </div>
        </form>
      {/if}

      {#if challenges.length > 0}
        <div class="flex flex-wrap items-center justify-between gap-2">
          <label
            class="inline-flex min-h-9 cursor-pointer items-center gap-2 text-xs font-medium text-surface-800-200"
          >
            <input
              type="checkbox"
              data-incomplete-prompts-filter
              class="size-4 rounded border-surface-400-600"
              bind:checked={incompleteOnly}
            />
            <span>Incomplete prompts only</span>
          </label>
          {#if archivedChallenges.length > 0}
            <label
              class="inline-flex min-h-9 cursor-pointer items-center gap-2 text-xs text-surface-700-300"
            >
              <input
                type="checkbox"
                data-show-archived-challenges
                class="size-4 rounded border-surface-400-600"
                bind:checked={showArchived}
              />
              <span>Show archived ({archivedChallenges.length})</span>
            </label>
          {/if}
        </div>
      {/if}

      {#if visibleChallenges.length === 0}
        <p class="text-xs text-surface-700-300">
          {challenges.length === 0
            ? "No reading challenges yet. Create one to plan shortlisted books against themed prompts."
            : "All challenges are archived. Toggle 'Show archived' to view them."}
        </p>
      {:else}
        <div class="space-y-3">
          {#each visibleChallenges as challenge (challenge.id)}
            {const isChecklist = $derived(challenge.layout_mode === "checklist")}
            {const activeChecklistFilter = $derived(getChecklistFilter(challenge.id))}
            {const shownPrompts = $derived(
              isChecklist
                ? filteredChecklistPrompts(challenge, activeChecklistFilter)
                : filteredPrompts(challenge),
            )}
            {const isBingo = $derived(challenge.layout_mode === "bingo" && challenge.grid_size !== null)}
            {const viewMode = $derived(getChallengeViewMode(challenge))}
            {const editingGridPrompt =
              $derived(isBingo && viewMode === "grid" && editingPromptId !== null
                ? challenge.prompts.find((p) => p.id === editingPromptId) ?? null
                : null)}
            {const assigningGridPrompt =
              $derived(isBingo && viewMode === "grid" && assigningPromptId !== null
                ? challenge.prompts.find((p) => p.id === assigningPromptId) ?? null
                : null)}
            {const percent =
              $derived(challenge.total_prompts > 0
                ? Math.min(
                    100,
                    (challenge.completed_prompts / challenge.total_prompts) * 100,
                  )
                : 0)}
            <div
              data-reading-challenge-card={challenge.id}
              class="space-y-2.5 rounded-container bg-surface-500/10 p-3"
            >
              {#if editingChallengeId === challenge.id}
                <form
                  method="POST"
                  action="?/updateReadingChallenge"
                  novalidate
                  {@attach enhance(createSubmitEnhance(`edit-challenge-${challenge.id}`, () => {
                    editingChallengeId = null;
                  }))}
                  class="space-y-2"
                >
                  <ProfileField {profileId} view={activeView} />
                  <input type="hidden" name="challenge_id" value={challenge.id} />
                  <div class="grid grid-cols-1 gap-2 sm:grid-cols-4">
                    <input
                      type="text"
                      name="title"
                      required
                      maxlength="120"
                      aria-label="Challenge title"
                      class="input input-sm min-h-9 sm:col-span-3"
                      bind:value={editChallengeTitle}
                    />
                    <input
                      type="text"
                      name="year"
                      inputmode="numeric"
                      maxlength="4"
                      placeholder="Year"
                      aria-label="Challenge year"
                      class="input input-sm min-h-9"
                      bind:value={editChallengeYear}
                    />
                  </div>
                  <input
                    type="text"
                    name="description"
                    maxlength="500"
                    placeholder="Short description"
                    aria-label="Challenge description"
                    class="input input-sm min-h-9 w-full"
                    bind:value={editChallengeDescription}
                  />
                  <div class="flex flex-wrap items-center gap-2">
                    <button
                      type="submit"
                      class="btn btn-xs min-h-8 preset-filled-primary-500"
                      aria-disabled={pendingKey !== null || undefined}
                      aria-busy={pendingKey === `edit-challenge-${challenge.id}` || undefined}
                    >
                      Save
                    </button>
                    <button
                      type="button"
                      class="btn btn-xs min-h-8 preset-tonal-surface"
                      onclick={() => (editingChallengeId = null)}
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              {:else}
                <div class="flex flex-wrap items-start justify-between gap-2">
                  <div class="min-w-0 flex-1 space-y-1">
                    <div class="flex flex-wrap items-center gap-1.5">
                      <h4 class="text-sm font-semibold text-surface-950-50">
                        {challenge.title}
                      </h4>
                      {#if isBingo && challenge.grid_size}
                        <span
                          class="rounded bg-secondary-500/20 px-1.5 py-0.5 text-xs font-medium text-secondary-700-300"
                          data-bingo-layout-badge={challenge.id}
                        >
                          {challenge.grid_size}×{challenge.grid_size} Bingo
                        </span>
                      {:else if isChecklist}
                        <span
                          class="rounded-full bg-surface-200-800 px-2 py-0.5 text-xs font-medium text-surface-700-300"
                          data-checklist-layout-badge={challenge.id}
                        >
                          Fixed book checklist
                        </span>
                      {/if}
                      {#if challenge.bingo?.blackout}
                        <span
                          class="inline-flex items-center gap-1 rounded bg-success-500/20 px-1.5 py-0.5 text-xs font-semibold text-success-700-300"
                          data-bingo-blackout-badge={challenge.id}
                        >
                          <Trophy size={11} aria-hidden="true" />
                          <span>Blackout!</span>
                        </span>
                      {:else if challenge.bingo && challenge.bingo.total_bingos > 0}
                        <span
                          class="inline-flex items-center gap-1 rounded bg-primary-500/20 px-1.5 py-0.5 text-xs font-semibold text-primary-700-300 tabular-nums"
                          data-bingo-count-badge={challenge.id}
                        >
                          <Trophy size={11} aria-hidden="true" />
                          <span>
                            {challenge.bingo.total_bingos} {challenge.bingo.total_bingos === 1 ? "bingo" : "bingos"}
                          </span>
                        </span>
                      {/if}
                      {#if challenge.year}
                        <span class="rounded bg-surface-200-800 px-1.5 py-0.5 text-xs font-medium text-surface-700-300">
                          {challenge.year}
                        </span>
                      {/if}
                      {#if challenge.archived}
                        <span class="rounded bg-warning-500/20 px-1.5 py-0.5 text-xs font-medium text-warning-700-300">
                          Archived
                        </span>
                      {/if}
                    </div>
                    {#if challenge.description}
                      <p class="text-xs text-surface-700-300">
                        {challenge.description}
                      </p>
                    {/if}
                  </div>
                  <div class="flex flex-wrap items-center gap-1">
                    {#if isBingo}
                      <button
                        type="button"
                        data-bingo-view-toggle={challenge.id}
                        class="btn btn-xs min-h-8 preset-tonal-surface"
                        aria-label={viewMode === "grid"
                          ? `Switch ${challenge.title} to compact list view`
                          : `Switch ${challenge.title} to bingo grid view`}
                        onclick={() => toggleBingoViewMode(challenge.id)}
                      >
                        {#if viewMode === "grid"}
                          <List size={13} aria-hidden="true" />
                          <span>List view</span>
                        {:else}
                          <LayoutGrid size={13} aria-hidden="true" />
                          <span>Grid view</span>
                        {/if}
                      </button>
                    {/if}
                    <button
                      type="button"
                      class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface"
                      aria-label={`Edit challenge ${challenge.title}`}
                      title="Edit challenge"
                      onclick={() => startEditChallenge(challenge)}
                    >
                      <Pencil size={13} aria-hidden="true" />
                    </button>
                    <form
                      method="POST"
                      action="?/updateReadingChallenge"
                      {@attach enhance(createSubmitEnhance(`archive-challenge-${challenge.id}`))}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="challenge_id" value={challenge.id} />
                      <input
                        type="hidden"
                        name="archived"
                        value={challenge.archived ? "0" : "1"}
                      />
                      <button
                        type="submit"
                        class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface"
                        aria-label={challenge.archived
                          ? `Restore challenge ${challenge.title}`
                          : `Archive challenge ${challenge.title}`}
                        title={challenge.archived ? "Restore challenge" : "Archive challenge"}
                        aria-disabled={pendingKey !== null || undefined}
                        aria-busy={pendingKey === `archive-challenge-${challenge.id}` || undefined}
                      >
                        {#if challenge.archived}
                          <ArchiveRestore size={13} aria-hidden="true" />
                        {:else}
                          <Archive size={13} aria-hidden="true" />
                        {/if}
                      </button>
                    </form>
                    <form
                      method="POST"
                      action="?/deleteReadingChallenge"
                      {@attach enhance(createSubmitEnhance(`delete-challenge-${challenge.id}`))}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="challenge_id" value={challenge.id} />
                      <button
                        type="submit"
                        class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-error"
                        aria-label={`Delete challenge ${challenge.title}`}
                        title="Delete challenge"
                        aria-disabled={pendingKey !== null || undefined}
                        aria-busy={pendingKey === `delete-challenge-${challenge.id}` || undefined}
                      >
                        <Trash size={13} aria-hidden="true" />
                      </button>
                    </form>
                  </div>
                </div>

                <div class="space-y-1.5">
                  {#if isChecklist}
                    <div
                      role="progressbar"
                      aria-label={`${challenge.title} progress`}
                      aria-valuenow={challenge.completed_prompts}
                      aria-valuemin={0}
                      aria-valuemax={Math.max(1, challenge.total_prompts)}
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                    >
                      <div
                        class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                        style={`width: ${percent.toFixed(1)}%`}
                      ></div>
                    </div>
                    <p
                      class="text-xs font-medium text-surface-700-300 tabular-nums"
                      data-challenge-progress-label={challenge.id}
                    >
                      {challenge.completed_prompts} / {challenge.total_prompts} Read · {challenge.planned_prompts} Shortlisted · {challenge.missing_prompts} Missing · {challenge.owned_prompts} Owned
                    </p>
                    <div
                      class="flex flex-wrap items-center gap-1.5 border-b border-surface-300-700/40 pb-2.5 pt-1"
                      data-checklist-filters={challenge.id}
                      role="group"
                      aria-label={`Filter ${challenge.title} books`}
                    >
                      {#each [
                        { key: "all" as const, label: `All (${challenge.total_prompts})` },
                        { key: "read" as const, label: `Read (${challenge.completed_prompts})` },
                        { key: "owned" as const, label: `Owned (${challenge.owned_prompts})` },
                        { key: "shortlisted" as const, label: `Shortlisted (${challenge.planned_prompts})` },
                        { key: "missing" as const, label: `Missing (${challenge.missing_prompts})` },
                      ] as chip (chip.key)}
                        <button
                          type="button"
                          data-checklist-filter={chip.key}
                          aria-pressed={activeChecklistFilter === chip.key}
                          class={`btn btn-xs min-h-7 rounded-full px-2.5 text-xs tabular-nums ${
                            activeChecklistFilter === chip.key
                              ? "preset-filled-primary-500"
                              : "preset-tonal-surface"
                          }`}
                          onclick={() => setChecklistFilter(challenge.id, chip.key)}
                        >
                          {chip.label}
                        </button>
                      {/each}
                    </div>
                  {:else}
                    <div class="flex flex-wrap items-baseline justify-between gap-2 text-xs">
                      <span
                        class="font-medium text-surface-700-300 tabular-nums"
                        data-challenge-progress-label={challenge.id}
                      >
                        {#if isBingo && challenge.bingo}
                          {challenge.completed_prompts} / {challenge.total_prompts} squares completed · {challenge.bingo.total_bingos} {challenge.bingo.total_bingos === 1 ? "bingo" : "bingos"}{#if challenge.bingo.blackout} · Blackout{/if}
                        {:else}
                          {challenge.completed_prompts} / {challenge.total_prompts} {challenge.total_prompts === 1 ? "prompt" : "prompts"} completed
                        {/if}
                      </span>
                      {#if challenge.planned_prompts > 0}
                        <span class="text-xs text-surface-700-300 tabular-nums">
                          {challenge.planned_prompts} planned from Shortlist
                        </span>
                      {/if}
                    </div>
                    <div
                      role="progressbar"
                      aria-label={`${challenge.title} progress`}
                      aria-valuenow={challenge.completed_prompts}
                      aria-valuemin={0}
                      aria-valuemax={Math.max(1, challenge.total_prompts)}
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                    >
                      <div
                        class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                        style={`width: ${percent.toFixed(1)}%`}
                      ></div>
                    </div>
                  {/if}
                  {#if isBingo && hasDuplicateBooks(challenge)}
                    <p
                      data-bingo-duplicate-warning={challenge.id}
                      class="flex items-center gap-1.5 rounded-container bg-warning-500/10 px-2.5 py-1.5 text-xs font-medium text-warning-800-200"
                    >
                      <AlertTriangle size={13} class="shrink-0 text-warning-700-300" aria-hidden="true" />
                      <span>
                        One or more books are assigned to multiple squares on this board. Highlighted squares remain saved so you stay in control.
                      </span>
                    </p>
                  {/if}
                </div>
              {/if}

              {#if isBingo && viewMode === "grid" && challenge.grid_size}
                <div class="space-y-2.5">
                  <div class="overflow-x-auto pb-1" data-bingo-board-scroll={challenge.id}>
                    <div
                      data-bingo-board={challenge.id}
                      data-grid-size={challenge.grid_size}
                      class="grid gap-1.5"
                      style={`grid-template-columns: repeat(${challenge.grid_size}, minmax(6.75rem, 1fr));`}
                    >
                      {#each challenge.prompts as prompt (prompt.id)}
                        {const inBingoLine = $derived(isPromptInCompletedBingoLine(prompt, challenge.bingo))}
                        {const dimmed = $derived(incompleteOnly && prompt.completed)}
                        <div
                          data-bingo-cell={prompt.id}
                          data-prompt-status={prompt.status}
                          data-in-bingo-line={inBingoLine ? "true" : "false"}
                          data-free-space={prompt.is_free_space ? "true" : "false"}
                          data-duplicate-book={prompt.is_duplicate_book ? "true" : "false"}
                          class={`flex min-h-28 flex-col justify-between gap-1.5 rounded-container p-2 text-left transition-colors motion-reduce:transition-none ${
                            inBingoLine
                              ? "border-success-500 bg-success-500/15 ring-1 ring-success-500/60"
                              : prompt.completed
                                ? "border-success-500/50 bg-success-500/10"
                                : prompt.planned_book
                                  ? "border-primary-500/40 bg-primary-500/10"
                                  : "border-surface-300-700/50 bg-surface-100-900/50"
                          } ${dimmed ? "opacity-45" : ""}`}
                        >
                          <div class="space-y-1">
                            <div class="flex flex-wrap items-center justify-between gap-1">
                              <div class="flex flex-wrap items-center gap-1">
                                {#if prompt.is_free_space}
                                  <span
                                    data-free-space-badge={prompt.id}
                                    class="inline-flex items-center gap-0.5 rounded bg-success-500/20 px-1 py-0.5 text-xs font-semibold text-success-700-300"
                                  >
                                    <Sparkles size={10} aria-hidden="true" />
                                    <span>Free</span>
                                  </span>
                                {:else if prompt.completed}
                                  <span class="inline-flex items-center rounded bg-success-500/20 px-1 py-0.5 text-xs font-medium text-success-700-300">
                                    <Check size={10} aria-hidden="true" />
                                  </span>
                                {:else if prompt.planned_book}
                                  <span class="inline-flex items-center rounded bg-primary-500/20 px-1 py-0.5 text-xs font-medium text-primary-700-300">
                                    Planned
                                  </span>
                                {/if}
                                {#if prompt.is_duplicate_book}
                                  <span
                                    data-duplicate-book-badge={prompt.id}
                                    title="This book is assigned to more than one square on this board"
                                    class="inline-flex items-center gap-0.5 rounded bg-warning-500/20 px-1 py-0.5 text-xs font-semibold text-warning-800-200"
                                  >
                                    <AlertTriangle size={10} aria-hidden="true" />
                                    <span>Dup</span>
                                  </span>
                                {/if}
                              </div>
                              {#if prompt.row !== null && prompt.col !== null}
                                <span class="text-xs text-surface-500 tabular-nums">
                                  R{prompt.row + 1}·C{prompt.col + 1}
                                </span>
                              {/if}
                            </div>

                            <p
                              class="line-clamp-2 text-xs font-medium leading-snug text-surface-950-50"
                              title={prompt.title}
                            >
                              {prompt.title}
                            </p>

                            {#if prompt.completed_book}
                              <p
                                class="line-clamp-2 text-xs leading-tight text-surface-700-300"
                                title={`${prompt.completed_book.title}${prompt.completed_book.author ? ` by ${prompt.completed_book.author}` : ""}`}
                              >
                                <strong>{prompt.completed_book.title}</strong>
                              </p>
                            {:else if prompt.planned_book}
                              <p
                                class="line-clamp-2 text-xs leading-tight text-surface-700-300"
                                title={`Planned: ${prompt.planned_book.title}`}
                              >
                                Planned: {prompt.planned_book.title}
                              </p>
                            {:else if prompt.is_free_space}
                              <p class="text-xs text-success-700-300">
                                Auto-completed
                              </p>
                            {:else}
                              <p class="text-xs text-surface-500">
                                Open square
                              </p>
                              {#if !prompt.completed && prompt.title.trim().length > 0}
                                <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] leading-tight">
                                  <a
                                    href={buildChallengePromptSearchHref("saved", prompt.title)}
                                    data-prompt-find-shortlist={prompt.id}
                                    class="inline-flex items-center gap-0.5 rounded font-medium text-primary-700-300 underline decoration-primary-500/40 underline-offset-2 hover:text-primary-600-400 focus-ring"
                                    aria-label={`Find in Shortlist: ${prompt.title}`}
                                    title={`Find in Shortlist: ${prompt.title}`}
                                    onclick={(event) => handlePromptSearchClick(event, "saved", prompt.title)}
                                  >
                                    <Search size={10} aria-hidden="true" />
                                    <span>Shortlist</span>
                                  </a>
                                  <a
                                    href={buildChallengePromptSearchHref("discover", prompt.title)}
                                    data-prompt-find-discover={prompt.id}
                                    class="inline-flex items-center gap-0.5 rounded font-medium text-primary-700-300 underline decoration-primary-500/40 underline-offset-2 hover:text-primary-600-400 focus-ring"
                                    aria-label={`Find in Discover: ${prompt.title}`}
                                    title={`Find in Discover: ${prompt.title}`}
                                    onclick={(event) => handlePromptSearchClick(event, "discover", prompt.title)}
                                  >
                                    <Search size={10} aria-hidden="true" />
                                    <span>Discover</span>
                                  </a>
                                </div>
                              {/if}
                            {/if}
                          </div>

                          <div class="flex items-center justify-between gap-1 pt-1">
                            <button
                              type="button"
                              data-prompt-assign-toggle={prompt.id}
                              class="btn btn-xs min-h-7 flex-1 px-1.5 text-xs preset-tonal-secondary"
                              aria-expanded={assigningPromptId === prompt.id}
                              aria-label={prompt.completed_book || prompt.planned_book
                                ? `Change book for ${prompt.title}`
                                : `Assign book to ${prompt.title}`}
                              onclick={() => startAssignPrompt(prompt)}
                            >
                              {prompt.completed_book || prompt.planned_book ? "Book" : "Assign"}
                            </button>
                            <button
                              type="button"
                              class="btn btn-icon btn-xs min-h-7 min-w-7 preset-tonal-surface"
                              aria-label={`Edit square ${prompt.title}`}
                              title="Edit square title"
                              onclick={() => startEditPrompt(prompt)}
                            >
                              <Pencil size={11} aria-hidden="true" />
                            </button>
                          </div>
                        </div>
                      {/each}
                    </div>
                  </div>

                  {#if editingGridPrompt}
                    <form
                      method="POST"
                      action="?/updateChallengePrompt"
                      novalidate
                      {@attach enhance(createSubmitEnhance(`edit-prompt-${editingGridPrompt.id}`, () => {
                        editingPromptId = null;
                      }))}
                      class="flex flex-wrap items-center gap-2 rounded-container bg-surface-500/10 p-2.5"
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="challenge_id" value={challenge.id} />
                      <input type="hidden" name="prompt_id" value={editingGridPrompt.id} />
                      <label
                        for={`grid-edit-prompt-${editingGridPrompt.id}`}
                        class="text-xs font-medium text-surface-700-300"
                      >
                        Edit square{#if editingGridPrompt.row !== null && editingGridPrompt.col !== null} (R{editingGridPrompt.row + 1}·C{editingGridPrompt.col + 1}){/if}
                      </label>
                      <input
                        id={`grid-edit-prompt-${editingGridPrompt.id}`}
                        type="text"
                        name="title"
                        required
                        maxlength="200"
                        class="input input-sm min-h-8 flex-1"
                        bind:value={editPromptTitle}
                      />
                      <button
                        type="submit"
                        class="btn btn-xs min-h-8 preset-filled-primary-500"
                        aria-disabled={pendingKey !== null || undefined}
                      >
                        Save
                      </button>
                      <button
                        type="button"
                        class="btn btn-xs min-h-8 preset-tonal-surface"
                        onclick={() => (editingPromptId = null)}
                      >
                        Cancel
                      </button>
                    </form>
                  {/if}

                  {#if assigningGridPrompt}
                    {const duplicateSelection = $derived(wouldDuplicateInChallenge(
                      challenge,
                      assigningGridPrompt.id,
                      assignShortlistId,
                      assignReadId,
                    ))}
                    <form
                      method="POST"
                      action="?/updateChallengePrompt"
                      {@attach enhance(createSubmitEnhance(`assign-books-${assigningGridPrompt.id}`, () => {
                        assigningPromptId = null;
                      }))}
                      data-prompt-assign-form={assigningGridPrompt.id}
                      class="grid grid-cols-1 gap-2 rounded-container bg-surface-500/10 p-2.5 sm:grid-cols-2"
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="challenge_id" value={challenge.id} />
                      <input type="hidden" name="prompt_id" value={assigningGridPrompt.id} />
                      <div class="flex items-center justify-between gap-2 sm:col-span-2">
                        <p class="text-xs font-semibold text-surface-950-50">
                          Assign book to: {assigningGridPrompt.title}
                          {#if assigningGridPrompt.row !== null && assigningGridPrompt.col !== null}
                            <span class="font-normal text-surface-700-300">
                              (R{assigningGridPrompt.row + 1}·C{assigningGridPrompt.col + 1})
                            </span>
                          {/if}
                        </p>
                      </div>
                      <div class="flex flex-col gap-1">
                        <label
                          for={`prompt-shortlist-${assigningGridPrompt.id}`}
                          class="text-xs font-medium text-surface-700-300"
                        >
                          Planned book (Shortlist)
                        </label>
                        <select
                          id={`prompt-shortlist-${assigningGridPrompt.id}`}
                          name="candidate_id"
                          class="select select-sm min-h-9 text-xs"
                          bind:value={assignShortlistId}
                        >
                          <option value="">None</option>
                          {#each shortlistBooks as book (book.id)}
                            <option value={String(book.id)}>
                              {book.title}{book.author ? ` — ${book.author}` : ""}
                            </option>
                          {/each}
                        </select>
                      </div>
                      <div class="flex flex-col gap-1">
                        <label
                          for={`prompt-read-${assigningGridPrompt.id}`}
                          class="text-xs font-medium text-surface-700-300"
                        >
                          Completed book (Reading History)
                        </label>
                        <select
                          id={`prompt-read-${assigningGridPrompt.id}`}
                          name="read_id"
                          class="select select-sm min-h-9 text-xs"
                          bind:value={assignReadId}
                        >
                          <option value="">None</option>
                          {#each readBooks as book (book.id)}
                            <option value={String(book.id)}>
                              {book.title}{book.author ? ` — ${book.author}` : ""}
                            </option>
                          {/each}
                        </select>
                      </div>
                      {#if duplicateSelection}
                        <p
                          class="flex items-center gap-1.5 text-xs font-medium text-warning-800-200 sm:col-span-2"
                        >
                          <AlertTriangle size={12} class="shrink-0 text-warning-700-300" aria-hidden="true" />
                          <span>This book is already assigned to another square on this board. You can still save it.</span>
                        </p>
                      {/if}
                      <div class="flex flex-wrap items-center gap-2 sm:col-span-2">
                        <button
                          type="submit"
                          class="btn btn-xs min-h-8 preset-filled-primary-500"
                          aria-disabled={pendingKey !== null || undefined}
                          aria-busy={pendingKey === `assign-books-${assigningGridPrompt.id}` || undefined}
                        >
                          Save assignment
                        </button>
                        <button
                          type="button"
                          class="btn btn-xs min-h-8 preset-tonal-surface"
                          onclick={() => (assigningPromptId = null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </form>
                  {/if}
                </div>
              {:else if isChecklist}
                {#if shownPrompts.length === 0}
                  <p class="py-1 text-xs text-surface-700-300">
                    {challenge.prompts.length === 0
                      ? "No books in this checklist yet. Add a Title - Author line below."
                      : "No books match the current filter."}
                  </p>
                {:else}
                  <ul
                    class="divide-y divide-surface-300-700/40"
                    data-challenge-prompts-list={challenge.id}
                    data-checklist-rows={challenge.id}
                  >
                    {#each shownPrompts as prompt (prompt.id)}
                      {const displayTitle = $derived(prompt.target_title ?? prompt.title)}
                      {const manualMismatchBook = $derived(
                        prompt.match_source === "manual"
                          ? prompt.completed_book &&
                            prompt.completed_book.title.toLowerCase() !==
                              displayTitle.toLowerCase()
                            ? {
                                kind: "read" as const,
                                title: prompt.completed_book.title,
                                author: prompt.completed_book.author,
                              }
                            : prompt.planned_book &&
                                prompt.planned_book.title.toLowerCase() !==
                                  displayTitle.toLowerCase()
                              ? {
                                  kind: "candidate" as const,
                                  title: prompt.planned_book.title,
                                  author: prompt.planned_book.author,
                                }
                              : null
                          : null,
                      )}
                      <li
                        data-challenge-prompt-row={prompt.id}
                        data-prompt-status={prompt.status}
                        data-prompt-owned={prompt.owned ? "true" : "false"}
                        class="space-y-2 py-2 first:pt-0.5 last:pb-0.5"
                      >
                        {#if editingPromptId === prompt.id}
                          <form
                            method="POST"
                            action="?/updateChallengePrompt"
                            novalidate
                            {@attach enhance(createSubmitEnhance(`edit-prompt-${prompt.id}`, () => {
                              editingPromptId = null;
                            }))}
                            class="flex flex-wrap items-center gap-2"
                          >
                            <ProfileField {profileId} view={activeView} />
                            <input type="hidden" name="challenge_id" value={challenge.id} />
                            <input type="hidden" name="prompt_id" value={prompt.id} />
                            <input
                              type="text"
                              name="title"
                              required
                              maxlength="200"
                              placeholder="Title - Author"
                              aria-label="Book title and author"
                              class="input input-sm min-h-8 flex-1 text-xs"
                              bind:value={editPromptTitle}
                            />
                            <button
                              type="submit"
                              class="btn btn-xs min-h-8 preset-filled-primary-500"
                              aria-disabled={pendingKey !== null || undefined}
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              class="btn btn-xs min-h-8 preset-tonal-surface"
                              onclick={() => (editingPromptId = null)}
                            >
                              Cancel
                            </button>
                          </form>
                        {:else}
                          <div class="flex flex-wrap items-center justify-between gap-2">
                            <div class="min-w-0 flex-1 space-y-0.5">
                              <div class="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                                <span class="text-sm font-semibold text-surface-950-50">
                                  {displayTitle}
                                </span>
                                {#if prompt.target_author}
                                  <span class="text-xs text-surface-700-300">
                                    by {prompt.target_author}
                                  </span>
                                {/if}
                              </div>
                              {#if manualMismatchBook}
                                <div class="flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                                  <span>
                                    Matched: <strong>{manualMismatchBook.title}</strong>{#if manualMismatchBook.author}{" "}by {manualMismatchBook.author}{/if}
                                  </span>
                                  <form
                                    method="POST"
                                    action="?/updateChallengePrompt"
                                    {@attach enhance(createSubmitEnhance(`clear-manual-${prompt.id}`))}
                                    class="inline"
                                  >
                                    <ProfileField {profileId} view={activeView} />
                                    <input type="hidden" name="challenge_id" value={challenge.id} />
                                    <input type="hidden" name="prompt_id" value={prompt.id} />
                                    <input
                                      type="hidden"
                                      name={manualMismatchBook.kind === "read" ? "read_id" : "candidate_id"}
                                      value=""
                                    />
                                    <button
                                      type="submit"
                                      class="btn btn-icon btn-xs min-h-6 min-w-6 preset-tonal-surface"
                                      aria-label={`Clear manual match for ${displayTitle}`}
                                      title="Clear manual match"
                                      aria-disabled={pendingKey !== null || undefined}
                                    >
                                      <X size={11} aria-hidden="true" />
                                    </button>
                                  </form>
                                </div>
                              {/if}
                            </div>

                            <div class="flex flex-wrap items-center gap-1.5">
                              {#if prompt.status === "missing"}
                                <form
                                  method="POST"
                                  action="?/shortlistChallengePrompt"
                                  {@attach enhance(createSubmitEnhance(`shortlist-prompt-${prompt.id}`))}
                                >
                                  <ProfileField {profileId} view={activeView} />
                                  <input type="hidden" name="challenge_id" value={challenge.id} />
                                  <input type="hidden" name="prompt_id" value={prompt.id} />
                                  <button
                                    type="submit"
                                    data-checklist-shortlist-btn={prompt.id}
                                    class="btn btn-xs min-h-8 preset-outlined-surface-300-700"
                                    aria-disabled={pendingKey !== null || undefined}
                                    aria-busy={pendingKey === `shortlist-prompt-${prompt.id}` || undefined}
                                  >
                                    {#if pendingKey === `shortlist-prompt-${prompt.id}`}
                                      <RefreshCw size={12} class="animate-spin" aria-hidden="true" />
                                    {/if}
                                    <span>Add to Shortlist</span>
                                  </button>
                                </form>
                              {/if}

                              <button
                                type="button"
                                data-prompt-assign-toggle={prompt.id}
                                class="btn btn-xs min-h-8 preset-tonal-surface"
                                aria-expanded={assigningPromptId === prompt.id}
                                aria-label={`Assign book for ${displayTitle}`}
                                onclick={() => startAssignPrompt(prompt)}
                              >
                                Assign
                              </button>

                              {#if prompt.owned}
                                <span
                                  data-checklist-owned-badge={prompt.id}
                                  class="rounded-full bg-surface-200-800 px-2 py-0.5 text-xs font-medium text-surface-700-300"
                                >
                                  Owned
                                </span>
                              {/if}

                              {#if prompt.completed}
                                <span
                                  data-checklist-status-badge={prompt.id}
                                  class="inline-flex items-center gap-1 rounded-full bg-success-500/20 px-2.5 py-0.5 text-xs font-medium text-success-700-300"
                                >
                                  <Check size={12} aria-hidden="true" />
                                  <span>Read</span>
                                </span>
                              {:else if prompt.status === "planned"}
                                <span
                                  data-checklist-status-badge={prompt.id}
                                  class="rounded-full bg-primary-500/20 px-2.5 py-0.5 text-xs font-medium text-primary-700-300"
                                >
                                  Shortlisted
                                </span>
                              {:else}
                                <span
                                  data-checklist-status-badge={prompt.id}
                                  class="rounded-full bg-surface-200-800 px-2.5 py-0.5 text-xs font-medium text-surface-700-300"
                                >
                                  Missing
                                </span>
                              {/if}

                              <button
                                type="button"
                                class="btn btn-icon btn-xs min-h-7 min-w-7 preset-tonal-surface"
                                aria-label={`Edit checklist item ${displayTitle}`}
                                title="Edit book"
                                onclick={() => startEditPrompt(prompt, "checklist")}
                              >
                                <Pencil size={11} aria-hidden="true" />
                              </button>
                              <form
                                method="POST"
                                action="?/deleteChallengePrompt"
                                {@attach enhance(createSubmitEnhance(`delete-prompt-${prompt.id}`))}
                              >
                                <ProfileField {profileId} view={activeView} />
                                <input type="hidden" name="challenge_id" value={challenge.id} />
                                <input type="hidden" name="prompt_id" value={prompt.id} />
                                <button
                                  type="submit"
                                  class="btn btn-icon btn-xs min-h-7 min-w-7 preset-tonal-error"
                                  aria-label={`Delete checklist item ${displayTitle}`}
                                  title="Delete book"
                                  aria-disabled={pendingKey !== null || undefined}
                                >
                                  <Trash size={11} aria-hidden="true" />
                                </button>
                              </form>
                            </div>
                          </div>
                        {/if}

                        {#if assigningPromptId === prompt.id}
                          <form
                            method="POST"
                            action="?/updateChallengePrompt"
                            {@attach enhance(createSubmitEnhance(`assign-books-${prompt.id}`, () => {
                              assigningPromptId = null;
                            }))}
                            data-prompt-assign-form={prompt.id}
                            class="grid grid-cols-1 gap-2 rounded-container bg-surface-100-900/60 p-2.5 sm:grid-cols-2"
                          >
                            <ProfileField {profileId} view={activeView} />
                            <input type="hidden" name="challenge_id" value={challenge.id} />
                            <input type="hidden" name="prompt_id" value={prompt.id} />
                            <div class="flex flex-col gap-1">
                              <label
                                for={`prompt-shortlist-${prompt.id}`}
                                class="text-xs font-medium text-surface-700-300"
                              >
                                Planned book (Shortlist)
                              </label>
                              <select
                                id={`prompt-shortlist-${prompt.id}`}
                                name="candidate_id"
                                class="select select-sm min-h-9 text-xs"
                                bind:value={assignShortlistId}
                              >
                                <option value="">None (auto-match)</option>
                                {#each shortlistBooks as book (book.id)}
                                  <option value={String(book.id)}>
                                    {book.title}{book.author ? ` — ${book.author}` : ""}
                                  </option>
                                {/each}
                              </select>
                            </div>
                            <div class="flex flex-col gap-1">
                              <label
                                for={`prompt-read-${prompt.id}`}
                                class="text-xs font-medium text-surface-700-300"
                              >
                                Completed book (Reading History)
                              </label>
                              <select
                                id={`prompt-read-${prompt.id}`}
                                name="read_id"
                                class="select select-sm min-h-9 text-xs"
                                bind:value={assignReadId}
                              >
                                <option value="">None (auto-match)</option>
                                {#each readBooks as book (book.id)}
                                  <option value={String(book.id)}>
                                    {book.title}{book.author ? ` — ${book.author}` : ""}
                                  </option>
                                {/each}
                              </select>
                            </div>
                            <div class="flex flex-wrap items-center gap-2 sm:col-span-2">
                              <button
                                type="submit"
                                class="btn btn-xs min-h-8 preset-filled-primary-500"
                                aria-disabled={pendingKey !== null || undefined}
                                aria-busy={pendingKey === `assign-books-${prompt.id}` || undefined}
                              >
                                Save assignment
                              </button>
                              <button
                                type="button"
                                class="btn btn-xs min-h-8 preset-tonal-surface"
                                onclick={() => (assigningPromptId = null)}
                              >
                                Cancel
                              </button>
                            </div>
                          </form>
                        {/if}
                      </li>
                    {/each}
                  </ul>
                {/if}
              {:else if shownPrompts.length === 0}
                <p class="text-xs text-surface-700-300">
                  {challenge.prompts.length === 0
                    ? "No prompts yet. Add your first prompt below."
                    : "All prompts in this challenge are completed."}
                </p>
              {:else}
                <ul class="space-y-1.5" data-challenge-prompts-list={challenge.id}>
                  {#each shownPrompts as prompt (prompt.id)}
                    {const fullIndex = $derived(challenge.prompts.findIndex((p) => p.id === prompt.id))}
                    {const inBingoLine = $derived(isPromptInCompletedBingoLine(prompt, challenge.bingo))}
                    <li
                      data-challenge-prompt-row={prompt.id}
                      data-prompt-status={prompt.status}
                      data-duplicate-book={prompt.is_duplicate_book ? "true" : "false"}
                      class={`space-y-2 rounded-container p-2.5 ${
                        inBingoLine
                          ? "border-success-500/60 bg-success-500/10"
                          : "border-surface-300-700/40 bg-surface-100-900/50"
                      }`}
                    >
                      {#if editingPromptId === prompt.id}
                        <form
                          method="POST"
                          action="?/updateChallengePrompt"
                          novalidate
                          {@attach enhance(createSubmitEnhance(`edit-prompt-${prompt.id}`, () => {
                            editingPromptId = null;
                          }))}
                          class="flex flex-wrap items-center gap-2"
                        >
                          <ProfileField {profileId} view={activeView} />
                          <input type="hidden" name="challenge_id" value={challenge.id} />
                          <input type="hidden" name="prompt_id" value={prompt.id} />
                          <input
                            type="text"
                            name="title"
                            required
                            maxlength="200"
                            aria-label="Prompt title"
                            class="input input-sm min-h-8 flex-1"
                            bind:value={editPromptTitle}
                          />
                          <button
                            type="submit"
                            class="btn btn-xs min-h-8 preset-filled-primary-500"
                            aria-disabled={pendingKey !== null || undefined}
                          >
                            Save
                          </button>
                          <button
                            type="button"
                            class="btn btn-xs min-h-8 preset-tonal-surface"
                            onclick={() => (editingPromptId = null)}
                          >
                            Cancel
                          </button>
                        </form>
                      {:else}
                        <div class="flex flex-wrap items-start justify-between gap-2">
                          <div class="min-w-0 flex-1 space-y-1">
                            <div class="flex flex-wrap items-center gap-1.5">
                              {#if prompt.row !== null && prompt.col !== null}
                                <span class="rounded bg-surface-200-800 px-1.5 py-0.5 text-xs font-medium text-surface-700-300 tabular-nums">
                                  R{prompt.row + 1}·C{prompt.col + 1}
                                </span>
                              {/if}
                              <span
                                class={`inline-flex items-center rounded px-1.5 py-0.5 text-xs font-medium ${
                                  prompt.completed
                                    ? "bg-success-500/20 text-success-700-300"
                                    : prompt.planned_book
                                      ? "bg-primary-500/20 text-primary-700-300"
                                      : "bg-surface-200-800 text-surface-700-300"
                                }`}
                              >
                                {prompt.is_free_space
                                  ? "Free space"
                                  : prompt.completed
                                    ? "Completed"
                                    : prompt.planned_book
                                      ? "Planned"
                                      : "Open"}
                              </span>
                              {#if prompt.is_duplicate_book}
                                <span
                                  data-duplicate-book-badge={prompt.id}
                                  class="inline-flex items-center gap-1 rounded bg-warning-500/20 px-1.5 py-0.5 text-xs font-medium text-warning-800-200"
                                >
                                  <AlertTriangle size={11} aria-hidden="true" />
                                  <span>Duplicate book</span>
                                </span>
                              {/if}
                              <span class="text-xs font-medium text-surface-950-50">
                                {prompt.title}
                              </span>
                            </div>

                            {#if prompt.completed_book}
                              <div class="flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                                <Check size={13} class="shrink-0 text-success-700-300" aria-hidden="true" />
                                <span>
                                  <strong>{prompt.completed_book.title}</strong>
                                  {#if prompt.completed_book.author} by {prompt.completed_book.author}{/if}
                                </span>
                                <form
                                  method="POST"
                                  action="?/updateChallengePrompt"
                                  {@attach enhance(createSubmitEnhance(`clear-read-${prompt.id}`))}
                                  class="inline"
                                >
                                  <ProfileField {profileId} view={activeView} />
                                  <input type="hidden" name="challenge_id" value={challenge.id} />
                                  <input type="hidden" name="prompt_id" value={prompt.id} />
                                  <input type="hidden" name="read_id" value="" />
                                  <button
                                    type="submit"
                                    class="btn btn-icon btn-xs min-h-6 min-w-6 preset-tonal-surface"
                                    aria-label={`Unassign completed book from ${prompt.title}`}
                                    title="Unassign completed book"
                                    aria-disabled={pendingKey !== null || undefined}
                                  >
                                    <X size={11} aria-hidden="true" />
                                  </button>
                                </form>
                              </div>
                            {/if}

                            {#if prompt.planned_book}
                              <div class="flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                                <BookOpen size={13} class="shrink-0 text-primary-700-300" aria-hidden="true" />
                                <span>
                                  Planned: <strong>{prompt.planned_book.title}</strong>
                                  {#if prompt.planned_book.author} by {prompt.planned_book.author}{/if}
                                </span>
                                <form
                                  method="POST"
                                  action="?/updateChallengePrompt"
                                  {@attach enhance(createSubmitEnhance(`clear-candidate-${prompt.id}`))}
                                  class="inline"
                                >
                                  <ProfileField {profileId} view={activeView} />
                                  <input type="hidden" name="challenge_id" value={challenge.id} />
                                  <input type="hidden" name="prompt_id" value={prompt.id} />
                                  <input type="hidden" name="candidate_id" value="" />
                                  <button
                                    type="submit"
                                    class="btn btn-icon btn-xs min-h-6 min-w-6 preset-tonal-surface"
                                    aria-label={`Unassign planned book from ${prompt.title}`}
                                    title="Unassign planned book"
                                    aria-disabled={pendingKey !== null || undefined}
                                  >
                                    <X size={11} aria-hidden="true" />
                                  </button>
                                </form>
                              </div>
                            {/if}

                            {#if !prompt.completed && !prompt.planned_book && !prompt.is_free_space && prompt.title.trim().length > 0}
                              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                                <a
                                  href={buildChallengePromptSearchHref("saved", prompt.title)}
                                  data-prompt-find-shortlist={prompt.id}
                                  class="inline-flex items-center gap-1 rounded font-medium text-primary-700-300 underline decoration-primary-500/40 underline-offset-2 hover:text-primary-600-400 focus-ring"
                                  aria-label={`Find in Shortlist: ${prompt.title}`}
                                  onclick={(event) => handlePromptSearchClick(event, "saved", prompt.title)}
                                >
                                  <Search size={12} aria-hidden="true" />
                                  <span>Find in Shortlist</span>
                                </a>
                                <a
                                  href={buildChallengePromptSearchHref("discover", prompt.title)}
                                  data-prompt-find-discover={prompt.id}
                                  class="inline-flex items-center gap-1 rounded font-medium text-primary-700-300 underline decoration-primary-500/40 underline-offset-2 hover:text-primary-600-400 focus-ring"
                                  aria-label={`Find in Discover: ${prompt.title}`}
                                  onclick={(event) => handlePromptSearchClick(event, "discover", prompt.title)}
                                >
                                  <Search size={12} aria-hidden="true" />
                                  <span>Find in Discover</span>
                                </a>
                              </div>
                            {/if}
                          </div>

                          <div class="flex flex-wrap items-center gap-1">
                            <button
                              type="button"
                              data-prompt-assign-toggle={prompt.id}
                              class="btn btn-xs min-h-8 preset-tonal-secondary"
                              aria-expanded={assigningPromptId === prompt.id}
                              onclick={() => startAssignPrompt(prompt)}
                            >
                              {prompt.completed || prompt.planned_book ? "Change book" : "Assign book"}
                            </button>
                            {#if fullIndex > 0}
                              <form
                                method="POST"
                                action="?/reorderChallengePrompts"
                                {@attach enhance(createSubmitEnhance(`move-up-${prompt.id}`))}
                              >
                                <ProfileField {profileId} view={activeView} />
                                <input type="hidden" name="challenge_id" value={challenge.id} />
                                <input
                                  type="hidden"
                                  name="prompt_ids"
                                  value={reorderedIds(challenge.prompts, fullIndex, -1)}
                                />
                                <button
                                  type="submit"
                                  class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface"
                                  aria-label={`Move prompt ${prompt.title} up`}
                                  title="Move up"
                                  aria-disabled={pendingKey !== null || undefined}
                                >
                                  <ArrowUp size={12} aria-hidden="true" />
                                </button>
                              </form>
                            {/if}
                            {#if fullIndex >= 0 && fullIndex < challenge.prompts.length - 1}
                              <form
                                method="POST"
                                action="?/reorderChallengePrompts"
                                {@attach enhance(createSubmitEnhance(`move-down-${prompt.id}`))}
                              >
                                <ProfileField {profileId} view={activeView} />
                                <input type="hidden" name="challenge_id" value={challenge.id} />
                                <input
                                  type="hidden"
                                  name="prompt_ids"
                                  value={reorderedIds(challenge.prompts, fullIndex, 1)}
                                />
                                <button
                                  type="submit"
                                  class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface"
                                  aria-label={`Move prompt ${prompt.title} down`}
                                  title="Move down"
                                  aria-disabled={pendingKey !== null || undefined}
                                >
                                  <ArrowDown size={12} aria-hidden="true" />
                                </button>
                              </form>
                            {/if}
                            <button
                              type="button"
                              class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface"
                              aria-label={`Edit prompt ${prompt.title}`}
                              title="Edit prompt"
                              onclick={() => startEditPrompt(prompt)}
                            >
                              <Pencil size={12} aria-hidden="true" />
                            </button>
                            <form
                              method="POST"
                              action="?/deleteChallengePrompt"
                              {@attach enhance(createSubmitEnhance(`delete-prompt-${prompt.id}`))}
                            >
                              <ProfileField {profileId} view={activeView} />
                              <input type="hidden" name="challenge_id" value={challenge.id} />
                              <input type="hidden" name="prompt_id" value={prompt.id} />
                              <button
                                type="submit"
                                class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-error"
                                aria-label={`Delete prompt ${prompt.title}`}
                                title="Delete prompt"
                                aria-disabled={pendingKey !== null || undefined}
                              >
                                <Trash size={12} aria-hidden="true" />
                              </button>
                            </form>
                          </div>
                        </div>
                      {/if}

                      {#if assigningPromptId === prompt.id}
                        <form
                          method="POST"
                          action="?/updateChallengePrompt"
                          {@attach enhance(createSubmitEnhance(`assign-books-${prompt.id}`, () => {
                            assigningPromptId = null;
                          }))}
                          data-prompt-assign-form={prompt.id}
                          class="grid grid-cols-1 gap-2 border-t border-surface-300-700/40 pt-2 sm:grid-cols-2"
                        >
                          <ProfileField {profileId} view={activeView} />
                          <input type="hidden" name="challenge_id" value={challenge.id} />
                          <input type="hidden" name="prompt_id" value={prompt.id} />
                          <div class="flex flex-col gap-1">
                            <label
                              for={`prompt-shortlist-${prompt.id}`}
                              class="text-xs font-medium text-surface-700-300"
                            >
                              Planned book (Shortlist)
                            </label>
                            <select
                              id={`prompt-shortlist-${prompt.id}`}
                              name="candidate_id"
                              class="select select-sm min-h-9 text-xs"
                              bind:value={assignShortlistId}
                            >
                              <option value="">None</option>
                              {#each shortlistBooks as book (book.id)}
                                <option value={String(book.id)}>
                                  {book.title}{book.author ? ` — ${book.author}` : ""}
                                </option>
                              {/each}
                            </select>
                          </div>
                          <div class="flex flex-col gap-1">
                            <label
                              for={`prompt-read-${prompt.id}`}
                              class="text-xs font-medium text-surface-700-300"
                            >
                              Completed book (Reading History)
                            </label>
                            <select
                              id={`prompt-read-${prompt.id}`}
                              name="read_id"
                              class="select select-sm min-h-9 text-xs"
                              bind:value={assignReadId}
                            >
                              <option value="">None</option>
                              {#each readBooks as book (book.id)}
                                <option value={String(book.id)}>
                                  {book.title}{book.author ? ` — ${book.author}` : ""}
                                </option>
                              {/each}
                            </select>
                          </div>
                          <div class="flex flex-wrap items-center gap-2 sm:col-span-2">
                            <button
                              type="submit"
                              class="btn btn-xs min-h-8 preset-filled-primary-500"
                              aria-disabled={pendingKey !== null || undefined}
                              aria-busy={pendingKey === `assign-books-${prompt.id}` || undefined}
                            >
                              Save assignment
                            </button>
                            <button
                              type="button"
                              class="btn btn-xs min-h-8 preset-tonal-surface"
                              onclick={() => (assigningPromptId = null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </form>
                      {/if}
                    </li>
                  {/each}
                </ul>
              {/if}

              {#if !isBingo || (challenge.grid_size !== null && challenge.prompts.length < challenge.grid_size * challenge.grid_size)}
                <form
                  method="POST"
                  action="?/addChallengePrompt"
                  novalidate
                  {@attach enhance(createSubmitEnhance(`add-prompt-${challenge.id}`, () => {
                    newPromptDrafts = { ...newPromptDrafts, [challenge.id]: "" };
                  }))}
                  class="flex flex-wrap items-center gap-2 pt-1"
                >
                  <ProfileField {profileId} view={activeView} />
                  <input type="hidden" name="challenge_id" value={challenge.id} />
                  <label for={`add-prompt-${challenge.id}`} class="sr-only">
                    {isChecklist
                      ? `Add book to ${challenge.title}`
                      : `Add prompt to ${challenge.title}`}
                  </label>
                  <input
                    id={`add-prompt-${challenge.id}`}
                    name="title"
                    type="text"
                    required
                    maxlength="200"
                    placeholder={isChecklist
                      ? "Title - Author"
                      : "Add a single-book prompt…"}
                    class="input input-sm min-h-9 flex-1 text-xs"
                    value={newPromptDrafts[challenge.id] ?? ""}
                    oninput={(event) => {
                      newPromptDrafts = {
                        ...newPromptDrafts,
                        [challenge.id]: (event.currentTarget as HTMLInputElement).value,
                      };
                    }}
                  />
                  <button
                    type="submit"
                    class="btn btn-xs min-h-9 preset-tonal-primary"
                    aria-disabled={pendingKey !== null || undefined}
                    aria-busy={pendingKey === `add-prompt-${challenge.id}` || undefined}
                  >
                    <Plus size={13} aria-hidden="true" />
                    <span>{isChecklist ? "Add" : "Add prompt"}</span>
                  </button>
                </form>
              {/if}
            </div>
          {/each}
        </div>
      {/if}
    </div>
  {/if}
</div>
