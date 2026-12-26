<script lang="ts">
  import type { Snippet } from "svelte";
  import { fly } from "svelte/transition";
  import { X } from "@lucide/svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import { motionDuration } from "#lib/motion.js";

  let {
    bookId,
    title,
    author,
    opener,
    notice = null,
    onClose,
    children,
  }: {
    bookId: number;
    title: string;
    author: string;
    opener?: Element | null;
    /** The page's toasts sit behind this dialog, so it repeats the latest one. */
    notice?: { id: number | string; message: string; isError: boolean } | null;
    onClose: () => void;
    children: Snippet;
  } = $props();

  const titleId = $derived(`book-details-title-${bookId}`);
</script>

<ModalDialog
  open
  ariaLabelledby={titleId}
  {opener}
  {onClose}
  class="w-[min(44rem,calc(100vw-2rem))] rounded-container border border-surface-200-800 preset-filled-surface-50-950 p-0 text-left shadow-2xl"
>
  <div data-book-details={bookId} in:fly={{ y: 12, duration: motionDuration(200) }}>
    <header
      class="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-surface-300-700/50 preset-filled-surface-50-950 px-4 py-3 sm:px-6"
    >
      <div class="min-w-0">
        <h2 id={titleId} class="text-reflow text-xl font-semibold tracking-tight">{title}</h2>
        <p class="text-reflow text-sm text-surface-700-300">{author}</p>
      </div>
      <button
        type="button"
        data-book-details-close
        class="btn btn-icon min-h-10 min-w-10 shrink-0 preset-tonal-surface"
        aria-label={`Close details for ${title}`}
        onclick={onClose}
      ><X size={17} aria-hidden="true" /></button>
    </header>
    <div class="flex flex-col gap-5 px-4 py-4 sm:px-6">
      <StatusRegion
        role={notice?.isError ? "alert" : "status"}
        message={notice?.message ?? ""}
        contextKey={notice ? String(notice.id) : undefined}
        immediate
      />
      {#if notice}
        <p
          aria-hidden="true"
          data-book-details-notice
          class={`rounded-lg px-3 py-2 text-sm ${notice.isError ? "preset-tonal-error" : "preset-tonal-success"}`}
        >{notice.message}</p>
      {/if}
      {@render children()}
    </div>
  </div>
</ModalDialog>
