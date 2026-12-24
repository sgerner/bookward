<script lang="ts">
  import { Copy, Quote } from "@lucide/svelte";
  import PopoverDialog from "#lib/components/PopoverDialog.svelte";
  import {
    CITATION_STYLE_LABELS,
    copyCitationText,
    formatCitation,
    resolveCitationTitle,
    type CitationBookInput,
    type CitationStyle,
  } from "#lib/citations.js";

  const CITATION_STYLES: readonly CitationStyle[] = [
    "apa",
    "mla",
    "chicago",
    "bibtex",
  ];

  let {
    book,
    controlId,
    compact = false,
    class: className = "",
    onSuccess,
    onError,
  }: {
    book: CitationBookInput;
    controlId: string;
    compact?: boolean;
    class?: string;
    onSuccess?: (message: string) => void;
    onError?: (message: string) => void;
  } = $props();

  let open = $state(false);

  const bookTitle = $derived(resolveCitationTitle(book));
  const panelId = $derived(`copy-citation-panel-${controlId}`);

  function positionCitationMenu(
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
        panelRect.width || Math.min(224, Math.max(180, vw - 32));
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

  async function handleCopyFormat(
    style: CitationStyle,
    close: (restoreFocus?: boolean) => void,
  ) {
    const formatted = formatCitation(book, style);
    const label = CITATION_STYLE_LABELS[style];
    const successMessage =
      style === "bibtex"
        ? `Copied BibTeX citation for ${bookTitle}.`
        : `Copied ${label} citation for ${bookTitle}.`;
    const clipboard =
      typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    const result = await copyCitationText(formatted, successMessage, clipboard);
    close(true);
    if (result.error) {
      onError?.(result.message);
    } else {
      onSuccess?.(result.message);
    }
  }
</script>

<PopoverDialog
  bind:open
  topLayer
  {panelId}
  class={`relative shrink-0 ${className}`.trim()}
  triggerClass={`btn btn-reflow ${compact ? "btn-xs min-h-8 gap-1" : "btn-sm min-h-10 gap-1.5"} ${open ? "preset-tonal-primary border border-primary-500/50" : "preset-tonal-surface border border-surface-300-700/40"}`}
  triggerLabel={`Cite ${bookTitle}`}
  triggerCardAction="cite"
  dialogLabel={`Copy citation for ${bookTitle}`}
  panelClass="fixed left-0 top-0 right-auto bottom-auto z-50 m-0 min-w-0 w-[min(14rem,calc(100vw-2rem))] overflow-x-hidden overflow-y-auto rounded-container border border-surface-200-800 preset-filled-surface-50-950 p-1.5 text-left normal-case shadow-xl"
>
  {#snippet trigger()}
    <Quote size={compact ? 12 : 15} aria-hidden="true" />
    <span>Cite</span>
  {/snippet}
  {#snippet children({ close, panelId: activePanelId })}
    <div
      use:positionCitationMenu={{ open, panelId: activePanelId }}
      class="flex flex-col gap-0.5"
    >
      <div class="mb-0.5 border-b border-surface-200-800 px-2.5 py-1.5">
        <p class="text-[11px] font-medium uppercase tracking-wider text-surface-600-400">
          Copy citation
        </p>
      </div>
      {#each CITATION_STYLES as style (style)}
        <button
          type="button"
          data-copy-citation-format={style}
          class="focus-ring flex min-h-9 w-full items-center justify-between gap-2 rounded-base px-2.5 py-1.5 text-left text-sm text-surface-950-50 transition-colors hover:bg-surface-200-800/70"
          onclick={() => void handleCopyFormat(style, close)}
        >
          <span>{CITATION_STYLE_LABELS[style]}</span>
          <Copy
            size={14}
            aria-hidden="true"
            class="shrink-0 text-surface-600-400"
          />
        </button>
      {/each}
    </div>
  {/snippet}
</PopoverDialog>
