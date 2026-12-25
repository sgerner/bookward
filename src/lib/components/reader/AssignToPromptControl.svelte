<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import { AlertTriangle, Check, ListChecks, RefreshCw, X } from "@lucide/svelte";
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

  function isBookDuplicatedInChallenge(challenge: ReadingChallenge): boolean {
    return mode === "shortlist"
      ? challenge.duplicate_candidate_ids.includes(bookId)
      : challenge.duplicate_read_ids.includes(bookId);
  }

  function hasOtherAssignmentInChallenge(
    challenge: ReadingChallenge,
    excludePromptId: number,
  ): boolean {
    return challenge.prompts.some(
      (prompt) => prompt.id !== excludePromptId && isAssignedToPrompt(prompt),
    );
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
  function positionPromptMenu(
    node: HTMLElement,
    initial: { open: boolean; panelId: string },
  ) {
    let current = initial;
    let observer: ResizeObserver | null = null;
    let listening = false;

    const clearInlinePosition = (panelEl: HTMLElement | null) => {
      if (!panelEl) return;
      panelEl.style.removeProperty("left");
      panelEl.style.removeProperty("top");
      panelEl.style.removeProperty("max-height");
    };

    const syncPosition = () => {
      if (!current.open || typeof window === "undefined") return;
      const panelEl =
        (document.getElementById(current.panelId) as HTMLElement | null) ??
        node.closest<HTMLElement>('[role="dialog"]');
      if (!panelEl) return;
      const siteHeaderEl = document.querySelector<HTMLElement>(
        "[data-sticky-shell] > header",
      );
      const mobileNavEl = document.querySelector<HTMLElement>(
        '[data-sticky-shell] > nav[aria-label="Mobile navigation"]',
      );
      const triggerEl = Array.from(
        document.querySelectorAll<HTMLElement>(
          "[data-popover-root] > button[aria-controls]",
        ),
      ).find((btn) => btn.getAttribute("aria-controls") === current.panelId);
      if (!triggerEl) return;

      const vw = window.innerWidth;
      const vh = window.innerHeight;
      let headerBottom = 0;
      if (siteHeaderEl) {
        const headerPos = getComputedStyle(siteHeaderEl).position;
        if (headerPos === "sticky" || headerPos === "fixed") {
          headerBottom = Math.max(0, siteHeaderEl.getBoundingClientRect().bottom);
        }
      }
      const minTop = Math.max(8, Math.ceil(headerBottom + 8));

      let bottomLimit = vh;
      if (mobileNavEl) {
        const navStyle = getComputedStyle(mobileNavEl);
        if (navStyle.display !== "none") {
          bottomLimit = Math.min(
            vh,
            Math.max(0, mobileNavEl.getBoundingClientRect().top),
          );
        }
      }
      const maxBottom = Math.max(minTop + 80, Math.floor(bottomLimit - 8));
      panelEl.style.maxHeight = `${Math.max(80, maxBottom - minTop)}px`;

      const triggerRect = triggerEl.getBoundingClientRect();
      const panelRect = panelEl.getBoundingClientRect();
      const panelWidth =
        panelRect.width || Math.min(320, Math.max(180, vw - 16));
      const panelHeight = panelRect.height || 200;

      const rawLeft = triggerRect.left;
      const clampedLeft = Math.min(
        Math.max(8, Math.round(rawLeft)),
        Math.max(8, Math.floor(vw - panelWidth - 8)),
      );

      const GAP = 8;
      const belowTop = Math.max(minTop, triggerRect.bottom + GAP);
      const aboveTop = triggerRect.top - GAP - panelHeight;
      const spaceBelow = maxBottom - (triggerRect.bottom + GAP);
      const spaceAbove = triggerRect.top - GAP - minTop;

      let nextTop: number;
      if (belowTop + panelHeight <= maxBottom || spaceBelow >= spaceAbove) {
        nextTop = Math.round(
          Math.min(belowTop, Math.max(minTop, maxBottom - panelHeight)),
        );
      } else if (aboveTop >= minTop) {
        nextTop = Math.round(
          Math.min(aboveTop, Math.max(minTop, maxBottom - panelHeight)),
        );
      } else {
        nextTop = minTop;
      }

      panelEl.style.left = `${clampedLeft}px`;
      panelEl.style.top = `${nextTop}px`;
    };

    const startListening = () => {
      if (listening || typeof window === "undefined") return;
      listening = true;
      window.addEventListener("resize", syncPosition);
      window.addEventListener("scroll", syncPosition, true);
      if (typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(syncPosition);
        observer.observe(node);
      }
      requestAnimationFrame(syncPosition);
    };

    const stopListening = () => {
      if (!listening || typeof window === "undefined") return;
      listening = false;
      window.removeEventListener("resize", syncPosition);
      window.removeEventListener("scroll", syncPosition, true);
      observer?.disconnect();
      observer = null;
      const panelEl =
        (document.getElementById(current.panelId) as HTMLElement | null) ??
        node.closest<HTMLElement>('[role="dialog"]');
      clearInlinePosition(panelEl);
    };

    if (current.open) startListening();

    return {
      update(next: { open: boolean; panelId: string }) {
        current = next;
        if (current.open) {
          startListening();
          syncPosition();
        } else {
          stopListening();
        }
      },
      destroy() {
        stopListening();
      },
    };
  }
</script>

{#if activeChallenges.length > 0}
  <PopoverDialog
    bind:open
    topLayer
    triggerClass={compact
      ? "btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
      : "btn btn-sm btn-reflow min-h-10 preset-tonal-surface"}
    triggerLabel={`Assign ${bookTitle} to a challenge prompt`}
    dialogLabel={`Assign ${bookTitle} to a challenge prompt`}
    panelClass="fixed left-0 top-0 right-auto bottom-auto z-50 m-0 min-w-0 w-[min(20rem,calc(100vw-1rem))] overflow-x-hidden overflow-y-auto rounded-xl border border-surface-300-700 bg-surface-50-950 p-3 shadow-xl"
  >
    {#snippet trigger()}
      <ListChecks size={compact ? 14 : 15} aria-hidden="true" />
      <span>
        {assignedCount > 0 ? `Prompt (${assignedCount})` : "Assign to prompt"}
      </span>
    {/snippet}
    {#snippet children({ close, panelId })}
      <div
        class="space-y-2.5"
        data-assign-to-prompt-panel
        use:positionPromptMenu={{ open, panelId }}
      >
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
            {@const isBingo = challenge.layout_mode === "bingo"}
            {@const bookDuplicatedHere = isBingo && isBookDuplicatedInChallenge(challenge)}
            <div class="space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <p class="truncate text-xs font-semibold text-surface-800-200">
                  {challenge.title}{#if challenge.year} ({challenge.year}){/if}{#if isBingo && challenge.grid_size} · {challenge.grid_size}×{challenge.grid_size} Bingo{/if}
                </p>
                <span class="shrink-0 text-[11px] text-surface-600-400 tabular-nums">
                  {challenge.completed_prompts}/{challenge.total_prompts}
                </span>
              </div>
              {#if bookDuplicatedHere}
                <p
                  data-assign-duplicate-warning={challenge.id}
                  class="flex items-center gap-1 rounded-md border border-warning-500/40 bg-warning-500/10 px-2 py-1 text-[11px] font-medium text-warning-800-200"
                >
                  <AlertTriangle size={12} class="shrink-0 text-warning-600-400" aria-hidden="true" />
                  <span>Assigned to multiple squares on this bingo board</span>
                </p>
              {/if}
              <ul class="space-y-1">
                {#each challenge.prompts as prompt (prompt.id)}
                  {@const assigned = isAssignedToPrompt(prompt)}
                  {@const busy = pendingPromptId === prompt.id}
                  {@const wouldDuplicate =
                    isBingo && !assigned && hasOtherAssignmentInChallenge(challenge, prompt.id)}
                  {@const isDuplicateHere = isBingo && assigned && bookDuplicatedHere}
                  <li class="flex items-center justify-between gap-2 rounded-lg border border-surface-300-700/40 bg-surface-100-900/60 px-2 py-1.5">
                    <div class="min-w-0 flex-1">
                      <p class="truncate text-xs font-medium text-surface-950-50" title={prompt.title}>
                        {#if prompt.row !== null && prompt.col !== null}
                          <span class="mr-1 text-[10px] font-normal text-surface-500 tabular-nums">
                            R{prompt.row + 1}·C{prompt.col + 1}
                          </span>
                        {/if}
                        {prompt.title}
                      </p>
                      <p class="truncate text-[11px] text-surface-600-400">
                        {#if prompt.completed && prompt.completed_book}
                          Completed: {prompt.completed_book.title}
                        {:else if prompt.planned_book}
                          Planned: {prompt.planned_book.title}
                        {:else if prompt.is_free_space}
                          Free space (completed)
                        {:else}
                          Open prompt
                        {/if}
                      </p>
                      {#if isDuplicateHere || wouldDuplicate}
                        <p
                          data-prompt-duplicate-warning={prompt.id}
                          class="mt-0.5 flex items-center gap-1 text-[10px] font-medium text-warning-800-200"
                        >
                          <AlertTriangle size={10} class="shrink-0 text-warning-600-400" aria-hidden="true" />
                          <span>
                            {isDuplicateHere
                              ? "Duplicate on this board"
                              : "Already on this board (duplicate)"}
                          </span>
                        </p>
                      {/if}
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
