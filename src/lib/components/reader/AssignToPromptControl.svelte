<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import { Check, ListChecks, RefreshCw, X } from "@lucide/svelte";
  import PopoverDialog from "#lib/components/PopoverDialog.svelte";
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

  let {
    mode,
    bookId,
    bookTitle,
    challenges = [],
    profileId,
    activeView,
    compact = false,
    onChallengesUpdated,
    onSuccess,
    onError,
  }: {
    mode: "shortlist" | "read";
    bookId: number;
    bookTitle: string;
    challenges: ReadingChallenge[];
    profileId?: string | null;
    activeView: string;
    compact?: boolean;
    onChallengesUpdated?: (payload: {
      challenges: ReadingChallenge[];
      shortlistBooks?: ChallengeShortlistOption[];
    }) => void;
    onSuccess?: (message: string) => void;
    onError?: (message: string) => void;
  } = $props();

  let open = $state(false);
  let pendingPromptId = $state<number | null>(null);

  const activeChallenges = $derived(
    challenges.filter((challenge) => !challenge.archived && challenge.prompts.length > 0),
  );

  function isAssignedToPrompt(prompt: ReadingChallengePrompt): boolean {
    return mode === "shortlist"
      ? prompt.candidate_id === bookId
      : prompt.read_id === bookId;
  }

  const assignedCount = $derived.by(() => {
    let count = 0;
    for (const challenge of challenges) {
      for (const prompt of challenge.prompts) {
        if (isAssignedToPrompt(prompt)) count += 1;
      }
    }
    return count;
  });

  function handleAssignEnhance(promptId: number): SubmitFunction {
    return ({ cancel }) => {
      if (pendingPromptId !== null) {
        cancel();
        return;
      }
      pendingPromptId = promptId;
      return async ({ result }) => {
        pendingPromptId = null;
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
              challenges: normalizeReadingChallenges(data.delta.readingChallenges),
              ...(Array.isArray(data.delta.challengeShortlistBooks)
                ? {
                    shortlistBooks: normalizeChallengeShortlistOptions(
                      data.delta.challengeShortlistBooks,
                    ),
                  }
                : {}),
            });
          }
          if (typeof data?.message === "string" && data.message) {
            onSuccess?.(data.message);
          }
        } else if (result.type === "failure") {
          const data = result.data as { message?: string } | undefined;
          onError?.(data?.message || "Could not update challenge prompt.");
        } else if (result.type === "error") {
          onError?.("Could not update challenge prompt.");
        }
      };
    };
  }
</script>

{#if activeChallenges.length > 0}
  <PopoverDialog
    bind:open
    triggerClass={compact
      ? "btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
      : "btn btn-sm btn-reflow min-h-10 preset-tonal-surface"}
    triggerLabel={`Assign ${bookTitle} to a challenge prompt`}
    dialogLabel={`Assign ${bookTitle} to a challenge prompt`}
    panelClass="absolute left-0 top-full z-30 mt-2 w-80 max-w-[min(22rem,calc(100vw-1.5rem))] rounded-xl border border-surface-300-700 bg-surface-50-950 p-3 shadow-xl"
  >
    {#snippet trigger()}
      <ListChecks size={compact ? 14 : 15} aria-hidden="true" />
      <span>
        {assignedCount > 0 ? `Prompt (${assignedCount})` : "Assign to prompt"}
      </span>
    {/snippet}
    {#snippet children({ close })}
      <div class="space-y-2.5" data-assign-to-prompt-panel>
        <div class="flex items-start justify-between gap-2 border-b border-surface-300-700/40 pb-2">
          <div class="min-w-0">
            <p class="text-xs font-semibold text-surface-950-50">
              {mode === "shortlist" ? "Plan for a challenge prompt" : "Complete a challenge prompt"}
            </p>
            <p class="truncate text-[11px] text-surface-600-400" title={bookTitle}>
              {bookTitle}
            </p>
          </div>
          <button
            type="button"
            class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface"
            aria-label="Close prompt assignment menu"
            onclick={() => close(true)}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>

        <div class="max-h-72 space-y-3 overflow-y-auto pr-0.5">
          {#each activeChallenges as challenge (challenge.id)}
            <div class="space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <p class="truncate text-xs font-semibold text-surface-800-200">
                  {challenge.title}{#if challenge.year} ({challenge.year}){/if}
                </p>
                <span class="shrink-0 text-[11px] text-surface-600-400 tabular-nums">
                  {challenge.completed_prompts}/{challenge.total_prompts}
                </span>
              </div>
              <ul class="space-y-1">
                {#each challenge.prompts as prompt (prompt.id)}
                  {@const assigned = isAssignedToPrompt(prompt)}
                  {@const busy = pendingPromptId === prompt.id}
                  <li class="flex items-center justify-between gap-2 rounded-lg border border-surface-300-700/40 bg-surface-100-900/60 px-2 py-1.5">
                    <div class="min-w-0 flex-1">
                      <p class="truncate text-xs font-medium text-surface-950-50" title={prompt.title}>
                        {prompt.title}
                      </p>
                      <p class="truncate text-[11px] text-surface-600-400">
                        {#if prompt.completed && prompt.completed_book}
                          Completed: {prompt.completed_book.title}
                        {:else if prompt.planned_book}
                          Planned: {prompt.planned_book.title}
                        {:else}
                          Open prompt
                        {/if}
                      </p>
                    </div>
                    <form
                      method="POST"
                      action="?/updateChallengePrompt"
                      use:enhance={handleAssignEnhance(prompt.id)}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="challenge_id" value={challenge.id} />
                      <input type="hidden" name="prompt_id" value={prompt.id} />
                      {#if mode === "shortlist"}
                        <input
                          type="hidden"
                          name="candidate_id"
                          value={assigned ? "" : String(bookId)}
                        />
                      {:else}
                        <input
                          type="hidden"
                          name="read_id"
                          value={assigned ? "" : String(bookId)}
                        />
                      {/if}
                      <button
                        type="submit"
                        data-assign-prompt-submit={`${challenge.id}-${prompt.id}`}
                        class={`btn btn-xs min-h-8 shrink-0 ${assigned ? "preset-filled-success-500" : "preset-tonal-primary"}`}
                        aria-disabled={pendingPromptId !== null || undefined}
                        aria-busy={busy || undefined}
                        aria-label={assigned
                          ? `Remove ${bookTitle} from prompt ${prompt.title}`
                          : `Assign ${bookTitle} to prompt ${prompt.title}`}
                      >
                        {#if busy}
                          <RefreshCw size={12} class="animate-spin" aria-hidden="true" />
                        {:else if assigned}
                          <Check size={12} aria-hidden="true" />
                          <span>Assigned</span>
                        {:else}
                          <span>{mode === "shortlist" ? "Plan" : "Assign"}</span>
                        {/if}
                      </button>
                    </form>
                  </li>
                {/each}
              </ul>
            </div>
          {/each}
        </div>
      </div>
    {/snippet}
  </PopoverDialog>
{/if}
