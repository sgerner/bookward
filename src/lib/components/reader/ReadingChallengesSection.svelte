<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import {
    Archive,
    ArchiveRestore,
    ArrowDown,
    ArrowUp,
    BookOpen,
    Check,
    ChevronDown,
    ListChecks,
    Pencil,
    Plus,
    RefreshCw,
    Trash,
    X,
  } from "@lucide/svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import type {
    ChallengeShortlistOption,
    ReadingChallenge,
    ReadingChallengePrompt,
  } from "#lib/reading-challenges.js";
  import {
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
    onSuccess?: (message: string) => void;
    onError?: (message: string) => void;
  } = $props();

  let sectionOpen = $state(false);
  let incompleteOnly = $state(false);
  let showArchived = $state(false);
  let createFormOpen = $state(false);
  let newTitle = $state("");
  let newYear = $state("");
  let newDescription = $state("");
  let newPromptsText = $state("");
  let formError = $state("");
  let pendingKey = $state<string | null>(null);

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
    createFormOpen = true;
    sectionOpen = true;
  }

  function startEditChallenge(challenge: ReadingChallenge) {
    formError = "";
    editingChallengeId = challenge.id;
    editChallengeTitle = challenge.title;
    editChallengeYear = challenge.year ?? "";
    editChallengeDescription = challenge.description;
  }

  function startEditPrompt(prompt: ReadingChallengePrompt) {
    formError = "";
    editingPromptId = prompt.id;
    editPromptTitle = prompt.title;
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
      <ListChecks size={15} class="shrink-0 text-primary-600-400" aria-hidden="true" />
      <h3 class="text-sm font-semibold text-surface-950-50">Reading challenges</h3>
      {#if summaryCounts.activeCount > 0}
        <span
          class="rounded-full bg-surface-200-800 px-2 py-0.5 text-xs text-surface-700-300 tabular-nums"
          data-reading-challenges-summary
        >
          {summaryCounts.completed} / {summaryCounts.total} prompts · {summaryCounts.activeCount} {summaryCounts.activeCount === 1 ? "challenge" : "challenges"}
        </span>
      {:else}
        <span class="text-xs text-surface-600-400">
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
          use:enhance={createSubmitEnhance("create-challenge", () => {
            createFormOpen = false;
            newTitle = "";
            newYear = "";
            newDescription = "";
            newPromptsText = "";
          })}
          data-create-challenge-form
          class="space-y-3 rounded-xl border border-surface-300-700/50 bg-surface-100-900/50 p-3"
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
          <div class="flex flex-col gap-1">
            <label for="new-challenge-prompts" class="text-xs font-medium text-surface-700-300">
              Initial prompts (optional, one per line)
            </label>
            <textarea
              id="new-challenge-prompts"
              name="prompts"
              rows="3"
              placeholder={"A book in translation\nA debut novel\nA novella under 200 pages"}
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
              class="inline-flex min-h-9 cursor-pointer items-center gap-2 text-xs text-surface-600-400"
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
        <p class="text-xs text-surface-600-400">
          {challenges.length === 0
            ? "No reading challenges yet. Create one to plan shortlisted books against themed prompts."
            : "All challenges are archived. Toggle 'Show archived' to view them."}
        </p>
      {:else}
        <div class="space-y-3">
          {#each visibleChallenges as challenge (challenge.id)}
            {@const shownPrompts = filteredPrompts(challenge)}
            {@const percent =
              challenge.total_prompts > 0
                ? Math.min(
                    100,
                    (challenge.completed_prompts / challenge.total_prompts) * 100,
                  )
                : 0}
            <div
              data-reading-challenge-card={challenge.id}
              class="space-y-2.5 rounded-xl border border-surface-300-700/50 bg-surface-50-950/60 p-3"
            >
              {#if editingChallengeId === challenge.id}
                <form
                  method="POST"
                  action="?/updateReadingChallenge"
                  novalidate
                  use:enhance={createSubmitEnhance(`edit-challenge-${challenge.id}`, () => {
                    editingChallengeId = null;
                  })}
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
                      {#if challenge.year}
                        <span class="rounded bg-surface-200-800 px-1.5 py-0.5 text-[11px] font-medium text-surface-700-300">
                          {challenge.year}
                        </span>
                      {/if}
                      {#if challenge.archived}
                        <span class="rounded bg-warning-500/20 px-1.5 py-0.5 text-[11px] font-medium text-warning-700-300">
                          Archived
                        </span>
                      {/if}
                    </div>
                    {#if challenge.description}
                      <p class="text-xs text-surface-600-400">
                        {challenge.description}
                      </p>
                    {/if}
                  </div>
                  <div class="flex flex-wrap items-center gap-1">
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
                      use:enhance={createSubmitEnhance(`archive-challenge-${challenge.id}`)}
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
                      use:enhance={createSubmitEnhance(`delete-challenge-${challenge.id}`)}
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

                <div class="space-y-1">
                  <div class="flex flex-wrap items-baseline justify-between gap-2 text-xs">
                    <span
                      class="font-medium text-surface-700-300 tabular-nums"
                      data-challenge-progress-label={challenge.id}
                    >
                      {challenge.completed_prompts} / {challenge.total_prompts} {challenge.total_prompts === 1 ? "prompt" : "prompts"} completed
                    </span>
                    {#if challenge.planned_prompts > 0}
                      <span class="text-[11px] text-surface-600-400 tabular-nums">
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
                </div>
              {/if}

              {#if shownPrompts.length === 0}
                <p class="text-xs text-surface-600-400">
                  {challenge.prompts.length === 0
                    ? "No prompts yet. Add your first prompt below."
                    : "All prompts in this challenge are completed."}
                </p>
              {:else}
                <ul class="space-y-1.5" data-challenge-prompts-list={challenge.id}>
                  {#each shownPrompts as prompt (prompt.id)}
                    {@const fullIndex = challenge.prompts.findIndex((p) => p.id === prompt.id)}
                    <li
                      data-challenge-prompt-row={prompt.id}
                      data-prompt-status={prompt.status}
                      class="space-y-2 rounded-lg border border-surface-300-700/40 bg-surface-100-900/50 p-2.5"
                    >
                      {#if editingPromptId === prompt.id}
                        <form
                          method="POST"
                          action="?/updateChallengePrompt"
                          novalidate
                          use:enhance={createSubmitEnhance(`edit-prompt-${prompt.id}`, () => {
                            editingPromptId = null;
                          })}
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
                              <span
                                class={`inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-medium ${
                                  prompt.completed
                                    ? "bg-success-500/20 text-success-700-300"
                                    : prompt.planned_book
                                      ? "bg-primary-500/20 text-primary-700-300"
                                      : "bg-surface-200-800 text-surface-600-400"
                                }`}
                              >
                                {prompt.completed
                                  ? "Completed"
                                  : prompt.planned_book
                                    ? "Planned"
                                    : "Open"}
                              </span>
                              <span class="text-xs font-medium text-surface-950-50">
                                {prompt.title}
                              </span>
                            </div>

                            {#if prompt.completed_book}
                              <div class="flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                                <Check size={13} class="shrink-0 text-success-600-400" aria-hidden="true" />
                                <span>
                                  <strong>{prompt.completed_book.title}</strong>
                                  {#if prompt.completed_book.author} by {prompt.completed_book.author}{/if}
                                </span>
                                <form
                                  method="POST"
                                  action="?/updateChallengePrompt"
                                  use:enhance={createSubmitEnhance(`clear-read-${prompt.id}`)}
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
                                <BookOpen size={13} class="shrink-0 text-primary-600-400" aria-hidden="true" />
                                <span>
                                  Planned: <strong>{prompt.planned_book.title}</strong>
                                  {#if prompt.planned_book.author} by {prompt.planned_book.author}{/if}
                                </span>
                                <form
                                  method="POST"
                                  action="?/updateChallengePrompt"
                                  use:enhance={createSubmitEnhance(`clear-candidate-${prompt.id}`)}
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
                                use:enhance={createSubmitEnhance(`move-up-${prompt.id}`)}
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
                                use:enhance={createSubmitEnhance(`move-down-${prompt.id}`)}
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
                              use:enhance={createSubmitEnhance(`delete-prompt-${prompt.id}`)}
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
                          use:enhance={createSubmitEnhance(`assign-books-${prompt.id}`, () => {
                            assigningPromptId = null;
                          })}
                          data-prompt-assign-form={prompt.id}
                          class="grid grid-cols-1 gap-2 border-t border-surface-300-700/40 pt-2 sm:grid-cols-2"
                        >
                          <ProfileField {profileId} view={activeView} />
                          <input type="hidden" name="challenge_id" value={challenge.id} />
                          <input type="hidden" name="prompt_id" value={prompt.id} />
                          <div class="flex flex-col gap-1">
                            <label
                              for={`prompt-shortlist-${prompt.id}`}
                              class="text-[11px] font-medium text-surface-700-300"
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
                              class="text-[11px] font-medium text-surface-700-300"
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

              <form
                method="POST"
                action="?/addChallengePrompt"
                novalidate
                use:enhance={createSubmitEnhance(`add-prompt-${challenge.id}`, () => {
                  newPromptDrafts = { ...newPromptDrafts, [challenge.id]: "" };
                })}
                class="flex flex-wrap items-center gap-2 pt-1"
              >
                <ProfileField {profileId} view={activeView} />
                <input type="hidden" name="challenge_id" value={challenge.id} />
                <label for={`add-prompt-${challenge.id}`} class="sr-only">
                  Add prompt to {challenge.title}
                </label>
                <input
                  id={`add-prompt-${challenge.id}`}
                  name="title"
                  type="text"
                  required
                  maxlength="200"
                  placeholder="Add a single-book prompt…"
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
                  <span>Add prompt</span>
                </button>
              </form>
            </div>
          {/each}
        </div>
      {/if}
    </div>
  {/if}
</div>
