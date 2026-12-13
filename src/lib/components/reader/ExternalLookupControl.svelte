<script lang="ts">
  import { ChevronDown, ExternalLink, Library } from "@lucide/svelte";
  import PopoverDialog from "#lib/components/PopoverDialog.svelte";
  import {
    resolveExternalLinksForBook,
    type ExternalLinkBook,
    type ExternalLinkTemplate,
  } from "#lib/external-links.js";

  let {
    book,
    templates = [],
    controlId,
    onManageLinks,
    compact = false,
    class: className = "",
  }: {
    book: ExternalLinkBook;
    templates?: readonly ExternalLinkTemplate[];
    controlId: string;
    onManageLinks?: () => void;
    compact?: boolean;
    class?: string;
  } = $props();

  let open = $state(false);

  const links = $derived(resolveExternalLinksForBook(templates, book));
  const bookTitle = $derived((book.title ?? "").trim() || "this book");
  const panelId = $derived(`external-lookup-panel-${controlId}`);

  function positionLookupMenu(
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
        panelRect.width || Math.min(240, Math.max(180, vw - 32));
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
</script>

{#if links.length === 1}
  {@const singleLink = links[0]}
  <a
    href={singleLink.href}
    target="_blank"
    rel="noopener noreferrer"
    data-card-action="external-lookup"
    data-external-lookup-single={singleLink.id}
    class={`btn btn-reflow ${compact ? "btn-xs min-h-9" : "btn-sm min-h-10"} preset-tonal-surface border border-surface-300-700/40 ${className}`.trim()}
    aria-label={`Look up ${bookTitle} on ${singleLink.label} (opens in a new tab)`}
  >
    <Library size={compact ? 14 : 15} aria-hidden="true" />
    <span>{singleLink.label}</span>
    <ExternalLink size={compact ? 13 : 14} aria-hidden="true" class="opacity-75" />
  </a>
{:else if links.length > 1}
  <PopoverDialog
    bind:open
    topLayer
    {panelId}
    class={`relative shrink-0 ${className}`.trim()}
    triggerClass={`btn btn-reflow ${compact ? "btn-xs min-h-9" : "btn-sm min-h-10"} ${open ? "preset-tonal-primary border border-primary-500/50" : "preset-tonal-surface border border-surface-300-700/40"}`}
    triggerLabel={`Look up ${bookTitle} in external catalogs`}
    triggerCardAction="external-lookup-menu"
    dialogLabel={`External lookup links for ${bookTitle}`}
    panelClass="fixed left-0 top-0 right-auto bottom-auto z-50 m-0 min-w-0 w-[min(15rem,calc(100vw-2rem))] overflow-x-hidden overflow-y-auto rounded-container border border-surface-200-800 preset-filled-surface-50-950 p-1.5 text-left normal-case shadow-xl"
  >
    {#snippet trigger()}
      <Library size={compact ? 14 : 15} aria-hidden="true" />
      <span>Look up</span>
      <ChevronDown
        size={compact ? 14 : 15}
        aria-hidden="true"
        class={open
          ? "rotate-180 transition-transform duration-150"
          : "transition-transform duration-150"}
      />
    {/snippet}
    {#snippet children({ close, panelId: activePanelId })}
      <div
        use:positionLookupMenu={{ open, panelId: activePanelId }}
        class="flex flex-col gap-0.5"
      >
        {#each links as link (link.id)}
          <a
            href={link.href}
            target="_blank"
            rel="noopener noreferrer"
            data-external-lookup-item={link.id}
            class="focus-ring flex min-h-10 items-center justify-between gap-2 rounded-base px-3 py-2 text-sm text-surface-950-50 transition-colors hover:bg-surface-200-800/70"
            onclick={() => close(false)}
          >
            <span class="min-w-0 truncate">{link.label}</span>
            <ExternalLink
              size={14}
              aria-hidden="true"
              class="shrink-0 text-surface-600-400"
            />
          </a>
        {/each}
        {#if onManageLinks}
          <div class="my-1 border-t border-surface-200-800"></div>
          <button
            type="button"
            data-external-lookup-manage
            class="focus-ring block w-full rounded-base px-3 py-2 text-left text-xs font-medium text-surface-600-400 transition-colors hover:bg-surface-200-800/70 hover:text-primary-600-400"
            onclick={() => {
              close(false);
              onManageLinks();
            }}
          >
            Manage links in Settings
          </button>
        {/if}
      </div>
    {/snippet}
  </PopoverDialog>
{/if}
