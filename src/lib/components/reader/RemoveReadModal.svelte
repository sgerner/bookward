<script module lang="ts">
  import { tick } from "svelte";
  import { resolveFocusTarget, type FocusTarget } from "#lib/actions/modal-focus.js";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import type { ScoreMutationFence } from "#lib/job-tracker.js";
  import {
    buildReadDeletionFocusTargets,
    formatReadRemovalConfirmation,
    preserveFocusAfterReadDeletion,
    shouldWarnGoodreadsFeedSync,
    type ReadingHistoryDeleteTarget,
    type RestoredCandidateSummary,
  } from "#lib/reading-history-delete.js";
  import type { RemoveReadBookItem } from "./types.js";

  export type RemoveReadDeletedResult = {
    deletedId: number;
    updatedCandidateIds: Set<number>;
    restoredCandidates: RestoredCandidateSummary[];
    stillSuppressed: boolean;
  };

  async function executeRemoveRead(params: {
    item: RemoveReadBookItem;
    surface: "history" | "recent";
    targetStatus: ReadingHistoryDeleteTarget;
    nextFocusId: number | null;
    profileHeaders: Record<string, string>;
    getEpoch?: () => number;
    beginScoreMutation?: (actionKey: string) => ScoreMutationFence;
    onScoreJobQueued?: (actionKey: string, payload: unknown, trackedSeq?: number) => void;
    setPending: (next: boolean) => void;
    setError: (next: string) => void;
    setRestoreFocus: (next: boolean) => void;
    onDeleted?: (result: RemoveReadDeletedResult) => void;
    announceActionSuccess?: (message: string) => void;
    onAfterDeleteRefresh?: () => Promise<void> | void;
    isFocusLost?: () => boolean;
  }): Promise<void> {
    const {
      item,
      surface,
      targetStatus,
      nextFocusId,
      profileHeaders,
      getEpoch,
      beginScoreMutation,
      onScoreJobQueued,
      setPending,
      setError,
      setRestoreFocus,
      onDeleted,
      announceActionSuccess,
      onAfterDeleteRefresh,
      isFocusLost,
    } = params;
    const expectedEpoch = getEpoch?.();
    setPending(true);
    setError("");
    const mutationFence = beginScoreMutation?.("history-delete") ?? null;
    try {
      const response = await fetch(`/api/reading-history/${item.id}`, {
        method: "DELETE",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ target_status: targetStatus }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        deleted_id?: number;
        target_status?: string;
        updated_candidate_ids?: number[];
        restored_candidates?: RestoredCandidateSummary[];
        still_suppressed_by_other_read?: boolean;
        job_id?: string | number | null;
        message?: string;
        detail?: string;
      };
      if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
        setPending(false);
        return;
      }
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Could not remove this book from read history.",
          ),
        );
      }
      onScoreJobQueued?.("history-delete", payload, mutationFence?.seq);
      mutationFence?.finish();
      const deletedId =
        typeof payload.deleted_id === "number" ? payload.deleted_id : item.id;
      const updatedCandidateIds = new Set(
        Array.isArray(payload.updated_candidate_ids)
          ? payload.updated_candidate_ids.filter(
              (cid): cid is number => Number.isInteger(cid) && cid > 0,
            )
          : [],
      );
      const restoredCandidates = Array.isArray(payload.restored_candidates)
        ? payload.restored_candidates
        : [];
      const stillSuppressed = Boolean(payload.still_suppressed_by_other_read);

      setRestoreFocus(false);
      await tick();
      setPending(false);
      setError("");
      onDeleted?.({
        deletedId,
        updatedCandidateIds,
        restoredCandidates,
        stillSuppressed,
      });

      await tick();
      preserveFocusAfterReadDeletion({
        surface,
        nextFocusId,
        deletedId,
      });
      announceActionSuccess?.(
        formatReadRemovalConfirmation({
          title: item.title,
          targetStatus,
          restoredCandidates,
          stillSuppressedByOtherRead: stillSuppressed,
        }),
      );

      try {
        await onAfterDeleteRefresh?.();
      } catch {
        // Post-delete background slice refresh failure should not surface as a modal delete failure.
      }
      await tick();
      if (isFocusLost?.()) {
        preserveFocusAfterReadDeletion({
          surface,
          nextFocusId,
          deletedId,
        });
      }
    } catch (err) {
      if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
        setPending(false);
        return;
      }
      setError(
        clientFetchErrorMessage(
          err,
          "Could not remove this book from read history.",
        ),
      );
      setPending(false);
      await tick();
      if (typeof document !== "undefined") {
        const dialogEl = document.getElementById("remove-read-dialog");
        if (
          dialogEl &&
          (!document.activeElement ||
            document.activeElement === dialogEl ||
            !dialogEl.contains(document.activeElement))
        ) {
          resolveFocusTarget(
            [
              "[data-remove-read-submit]",
              '[role="radio"][tabindex="0"]',
              '[role="radio"]',
            ],
            dialogEl,
          )?.focus({ preventScroll: true });
        }
      }
    } finally {
      mutationFence?.finish();
    }
  }
</script>

<script lang="ts">
  import { Check, RefreshCw, Trash, X } from "@lucide/svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import RadioGroup from "#lib/components/RadioGroup.svelte";

  type StatusOption = {
    value: ReadingHistoryDeleteTarget;
    label: string;
    description: string;
  };

  const STATUS_OPTIONS: readonly StatusOption[] = [
    {
      value: "discover",
      label: "Return to Discover",
      description:
        "Eligible again for Discover when its source and catalog quality qualify.",
    },
    {
      value: "shortlist",
      label: "Move to Shortlist",
      description: "Keep it saved on your Shortlist to read later.",
    },
  ];

  let {
    item,
    surface = "history",
    nextFocusId = null,
    targetStatus = $bindable<ReadingHistoryDeleteTarget>("discover"),
    pending = $bindable(false),
    error = $bindable(""),
    warnGoodreadsFeedSync = undefined,
    goodreadsUrl = undefined,
    restoreFocus = $bindable(true),
    opener = undefined,
    fallback = undefined,
    profileHeaders = {},
    getEpoch = undefined,
    beginScoreMutation = undefined,
    onScoreJobQueued = undefined,
    onDeleted = undefined,
    announceActionSuccess = undefined,
    onAfterDeleteRefresh = undefined,
    isFocusLost = undefined,
    onClose,
    onConfirm = undefined,
  }: {
    item: RemoveReadBookItem | null;
    surface?: "history" | "recent";
    nextFocusId?: number | null;
    targetStatus?: ReadingHistoryDeleteTarget;
    pending?: boolean;
    error?: string;
    warnGoodreadsFeedSync?: boolean;
    goodreadsUrl?: string | null;
    restoreFocus?: boolean;
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    profileHeaders?: Record<string, string>;
    getEpoch?: () => number;
    beginScoreMutation?: (actionKey: string) => ScoreMutationFence;
    onScoreJobQueued?: (actionKey: string, payload: unknown, trackedSeq?: number) => void;
    onDeleted?: (result: RemoveReadDeletedResult) => void;
    announceActionSuccess?: (message: string) => void;
    onAfterDeleteRefresh?: () => Promise<void> | void;
    isFocusLost?: () => boolean;
    onClose: () => void;
    onConfirm?: () => void;
  } = $props();

  const resolvedWarnGoodreadsFeedSync = $derived(
    warnGoodreadsFeedSync ?? shouldWarnGoodreadsFeedSync(goodreadsUrl),
  );
  const resolvedFallback = $derived(
    fallback ??
      buildReadDeletionFocusTargets({
        surface,
        nextFocusId,
        deletedId: item?.id ?? null,
      }),
  );

  function handleConfirm() {
    if (pending) return;
    if (onConfirm) {
      onConfirm();
      return;
    }
    if (!item) return;
    void executeRemoveRead({
      item,
      surface,
      targetStatus,
      nextFocusId,
      profileHeaders,
      getEpoch,
      beginScoreMutation,
      onScoreJobQueued,
      setPending: (next) => {
        pending = next;
      },
      setError: (next) => {
        error = next;
      },
      setRestoreFocus: (next) => {
        restoreFocus = next;
      },
      onDeleted,
      announceActionSuccess,
      onAfterDeleteRefresh,
      isFocusLost,
    });
  }
</script>

{#if item}
  <ModalDialog
    id="remove-read-dialog"
    open={Boolean(item)}
    closeOnBackdrop={!pending}
    {restoreFocus}
    {opener}
    fallback={resolvedFallback}
    ariaLabelledby="remove-read-title"
    ariaDescribedby={resolvedWarnGoodreadsFeedSync
      ? "remove-read-description remove-read-goodreads-warning"
      : "remove-read-description"}
    onClose={() => {
      if (!pending) onClose();
    }}
    class="relative isolate max-h-[min(44rem,calc(100dvh-2rem))] w-[min(30rem,calc(100vw-2rem))] rounded-[2rem] border border-error-500/25 preset-filled-surface-50-950 shadow-2xl shadow-surface-950/60 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:flex-col [@media(min-height:28rem)]:overflow-y-hidden"
  >
    <div
      class="flex shrink-0 items-start justify-between gap-3 border-b border-surface-200-800/70 p-4 sm:p-5"
    >
      <div class="flex min-w-0 flex-1 items-start gap-3">
        <span
          class="grid size-10 shrink-0 place-items-center rounded-2xl border border-error-500/25 bg-error-500/10 text-error-600-400"
          aria-hidden="true"
        >
          <Trash size={18} />
        </span>
        <div class="min-w-0 flex-1">
          <h2
            id="remove-read-title"
            class="text-reflow text-lg font-semibold leading-snug tracking-tight text-surface-950-50 sm:text-xl"
          >
            Remove from read
          </h2>
          <p class="text-reflow mt-0.5 text-sm text-surface-700-300">
            {item.title} · {item.author}
          </p>
        </div>
      </div>
      <button
        type="button"
        class="btn btn-icon btn-sm min-h-11 min-w-11 shrink-0 rounded-full preset-tonal-surface"
        aria-label="Close Remove from read dialog"
        aria-disabled={pending}
        onclick={(event) => {
          if (pending) {
            event.preventDefault();
            return;
          }
          onClose();
        }}
      >
        <X size={17} />
      </button>
    </div>

    <div
      class="min-w-0 p-4 sm:p-5 [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:overflow-y-auto"
    >
      <p
        id="remove-read-description"
        class="text-sm leading-6 text-surface-700-300"
      >
        Remove this entry from your reading history and stop using its rating or
        completion date for recommendations.
      </p>

      {#if resolvedWarnGoodreadsFeedSync}
        <div
          id="remove-read-goodreads-warning"
          data-goodreads-sync-warning
          class="mt-3 rounded-xl border border-warning-500/30 preset-tonal-warning p-3 text-xs leading-5"
        >
          <p class="font-semibold text-surface-950-50">
            Goodreads feed sync is active
          </p>
          <p class="mt-0.5 text-surface-800-200">
            If this book is still on your Goodreads read shelf, the next feed
            sync will import it again unless you remove it on Goodreads or
            disconnect the feed.
          </p>
        </div>
      {/if}

      <div class="mt-4">
        <p
          id="remove-read-target-label"
          class="text-sm font-semibold text-surface-950-50"
        >
          Where should this book go?
        </p>
        <RadioGroup
          items={STATUS_OPTIONS}
          bind:value={
            () => targetStatus,
            (next) => {
              if (pending) return;
              if (next === "discover" || next === "shortlist") {
                targetStatus = next;
              }
            }
          }
          getValue={(entry) => entry.value}
          getLabel={(entry) => entry.label}
          labelledBy="remove-read-target-label"
          selectOnMove={!pending}
          busy={pending}
          class="mt-2 grid gap-2"
        >
          {#snippet item(entry, state)}
            <button
              type="button"
              role="radio"
              aria-disabled={pending}
              aria-checked={state.checked}
              tabindex={state.tabIndex}
              data-pending-trigger
              data-active={state.checked ? "true" : "false"}
              data-remove-read-option={entry.value}
              data-modal-initial-focus={state.checked ? "" : undefined}
              class={`focus-ring flex min-h-11 w-full items-start gap-3 rounded-xl border p-3 text-left transition ${
                state.checked
                  ? "border-primary-500 bg-primary-500/12 text-surface-950-50 shadow-sm"
                  : "border-surface-300-700/60 preset-tonal-surface text-surface-900-100"
              }`}
              onclick={(event) => {
                if (pending) {
                  event.preventDefault();
                  return;
                }
                state.select();
              }}
            >
              <span
                aria-hidden="true"
                class={`mt-0.5 grid size-5 shrink-0 place-items-center rounded-full border ${
                  state.checked
                    ? "border-primary-500 bg-primary-500 text-surface-50"
                    : "border-surface-400-600 bg-transparent"
                }`}
              >
                {#if state.checked}
                  <Check size={12} strokeWidth={2.8} />
                {/if}
              </span>
              <span class="min-w-0 flex-1">
                <span class="text-reflow block text-sm font-semibold text-surface-950-50">
                  {entry.label}
                </span>
                <span class="text-reflow mt-0.5 block text-xs leading-5 text-surface-700-300">
                  {entry.description}
                </span>
              </span>
            </button>
          {/snippet}
        </RadioGroup>
      </div>

      {#if error}
        <InlineAlert size="sm" message={error} class="mt-3" />
      {/if}
    </div>

    <div
      class="flex shrink-0 flex-col-reverse gap-2 border-t border-surface-200-800/70 bg-surface-950/5 p-4 sm:flex-row sm:justify-end sm:px-5 sm:py-4"
    >
      <button
        type="button"
        class="btn btn-reflow min-h-11 preset-tonal-surface"
        aria-disabled={pending}
        onclick={(event) => {
          if (pending) {
            event.preventDefault();
            return;
          }
          onClose();
        }}
      >
        Cancel
      </button>
      <button
        type="button"
        data-remove-read-submit
        class="btn btn-reflow min-h-11 preset-filled-error-500"
        aria-disabled={pending}
        aria-busy={pending}
        onclick={(event) => {
          if (pending) {
            event.preventDefault();
            return;
          }
          handleConfirm();
        }}
      >
        {#if pending}
          <RefreshCw size={16} class="animate-spin" /> Removing…
        {:else}
          <Trash size={16} /> Remove from read
        {/if}
      </button>
    </div>
  </ModalDialog>
{/if}
