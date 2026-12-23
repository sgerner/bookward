<script lang="ts">
  import { tick } from "svelte";
  import { formatLocalIsoDate } from "#lib/reading-history-dates.js";
  import { isBorrowedOrLentLoan, type BookLoan } from "#lib/book-loans.js";
  import {
    COPY_CONDITION_LABELS,
    COPY_CONDITION_VALUES,
    INVENTORY_STATUS_LABELS,
    MAX_ACQUISITION_SOURCE_LENGTH,
    MAX_PURCHASE_PRICE_LENGTH,
    MAX_SHELF_LOCATION_LENGTH,
    parseAcquiredAtPayload,
    parseAcquisitionSourcePayload,
    parseCopyConditionPayload,
    parsePurchasePricePayload,
    parseShelfLocationPayload,
    type CopyCondition,
    type InventoryStatus,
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
    copyCondition?: CopyCondition | null;
    inventoryStatus?: InventoryStatus | null;
    lastVerifiedAt?: string | null;
    activeLoan?: BookLoan | null;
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
    copyCondition = null,
    inventoryStatus = null,
    lastVerifiedAt = null,
    activeLoan = null,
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
  let draftCopyCondition = $state("");
  let localError = $state("");

  const hasMetadata = $derived(
    Boolean(
      shelfLocation ||
        acquisitionSource ||
        acquiredAt ||
        purchasePrice ||
        copyCondition,
    ),
  );
  const hasVerification = $derived(Boolean(inventoryStatus || lastVerifiedAt));
  const effectiveError = $derived(localError || error);

  function openEditor() {
    if (pending) return;
    localError = "";
    draftShelfLocation = shelfLocation ?? "";
    draftAcquisitionSource = acquisitionSource ?? "";
    draftAcquiredAt = acquiredAt ?? "";
    draftPurchasePrice = purchasePrice ?? "";
    draftCopyCondition = copyCondition ?? "";
    editorOpen = true;
  }

  function captureToggleIndex() {
    const key = `${scope}-${itemId}`;
    const toggles = [
      ...document.querySelectorAll<HTMLElement>(
        `[data-shelf-acquisition-toggle^="${scope}-"]`,
      ),
    ];
    return toggles.findIndex((el) => el.dataset.shelfAcquisitionToggle === key);
  }

  async function restoreToggleFocus(previousIndex?: number) {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    const key = `${scope}-${itemId}`;
    const filter =
      scope === "shortlist"
        ? "[data-shortlist-inventory-filter]"
        : "[data-reading-history-inventory-filter]";
    const remaining = [
      ...document.querySelectorAll<HTMLElement>(
        `[data-shelf-acquisition-toggle^="${scope}-"]`,
      ),
    ];
    const fallbackIndex =
      previousIndex !== undefined && previousIndex >= 0
        ? Math.min(previousIndex, remaining.length - 1)
        : 0;
    const target =
      remaining.find((el) => el.dataset.shelfAcquisitionToggle === key) ??
      remaining[fallbackIndex] ??
      document.querySelector<HTMLElement>(filter);
    target?.focus();
  }

  async function closeEditor() {
    if (pending) return;
    localError = "";
    editorOpen = false;
    await restoreToggleFocus();
  }

  function handleFormKeydown(event: KeyboardEvent) {
    if (
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented ||
      pending
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    void closeEditor();
  }

  // A filtered list can drop this card (or this button) once it is saved. If
  // that loses focus, move it to this card, its neighbour, or the filter.
  async function saveKeepingFocus(input: ShelfAcquisitionMetadata) {
    const buttons = () => [
      ...document.querySelectorAll<HTMLElement>(
        `[data-verify-present^="${scope}-"]`,
      ),
    ];
    const key = `${scope}-${itemId}`;
    const filter =
      scope === "shortlist"
        ? "[data-shortlist-inventory-filter]"
        : "[data-reading-history-inventory-filter]";
    const index = buttons().findIndex((el) => el.dataset.verifyPresent === key);
    await onSave(input);
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    const remaining = buttons();
    const target =
      remaining.find((el) => el.dataset.verifyPresent === key) ??
      remaining[Math.min(index, remaining.length - 1)] ??
      document.querySelector<HTMLElement>(filter);
    target?.focus();
  }

  async function handleQuickVerify(nextStatus: InventoryStatus) {
    if (pending) return;
    localError = "";
    await saveKeepingFocus({
      inventory_status: nextStatus,
      last_verified_at: formatLocalIsoDate(),
    });
  }

  async function handleClearVerification() {
    if (pending) return;
    localError = "";
    await saveKeepingFocus({
      inventory_status: null,
      last_verified_at: null,
    });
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
    const parsedCondition = parseCopyConditionPayload(draftCopyCondition);
    if (!parsedCondition.ok) {
      localError = parsedCondition.message;
      return;
    }

    const previousIndex = captureToggleIndex();
    const saved = await onSave({
      shelf_location: parsedShelf.value,
      acquisition_source: parsedSource.value,
      acquired_at: parsedAcquiredAt.value,
      purchase_price: parsedPrice.value,
      copy_condition: parsedCondition.value,
    });
    if (saved) {
      editorOpen = false;
      localError = "";
      await restoreToggleFocus(previousIndex);
    }
  }

  async function handleClear() {
    if (pending) return;
    localError = "";
    const previousIndex = captureToggleIndex();
    const saved = await onSave({
      shelf_location: null,
      acquisition_source: null,
      acquired_at: null,
      purchase_price: null,
      copy_condition: null,
    });
    if (saved) {
      draftShelfLocation = "";
      draftAcquisitionSource = "";
      draftAcquiredAt = "";
      draftPurchasePrice = "";
      draftCopyCondition = "";
      editorOpen = false;
      await restoreToggleFocus(previousIndex);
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
  {#if copyCondition}
    <span
      data-copy-condition-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-surface-400-600/40 px-2.5 py-1 text-xs font-medium preset-tonal-surface"
    >
      <span class="opacity-75">Condition:</span>
      <span>{COPY_CONDITION_LABELS[copyCondition]}</span>
    </span>
  {/if}
  {#if inventoryStatus}
    <span
      data-inventory-status-badge={`${scope}-${itemId}`}
      class={`inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium ${
        inventoryStatus === "present"
          ? "border-success-500/40 preset-tonal-success"
          : "border-warning-500/50 preset-tonal-warning"
      }`}
    >
      <span>{INVENTORY_STATUS_LABELS[inventoryStatus]}</span>
      {#if lastVerifiedAt}
        <span class="opacity-80">· {lastVerifiedAt}</span>
      {/if}
    </span>
  {/if}
  {#if activeLoan && isBorrowedOrLentLoan(activeLoan)}
    <span
      data-shelf-on-loan-indicator={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-warning-500/40 px-2.5 py-1 text-xs font-medium preset-tonal-warning"
    >
      <span class="max-w-44 truncate">
        {activeLoan.direction === "lent"
          ? `On loan to ${activeLoan.counterparty}`
          : `Borrowed from ${activeLoan.counterparty}`}
      </span>
    </span>
  {/if}

  <button
    type="button"
    data-verify-present={`${scope}-${itemId}`}
    aria-disabled={pending}
    aria-busy={pending}
    aria-pressed={inventoryStatus === "present"}
    aria-label={`Verify present: ${bookTitle}`}
    class={`btn btn-xs btn-reflow min-h-9 border ${
      inventoryStatus === "present"
        ? "border-success-500/60 preset-tonal-success"
        : "border-surface-400-600/40 preset-tonal-surface"
    }`}
    onclick={() => void handleQuickVerify("present")}
  >
    Verify present
  </button>
  <button
    type="button"
    data-mark-missing={`${scope}-${itemId}`}
    aria-disabled={pending}
    aria-busy={pending}
    aria-pressed={inventoryStatus === "missing"}
    aria-label={`Mark missing: ${bookTitle}`}
    class={`btn btn-xs btn-reflow min-h-9 border ${
      inventoryStatus === "missing"
        ? "border-warning-500/60 preset-tonal-warning"
        : "border-surface-400-600/40 preset-tonal-surface"
    }`}
    onclick={() => void handleQuickVerify("missing")}
  >
    Mark missing
  </button>
  {#if hasVerification}
    <button
      type="button"
      data-clear-verification={`${scope}-${itemId}`}
      aria-disabled={pending}
      aria-busy={pending}
      aria-label={`Clear verification: ${bookTitle}`}
      class="btn btn-xs btn-reflow min-h-9 border border-surface-400-600/40 preset-tonal-surface"
      onclick={() => void handleClearVerification()}
    >
      Clear verification
    </button>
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
    onclick={() => (editorOpen ? void closeEditor() : openEditor())}
  >
    {editorOpen
      ? "Close"
      : hasMetadata
        ? "Edit shelf"
        : "Shelf & purchase"}
  </button>
</div>

{#if editorOpen}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <form
    novalidate
    data-shelf-acquisition-form={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
    onkeydown={handleFormKeydown}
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
    <div class="grid gap-2 sm:grid-cols-3">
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
      <div>
        <label
          for={`copy-condition-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Copy condition
        </label>
        <select
          id={`copy-condition-${scope}-${itemId}`}
          data-copy-condition-select={`${scope}-${itemId}`}
          value={draftCopyCondition}
          aria-disabled={pending}
          onchange={(event) => {
            if (pending) {
              event.currentTarget.value = draftCopyCondition;
              return;
            }
            draftCopyCondition = event.currentTarget.value;
          }}
          class="select min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        >
          <option value="">Not set</option>
          {#each COPY_CONDITION_VALUES as condition (condition)}
            <option value={condition}>{COPY_CONDITION_LABELS[condition]}</option>
          {/each}
        </select>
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
        onclick={() => void closeEditor()}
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
