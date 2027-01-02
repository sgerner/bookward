<script lang="ts">
  import type { Snippet } from "svelte";
  import { X } from "@lucide/svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";

  let {
    bookId,
    title,
    author,
    coverUrl = null,
    matchScore = null,
    opener,
    notice = null,
    onClose,
    traitMixer,
    children,
  }: {
    bookId: number;
    title: string;
    author: string;
    coverUrl?: string | null;
    matchScore?: number | null;
    opener?: Element | null;
    /** The page's toasts sit behind this dialog, so it repeats the latest one. */
    notice?: { id: number | string; message: string; isError: boolean } | null;
    onClose: () => void;
    traitMixer?: Snippet;
    children: Snippet;
  } = $props();

  const hideImage = (event: Event) => {
    (event.currentTarget as HTMLImageElement).hidden = true;
  };
  const titleId = $derived(`book-details-title-${bookId}`);
</script>

<ModalDialog
  open
  ariaLabelledby={titleId}
  {opener}
  {onClose}
  class="w-[min(44rem,calc(100vw-2rem))] rounded-container border border-surface-200-800 preset-filled-surface-50-950 p-0 text-left shadow-2xl"
>
  <div data-book-details={bookId}>
    <div class="sticky top-0 z-20 flex h-0 justify-end">
      <button
        type="button"
        data-book-details-close
        class="btn btn-icon mr-3 mt-3 min-h-10 min-w-10 shrink-0 preset-filled-surface-50-950 shadow-lg"
        aria-label={`Close details for ${title}`}
        onclick={onClose}
      ><X size={17} aria-hidden="true" /></button>
    </div>
    <header class="relative isolate flex flex-wrap items-end gap-4 overflow-hidden px-4 pb-4 pt-5 sm:gap-6 sm:px-6 sm:pt-6">
      {#if coverUrl}
        <!-- The cover's own colors, softened enough to keep text readable. -->
        <div class="pointer-events-none absolute inset-0 -z-10" aria-hidden="true">
          <img class="h-full w-full scale-125 object-cover blur-2xl saturate-150" src={coverUrl} alt="" width="160" height="240" onerror={hideImage} />
          <div class="absolute inset-0 bg-surface-50-950/80"></div>
        </div>
        <img
          class="w-20 shrink-0 rounded-base object-cover shadow-xl sm:w-32"
          src={coverUrl}
          alt=""
          width="128"
          height="192"
          onerror={hideImage}
        />
      {/if}
      <div class="min-w-[min(100%,10rem)] flex-1 pr-[min(3rem,15%)] sm:pr-12">
        <h2 id={titleId} class="text-reflow text-xl font-semibold tracking-tight sm:text-3xl">{title}</h2>
        <p class="mt-1 text-reflow text-base text-surface-800-200">{author}</p>
        {#if matchScore !== null}
          <span
            class="badge mt-3 preset-filled-tertiary-500 text-sm font-semibold tabular-nums"
            title="Relative ranking score, not a probability or star rating"
          >Match {matchScore}</span>
        {/if}
      </div>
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
      {#if traitMixer}
        {@render traitMixer()}
      {/if}
    </div>
  </div>
</ModalDialog>
