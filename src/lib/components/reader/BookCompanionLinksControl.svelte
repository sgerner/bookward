<script lang="ts">
  import { tick } from "svelte";
  import { ExternalLink, Link2 } from "@lucide/svelte";
  import {
    MAX_COMPANION_LINK_NOTE_LENGTH,
    MAX_COMPANION_LINK_TITLE_LENGTH,
    MAX_COMPANION_LINK_URL_LENGTH,
    normalizeBookCompanionLinks,
    parseBookCompanionLinkPayload,
    type BookCompanionLink,
    type BookCompanionLinkInput,
  } from "#lib/book-companion-links.js";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";

  type Props = {
    itemId: number;
    scope: "shortlist" | "history" | "discover";
    bookTitle: string;
    links?: readonly BookCompanionLink[];
    profileHeaders?: Record<string, string>;
    pending?: boolean;
    error?: string;
    onCreate?: (input: BookCompanionLinkInput) => Promise<boolean>;
    onUpdate?: (
      linkId: number,
      input: BookCompanionLinkInput,
    ) => Promise<boolean>;
    onDelete?: (linkId: number) => Promise<boolean>;
    onLinksChange?: (links: BookCompanionLink[]) => void;
  };

  let {
    itemId,
    scope,
    bookTitle,
    links,
    profileHeaders = {},
    pending = false,
    error = "",
    onCreate,
    onUpdate,
    onDelete,
    onLinksChange,
  }: Props = $props();

  let loadedLinks = $state<BookCompanionLink[]>([]);
  let internalPending = $state(false);
  let internalError = $state("");

  let editorOpen = $state(false);
  let editingLinkId = $state<number | null>(null);
  let linkTitle = $state("");
  let linkUrl = $state("");
  let linkNote = $state("");
  let localError = $state("");

  const isControlled = $derived(links !== undefined);
  const endpointBase = $derived(
    scope === "history"
      ? `/api/reading-history/${itemId}/companion-links`
      : `/api/recommendations/${itemId}/companion-links`,
  );
  const normalizedLinks = $derived(
    normalizeBookCompanionLinks(isControlled ? links : loadedLinks),
  );
  const hasLinks = $derived(normalizedLinks.length > 0);
  const effectivePending = $derived(pending || internalPending);
  const effectiveError = $derived(localError || error || internalError);

  $effect(() => {
    if (isControlled) return;
    const url = endpointBase;
    const headers = { ...profileHeaders };
    let cancelled = false;
    loadedLinks = [];
    internalError = "";
    void (async () => {
      try {
        const response = await fetch(url, { headers });
        if (!response.ok) return;
        const payload = (await response.json()) as {
          companion_links?: unknown;
        };
        if (!cancelled) {
          loadedLinks = normalizeBookCompanionLinks(payload.companion_links);
        }
      } catch {
        // Keep empty list when offline/unavailable; mutations surface explicit errors.
      }
    })();
    return () => {
      cancelled = true;
    };
  });

  function resetDraft() {
    editingLinkId = null;
    linkTitle = "";
    linkUrl = "";
    linkNote = "";
    localError = "";
  }

  function openEditorForNew() {
    if (effectivePending) return;
    resetDraft();
    editorOpen = true;
  }

  function openEditorForLink(link: BookCompanionLink) {
    if (effectivePending) return;
    editingLinkId = link.id;
    linkTitle = link.title;
    linkUrl = link.url;
    linkNote = link.note;
    localError = "";
    editorOpen = true;
  }

  async function restoreToggleFocus() {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    document
      .querySelector<HTMLElement>(
        `[data-book-companion-link-toggle="${scope}-${itemId}"]`,
      )
      ?.focus();
  }

  async function closeEditor() {
    if (effectivePending) return;
    resetDraft();
    editorOpen = false;
    await restoreToggleFocus();
  }

  function handleFormKeydown(event: KeyboardEvent) {
    if (
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented ||
      effectivePending
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    void closeEditor();
  }

  async function defaultCreate(input: BookCompanionLinkInput): Promise<boolean> {
    internalPending = true;
    internalError = "";
    try {
      const response = await fetch(endpointBase, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(input),
      });
      const payload = (await response.json().catch(() => null)) as {
        companion_links?: unknown;
        message?: unknown;
        detail?: unknown;
      } | null;
      if (!response.ok) {
        internalError = payloadErrorMessage(
          payload,
          "Companion link could not be saved.",
        );
        return false;
      }
      const nextLinks = normalizeBookCompanionLinks(payload?.companion_links);
      loadedLinks = nextLinks;
      onLinksChange?.(nextLinks);
      return true;
    } catch (err) {
      internalError = clientFetchErrorMessage(
        err,
        "Companion link could not be saved.",
      );
      return false;
    } finally {
      internalPending = false;
    }
  }

  async function defaultUpdate(
    linkId: number,
    input: BookCompanionLinkInput,
  ): Promise<boolean> {
    internalPending = true;
    internalError = "";
    try {
      const response = await fetch(`${endpointBase}/${linkId}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(input),
      });
      const payload = (await response.json().catch(() => null)) as {
        companion_links?: unknown;
        message?: unknown;
        detail?: unknown;
      } | null;
      if (!response.ok) {
        internalError = payloadErrorMessage(
          payload,
          "Companion link could not be updated.",
        );
        return false;
      }
      const nextLinks = normalizeBookCompanionLinks(payload?.companion_links);
      loadedLinks = nextLinks;
      onLinksChange?.(nextLinks);
      return true;
    } catch (err) {
      internalError = clientFetchErrorMessage(
        err,
        "Companion link could not be updated.",
      );
      return false;
    } finally {
      internalPending = false;
    }
  }

  async function defaultDelete(linkId: number): Promise<boolean> {
    internalPending = true;
    internalError = "";
    try {
      const response = await fetch(`${endpointBase}/${linkId}`, {
        method: "DELETE",
        headers: {
          ...profileHeaders,
        },
      });
      const payload = (await response.json().catch(() => null)) as {
        companion_links?: unknown;
        message?: unknown;
        detail?: unknown;
      } | null;
      if (!response.ok) {
        internalError = payloadErrorMessage(
          payload,
          "Companion link could not be deleted.",
        );
        return false;
      }
      const nextLinks = normalizeBookCompanionLinks(payload?.companion_links);
      loadedLinks = nextLinks;
      onLinksChange?.(nextLinks);
      return true;
    } catch (err) {
      internalError = clientFetchErrorMessage(
        err,
        "Companion link could not be deleted.",
      );
      return false;
    } finally {
      internalPending = false;
    }
  }

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (effectivePending) return;
    localError = "";
    internalError = "";
    const parsed = parseBookCompanionLinkPayload({
      title: linkTitle,
      url: linkUrl,
      note: linkNote,
    });
    if (!parsed.ok) {
      localError = parsed.message;
      return;
    }
    const saved =
      editingLinkId !== null
        ? await (onUpdate
            ? onUpdate(editingLinkId, parsed.value)
            : defaultUpdate(editingLinkId, parsed.value))
        : await (onCreate
            ? onCreate(parsed.value)
            : defaultCreate(parsed.value));
    if (saved) {
      resetDraft();
      editorOpen = false;
      await restoreToggleFocus();
    }
  }

  async function handleDelete(linkId: number) {
    if (effectivePending) return;
    localError = "";
    internalError = "";
    const key = `${scope}-${itemId}`;
    const getDeleteButtons = () => [
      ...document.querySelectorAll<HTMLElement>(
        `[data-book-companion-link-list="${key}"] [data-book-companion-link-delete]`,
      ),
    ];
    const index = getDeleteButtons().findIndex(
      (el) => el.dataset.bookCompanionLinkDelete === `${key}-${linkId}`,
    );
    const ok = await (onDelete ? onDelete(linkId) : defaultDelete(linkId));
    if (ok) {
      if (editingLinkId === linkId) {
        resetDraft();
      }
      await tick();
      if (!document.activeElement || document.activeElement === document.body) {
        const remaining = getDeleteButtons();
        const nextTarget =
          (index >= 0
            ? remaining[Math.min(index, remaining.length - 1)]
            : remaining[0]) ??
          document.querySelector<HTMLElement>(
            `[data-book-companion-link-title="${key}"]`,
          ) ??
          document.querySelector<HTMLElement>(
            `[data-book-companion-link-toggle="${key}"]`,
          );
        nextTarget?.focus();
      }
    }
  }
</script>

<div class="grid gap-1.5" data-book-companion-links-controls={`${scope}-${itemId}`}>
  <div class="flex flex-wrap items-center gap-1.5">
    {#each normalizedLinks as link (link.id)}
      <a
        href={link.url}
        target="_blank"
        rel="noopener noreferrer"
        title={link.note ? `${link.title} — ${link.note}` : link.url}
        data-book-companion-link={`${scope}-${itemId}-${link.id}`}
        class="focus-ring inline-flex min-h-9 max-w-full items-center gap-1.5 rounded-container px-2.5 py-1 text-xs font-medium preset-tonal-secondary text-secondary-950-50 hover:underline"
      >
        <Link2 size={12} class="shrink-0" aria-hidden="true" />
        <span class="truncate max-w-56">{link.title}</span>
        <ExternalLink size={12} class="shrink-0 opacity-75" aria-hidden="true" />
      </a>
    {/each}

    <button
      type="button"
      data-book-companion-link-toggle={`${scope}-${itemId}`}
      aria-disabled={effectivePending}
      aria-busy={effectivePending}
      aria-expanded={editorOpen}
      aria-label={editorOpen
        ? `Close companion links for ${bookTitle}`
        : hasLinks
          ? `Edit companion links for ${bookTitle}`
          : `Companion links for ${bookTitle}`}
      class={`btn btn-xs btn-reflow min-h-9 ${
        editorOpen ? "preset-tonal-primary" : "preset-tonal-surface"
      }`}
      onclick={() => (editorOpen ? void closeEditor() : openEditorForNew())}
    >
      {editorOpen
        ? "Close"
        : hasLinks
          ? "Edit companion links"
          : "Companion links"}
    </button>
  </div>

  {#if editorOpen}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <form
      novalidate
      aria-label={`Companion links for ${bookTitle}`}
      data-book-companion-link-form={`${scope}-${itemId}`}
      class="mt-1 grid w-full gap-2.5 rounded-container bg-surface-500/10 p-3 text-xs"
      onkeydown={handleFormKeydown}
      onsubmit={(event) => void handleSubmit(event)}
    >
      {#if hasLinks}
        <div class="grid gap-1.5">
          <span class="text-xs font-semibold text-surface-700-300">
            Saved companion links
          </span>
          <ul
            class="grid gap-1.5"
            data-book-companion-link-list={`${scope}-${itemId}`}
          >
            {#each normalizedLinks as link (link.id)}
              <li
                class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 px-2.5 py-1.5"
              >
                <div class="min-w-0 flex-1 grid gap-0.5">
                  <a
                    href={link.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    data-book-companion-link-item-anchor={`${scope}-${itemId}-${link.id}`}
                    class="focus-ring inline-flex max-w-full items-center gap-1 font-medium text-primary-700-300 hover:underline"
                  >
                    <span class="truncate">{link.title}</span>
                    <ExternalLink size={12} class="shrink-0" aria-hidden="true" />
                  </a>
                  {#if link.note}
                    <span class="text-xs text-surface-700-300 break-words">
                      {link.note}
                    </span>
                  {/if}
                </div>
                <div class="flex items-center gap-1.5">
                  <button
                    type="button"
                    data-book-companion-link-edit={`${scope}-${itemId}-${link.id}`}
                    aria-disabled={effectivePending}
                    aria-label={`Edit ${link.title} companion link for ${bookTitle}`}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                    onclick={() => openEditorForLink(link)}
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    data-book-companion-link-delete={`${scope}-${itemId}-${link.id}`}
                    aria-disabled={effectivePending}
                    aria-label={`Remove ${link.title} companion link for ${bookTitle}`}
                    class="btn btn-xs btn-reflow min-h-8 border-error-500/50 preset-tonal-error"
                    onclick={() => void handleDelete(link.id)}
                  >
                    Remove
                  </button>
                </div>
              </li>
            {/each}
          </ul>
        </div>
      {/if}

      <div class="grid gap-2 sm:grid-cols-2">
        <div>
          <label
            for={`companion-link-title-${scope}-${itemId}`}
            class="mb-1 block text-xs font-semibold text-surface-700-300"
          >
            Link title
          </label>
          <input
            id={`companion-link-title-${scope}-${itemId}`}
            data-book-companion-link-title={`${scope}-${itemId}`}
            type="text"
            required
            maxlength={MAX_COMPANION_LINK_TITLE_LENGTH}
            placeholder="Author interview, reading guide, glossary..."
            bind:value={linkTitle}
            aria-disabled={effectivePending}
            class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
          />
        </div>
        <div>
          <label
            for={`companion-link-url-${scope}-${itemId}`}
            class="mb-1 block text-xs font-semibold text-surface-700-300"
          >
            URL
          </label>
          <input
            id={`companion-link-url-${scope}-${itemId}`}
            data-book-companion-link-url={`${scope}-${itemId}`}
            type="url"
            required
            maxlength={MAX_COMPANION_LINK_URL_LENGTH}
            placeholder="https://example.com/guide"
            bind:value={linkUrl}
            aria-disabled={effectivePending}
            class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
          />
        </div>
      </div>

      <div>
        <label
          for={`companion-link-note-${scope}-${itemId}`}
          class="mb-1 block text-xs font-semibold text-surface-700-300"
        >
          Note (optional)
        </label>
        <input
          id={`companion-link-note-${scope}-${itemId}`}
          data-book-companion-link-note={`${scope}-${itemId}`}
          type="text"
          maxlength={MAX_COMPANION_LINK_NOTE_LENGTH}
          placeholder="Why this link is helpful..."
          bind:value={linkNote}
          aria-disabled={effectivePending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>

      {#if effectiveError}
        <p
          role="alert"
          data-book-companion-link-error={`${scope}-${itemId}`}
          class="text-xs font-medium leading-4 text-error-700-300"
        >
          {effectiveError}
        </p>
      {/if}

      <div class="flex flex-wrap items-center justify-end gap-2">
        {#if editingLinkId !== null}
          <button
            type="button"
            data-book-companion-link-new={`${scope}-${itemId}`}
            aria-disabled={effectivePending}
            class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
            onclick={() => {
              if (!effectivePending) resetDraft();
            }}
          >
            New link
          </button>
        {/if}
        <button
          type="button"
          data-book-companion-link-cancel={`${scope}-${itemId}`}
          aria-disabled={effectivePending}
          class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
          onclick={() => void closeEditor()}
        >
          Cancel
        </button>
        <button
          type="submit"
          data-book-companion-link-save={`${scope}-${itemId}`}
          aria-disabled={effectivePending}
          aria-busy={effectivePending}
          class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
        >
          {effectivePending
            ? "Saving..."
            : editingLinkId !== null
              ? "Update link"
              : "Add link"}
        </button>
      </div>
    </form>
  {/if}
</div>
