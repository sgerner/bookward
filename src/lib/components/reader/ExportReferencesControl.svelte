<script lang="ts">
  import { ChevronDown, Copy, Download } from "@lucide/svelte";
  import PopoverDialog from "#lib/components/PopoverDialog.svelte";
  import {
    buildReferenceExportFilename,
    copyCitationText,
    downloadReferenceFile,
    formatBibliography,
    formatBibtexLibrary,
    formatRisLibrary,
    type CitationBookInput,
    type ReferenceExportFormat,
  } from "#lib/citations.js";

  let {
    books,
    exportName,
    controlId,
    loadedCount,
    totalCount = null,
    partial = false,
    partialMessage = "",
    scopeNoun = "view",
    includeCopyBibliography = true,
    compact = false,
    triggerVariant = "surface",
    class: className = "",
    onSuccess,
    onError,
  }: {
    books: readonly CitationBookInput[];
    exportName: string;
    controlId: string;
    loadedCount?: number;
    totalCount?: number | null;
    partial?: boolean;
    partialMessage?: string;
    scopeNoun?: string;
    includeCopyBibliography?: boolean;
    compact?: boolean;
    triggerVariant?: "primary" | "surface";
    class?: string;
    onSuccess?: (message: string) => void;
    onError?: (message: string) => void;
  } = $props();

  let open = $state(false);

  const resolvedLoadedCount = $derived(loadedCount ?? books.length);
  const isPartial = $derived(
    partial || (totalCount !== null && totalCount > resolvedLoadedCount),
  );
  const panelId = $derived(`export-references-panel-${controlId}`);
  const footerNote = $derived.by(() => {
    if (isPartial) {
      if (partialMessage.trim()) return partialMessage.trim();
      if (totalCount !== null && totalCount > resolvedLoadedCount) {
        return `Exports ${resolvedLoadedCount} currently loaded of ${totalCount} matching books.`;
      }
      return `Exports the ${resolvedLoadedCount} currently loaded ${resolvedLoadedCount === 1 ? "book" : "books"} in this ${scopeNoun}.`;
    }
    return `Exports all ${resolvedLoadedCount} loaded ${resolvedLoadedCount === 1 ? "book" : "books"} in this ${scopeNoun}`;
  });

  function positionExportMenu(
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
        panelRect.width || Math.min(256, Math.max(200, vw - 32));
      const panelHeight = panelRect.height || 180;

      const rawLeft = triggerRect.right - panelWidth;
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
        nextTop = Math.round(aboveTop);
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

  function handleDownload(
    format: ReferenceExportFormat,
    close: (restoreFocus?: boolean) => void,
  ) {
    if (books.length === 0) return;
    const content =
      format === "bibtex" ? formatBibtexLibrary(books) : formatRisLibrary(books);
    const filename = buildReferenceExportFilename(exportName, format);
    const result = downloadReferenceFile({
      content,
      filename,
      format,
      itemCount: books.length,
    });
    close(true);
    if (result.error) {
      onError?.(result.message);
    } else {
      onSuccess?.(result.message);
    }
  }

  async function handleCopyBibliography(
    close: (restoreFocus?: boolean) => void,
  ) {
    if (books.length === 0) return;
    const bibliography = formatBibliography(books, "apa");
    const noun = books.length === 1 ? "book" : "books";
    const clipboard =
      typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    const result = await copyCitationText(
      bibliography,
      `Copied APA bibliography for ${books.length} ${noun}.`,
      clipboard,
    );
    close(true);
    if (result.error) {
      onError?.(result.message);
    } else {
      onSuccess?.(result.message);
    }
  }

  const baseTriggerSize = $derived(
    compact ? "btn btn-xs btn-reflow min-h-8 gap-1" : "btn btn-sm btn-reflow min-h-11 gap-1.5",
  );
  const triggerTone = $derived(
    triggerVariant === "primary"
      ? "preset-filled-primary-500"
      : open
        ? "preset-tonal-primary border border-primary-500/50"
        : "preset-tonal-surface",
  );
</script>

{#if books.length === 0}
  <button
    type="button"
    disabled
    data-export-references-trigger={controlId}
    class={`${baseTriggerSize} shrink-0 ${triggerVariant === "primary" ? "preset-filled-primary-500" : "preset-tonal-surface"} ${className}`.trim()}
  >
    <Download size={compact ? 12 : 15} aria-hidden="true" />
    <span>Export references</span>
    <ChevronDown size={compact ? 12 : 15} aria-hidden="true" />
  </button>
{:else}
  <PopoverDialog
    bind:open
    topLayer
    {panelId}
    class={`relative shrink-0 ${className}`.trim()}
    triggerClass={`${baseTriggerSize} shrink-0 ${triggerTone}`}
    triggerLabel="Export references"
    triggerCardAction="export-references"
    dialogLabel="Export references"
    panelClass="fixed left-0 top-0 right-auto bottom-auto z-50 m-0 min-w-0 w-[min(16rem,calc(100vw-2rem))] overflow-x-hidden overflow-y-auto rounded-container border border-surface-200-800 preset-filled-surface-50-950 p-1.5 text-left normal-case shadow-xl"
  >
    {#snippet trigger()}
      <Download size={compact ? 12 : 15} aria-hidden="true" />
      <span>Export references</span>
      <ChevronDown
        size={compact ? 12 : 15}
        aria-hidden="true"
        class={open
          ? "rotate-180 transition-transform duration-150"
          : "transition-transform duration-150"}
      />
    {/snippet}
    {#snippet children({ close, panelId: activePanelId })}
      <div
        use:positionExportMenu={{ open, panelId: activePanelId }}
        class="flex flex-col gap-0.5"
      >
        <button
          type="button"
          data-export-references-format="bibtex"
          class="focus-ring flex min-h-9 w-full items-center justify-between gap-2 rounded-base px-3 py-2 text-left text-sm text-surface-950-50 transition-colors hover:bg-surface-200-800/70"
          onclick={() => handleDownload("bibtex", close)}
        >
          <span>Download BibTeX (.bib)</span>
          <span class="font-mono text-xs text-surface-600-400">.bib</span>
        </button>
        <button
          type="button"
          data-export-references-format="ris"
          class="focus-ring flex min-h-9 w-full items-center justify-between gap-2 rounded-base px-3 py-2 text-left text-sm text-surface-950-50 transition-colors hover:bg-surface-200-800/70"
          onclick={() => handleDownload("ris", close)}
        >
          <span>Download RIS (.ris)</span>
          <span class="font-mono text-xs text-surface-600-400">.ris</span>
        </button>
        {#if includeCopyBibliography}
          <button
            type="button"
            data-export-references-format="bibliography"
            class="focus-ring flex min-h-9 w-full items-center justify-between gap-2 rounded-base px-3 py-2 text-left text-sm text-surface-950-50 transition-colors hover:bg-surface-200-800/70"
            onclick={() => void handleCopyBibliography(close)}
          >
            <span>Copy bibliography</span>
            <Copy
              size={14}
              aria-hidden="true"
              class="shrink-0 text-surface-600-400"
            />
          </button>
        {/if}
        <div
          data-export-references-note
          class="mt-1 border-t border-surface-200-800 px-3 pt-2 pb-1 text-[11px] leading-4 text-surface-600-400"
        >
          {footerNote}
        </div>
      </div>
    {/snippet}
  </PopoverDialog>
{/if}
