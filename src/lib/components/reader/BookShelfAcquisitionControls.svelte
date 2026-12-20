<script lang="ts">
  import {
    MAX_ACQUISITION_SOURCE_LENGTH,
    MAX_PURCHASE_PRICE_LENGTH,
    MAX_SHELF_LOCATION_LENGTH,
    parseAcquiredAtPayload,
    parseAcquisitionSourcePayload,
    parsePurchasePricePayload,
    parseShelfLocationPayload,
    type ShelfAcquisitionMetadata,
  } from "#lib/shelf-acquisition.js";

  type Props = {
    itemId: number;
    scope: "shortlist" | "history";
    bookTitle: string;
    shelfLocation?: string | null;
    acquisitionSource?: string | null;
    acquiredAt?: string | null;
    purchasePrice?: string | null;
    shelfDatalistId?: string;
    sourceDatalistId?: string;
    pending?: boolean;
    error?: string;
    onSave: (input: ShelfAcquisitionMetadata) => Promise<boolean>;
  };

  let {
    itemId,
    scope,
    bookTitle,
    shelfLocation = null,
    acquisitionSource = null,
    acquiredAt = null,
    purchasePrice = null,
    shelfDatalistId = undefined,
    sourceDatalistId = undefined,
    pending = false,
    error = "",
    onSave,
  }: Props = $props();

  let editorOpen = $state(false);
  let draftShelfLocation = $state("");
  let draftAcquisitionSource = $state("");
  let draftAcquiredAt = $state("");
  let draftPurchasePrice = $state("");
  let localError = $state("");

  const hasMetadata = $derived(
    Boolean(
      shelfLocation || acquisitionSource || acquiredAt || purchasePrice,
    ),
  );
  const effectiveError = $derived(localError || error);

  function openEditor() {
    if (pending) return;
    localError = "";
    draftShelfLocation = shelfLocation ?? "";
    draftAcquisitionSource = acquisitionSource ?? "";
    draftAcquiredAt = acquiredAt ?? "";
    draftPurchasePrice = purchasePrice ?? "";
    editorOpen = true;
  }

  function closeEditor() {
    if (pending) return;
    localError = "";
    editorOpen = false;
  }

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    localError = "";

    const parsedShelf = parseShelfLocationPayload(draftShelfLocation);
    if (!parsedShelf.ok) {
      localError = parsedShelf.message;
      return;
    }
    const parsedSource = parseAcquisitionSourcePayload(draftAcquisitionSource);
    if (!parsedSource.ok) {
      localError = parsedSource.message;
      return;
    }
    const parsedAcquiredAt = parseAcquiredAtPayload(draftAcquiredAt);
    if (!parsedAcquiredAt.ok) {
      localError = parsedAcquiredAt.message;
      return;
    }
    const parsedPrice = parsePurchasePricePayload(draftPurchasePrice);
    if (!parsedPrice.ok) {
      localError = parsedPrice.message;
      return;
    }

    const saved = await onSave({
      shelf_location: parsedShelf.value,
      acquisition_source: parsedSource.value,
      acquired_at: parsedAcquiredAt.value,
      purchase_price: parsedPrice.value,
    });
    if (saved) {
      editorOpen = false;
      localError = "";
    }
  }

  async function handleClear() {
    if (pending) return;
    localError = "";
    const saved = await onSave({
      shelf_location: null,
      acquisition_source: null,
      acquired_at: null,
      purchase_price: null,
    });
    if (saved) {
      draftShelfLocation = "";
      draftAcquisitionSource = "";
      draftAcquiredAt = "";
      draftPurchasePrice = "";
      editorOpen = false;
    }
  }
</script>

<div class="contents" data-shelf-acquisition-controls={`${scope}-${itemId}`}>
  {#if shelfLocation}
    <span
      data-shelf-location-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-surface-400-600/40 px-2.5 py-1 text-xs font-medium preset-tonal-surface"
    >
      <span class="opacity-75">Shelf:</span>
      <span class="max-w-36 truncate">{shelfLocation}</span>
    </span>
  {/if}
  {#if acquisitionSource}
    <span
      data-acquisition-source-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-surface-400-600/40 px-2.5 py-1 text-xs font-medium preset-tonal-surface"
    >
      <span class="opacity-75">From:</span>
      <span class="max-w-36 truncate">{acquisitionSource}</span>
    </span>
  {/if}
  {#if acquiredAt}
    <span
      data-acquired-at-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-surface-400-600/40 px-2.5 py-1 text-xs font-medium preset-tonal-surface"
    >
      <span class="opacity-75">Acquired:</span>
      <span>{acquiredAt}</span>
    </span>
  {/if}
  {#if purchasePrice}
    <span
      data-purchase-price-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-surface-400-600/40 px-2.5 py-1 text-xs font-medium preset-tonal-surface"
    >
      <span class="opacity-75">Price:</span>
      <span class="max-w-24 truncate">{purchasePrice}</span>
    </span>
  {/if}

  <button
    type="button"
    data-shelf-acquisition-toggle={`${scope}-${itemId}`}
    aria-disabled={pending}
    aria-busy={pending}
    aria-expanded={editorOpen}
    aria-label={hasMetadata
      ? `Edit shelf and acquisition details for ${bookTitle}`
      : `Add shelf and acquisition details for ${bookTitle}`}
    class={`btn btn-xs btn-reflow min-h-9 border ${
      editorOpen
        ? "border-primary-500/60 preset-tonal-primary"
        : "border-surface-400-600/40 preset-tonal-surface"
    }`}
    onclick={() => (editorOpen ? closeEditor() : openEditor())}
  >
    {editorOpen
      ? "Close"
      : hasMetadata
        ? "Edit shelf"
        : "Shelf & purchase"}
  </button>
</div>

{#if editorOpen}
  <form
    novalidate
    data-shelf-acquisition-form={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
    onsubmit={(event) => void handleSubmit(event)}
  >
    <div class="grid gap-2 sm:grid-cols-2">
      <div>
        <label
          for={`shelf-location-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Shelf location
        </label>
        <input
          id={`shelf-location-${scope}-${itemId}`}
          data-shelf-location-input={`${scope}-${itemId}`}
          type="text"
          list={shelfDatalistId}
          maxlength={MAX_SHELF_LOCATION_LENGTH}
          placeholder="Living Room – Shelf B, Kindle, Storage"
          bind:value={draftShelfLocation}
          readonly={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>
      <div>
        <label
          for={`acquisition-source-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Acquisition source
        </label>
        <input
          id={`acquisition-source-${scope}-${itemId}`}
          data-acquisition-source-input={`${scope}-${itemId}`}
          type="text"
          list={sourceDatalistId}
          maxlength={MAX_ACQUISITION_SOURCE_LENGTH}
          placeholder="Powell's, Library, Gift, Kindle Store"
          bind:value={draftAcquisitionSource}
          readonly={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>
    </div>
    <div class="grid gap-2 sm:grid-cols-2">
      <div>
        <label
          for={`acquired-at-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Date acquired
        </label>
        <input
          id={`acquired-at-${scope}-${itemId}`}
          data-acquired-at-input={`${scope}-${itemId}`}
          type="text"
          inputmode="numeric"
          maxlength={10}
          placeholder="YYYY, YYYY-MM, or YYYY-MM-DD"
          bind:value={draftAcquiredAt}
          readonly={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>
      <div>
        <label
          for={`purchase-price-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Purchase price
        </label>
        <input
          id={`purchase-price-${scope}-${itemId}`}
          data-purchase-price-input={`${scope}-${itemId}`}
          type="text"
          maxlength={MAX_PURCHASE_PRICE_LENGTH}
          placeholder="$18.50, 12 EUR, Free"
          bind:value={draftPurchasePrice}
          readonly={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>
    </div>
    {#if effectiveError}
      <p
        role="alert"
        class="text-[11px] font-medium leading-4 text-error-600-400"
      >
        {effectiveError}
      </p>
    {/if}
    <div class="flex flex-wrap items-center justify-end gap-2">
      {#if hasMetadata}
        <button
          type="button"
          data-shelf-acquisition-clear={`${scope}-${itemId}`}
          aria-disabled={pending}
          class="btn btn-xs btn-reflow mr-auto min-h-9 border border-error-500/40 preset-tonal-error"
          onclick={() => void handleClear()}
        >
          Clear details
        </button>
      {/if}
      <button
        type="button"
        aria-disabled={pending}
        class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
        onclick={closeEditor}
      >
        Cancel
      </button>
      <button
        type="submit"
        data-shelf-acquisition-save={`${scope}-${itemId}`}
        aria-disabled={pending}
        aria-busy={pending}
        class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
      >
        {pending ? "Saving…" : "Save details"}
      </button>
    </div>
  </form>
{:else if error}
  <p
    role="alert"
    class="mt-1 w-full text-[11px] font-medium leading-4 text-error-600-400"
  >
    {error}
  </p>
{/if}
