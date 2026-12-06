<script lang="ts">
  import { Check, RefreshCw, Trash, X } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import RadioGroup from "#lib/components/RadioGroup.svelte";
  import type { ReadingHistoryDeleteTarget } from "#lib/reading-history-delete.js";
  import type { RemoveReadBookItem } from "./types.js";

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
    targetStatus = $bindable<ReadingHistoryDeleteTarget>("discover"),
    pending = false,
    error = "",
    warnGoodreadsFeedSync = false,
    restoreFocus = true,
    opener = undefined,
    fallback = undefined,
    onClose,
    onConfirm,
  }: {
    item: RemoveReadBookItem | null;
    targetStatus?: ReadingHistoryDeleteTarget;
    pending?: boolean;
    error?: string;
    warnGoodreadsFeedSync?: boolean;
    restoreFocus?: boolean;
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    onClose: () => void;
    onConfirm: () => void;
  } = $props();
</script>

{#if item}
  <ModalDialog
    id="remove-read-dialog"
    open={Boolean(item)}
    closeOnBackdrop={!pending}
    {restoreFocus}
    {opener}
    {fallback}
    ariaLabelledby="remove-read-title"
    ariaDescribedby={warnGoodreadsFeedSync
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

      {#if warnGoodreadsFeedSync}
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
          onConfirm();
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
