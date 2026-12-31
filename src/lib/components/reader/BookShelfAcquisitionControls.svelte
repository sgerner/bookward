<script lang="ts">
  import { tick } from "svelte";
  import { formatLocalIsoDate } from "#lib/reading-history-dates.js";
  import { isBorrowedOrLentLoan, type BookLoan } from "#lib/book-loans.js";
  import {
    BOOK_FORMAT_OPTIONS,
    formatBookFormatLabel,
    parseBookFormatPayload,
    type BookFormat,
  } from "#lib/book-format.js";
  import {
    isCopyDeaccessioned,
    MAX_COPY_ISBN_LENGTH,
    MAX_COPY_NOTE_LENGTH,
    parseCopyIsbnPayload,
    parseCopyNotePayload,
    type BookCopy,
    type BookCopyInput,
  } from "#lib/book-copies.js";
  import {
    MAX_CALL_NUMBER_LENGTH,
    MAX_DDC_LENGTH,
    MAX_LCC_LENGTH,
    parseCallNumberPayload,
    parseDdcPayload,
    parseLccPayload,
  } from "#lib/call-numbers.js";
  import {
    COPY_CONDITION_LABELS,
    COPY_CONDITION_VALUES,
    DISPOSITION_STATUS_LABELS,
    DISPOSITION_STATUS_VALUES,
    INVENTORY_STATUS_LABELS,
    MAX_ACQUISITION_SOURCE_LENGTH,
    MAX_DISPOSAL_PROCEEDS_LENGTH,
    MAX_PURCHASE_PRICE_LENGTH,
    MAX_REPLACEMENT_VALUE_LENGTH,
    MAX_SHELF_LOCATION_LENGTH,
    formatShelfLocationPath,
    parseAcquiredAtPayload,
    parseAcquisitionSourcePayload,
    parseCopyConditionPayload,
    parseDeaccessionedAtPayload,
    parseDisposalProceedsPayload,
    parseDispositionStatusPayload,
    parsePurchasePricePayload,
    parseReplacementValuePayload,
    parseShelfLocationParts,
    parseShelfLocationPayload,
    type CopyCondition,
    type DispositionStatus,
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
    replacementValue?: string | null;
    copyCondition?: CopyCondition | null;
    inventoryStatus?: InventoryStatus | null;
    lastVerifiedAt?: string | null;
    dispositionStatus?: DispositionStatus | null;
    deaccessionedAt?: string | null;
    disposalProceeds?: string | null;
    activeLoan?: BookLoan | null;
    shelfDatalistId?: string;
    sourceDatalistId?: string;
    pending?: boolean;
    error?: string;
    onSave: (input: ShelfAcquisitionMetadata) => Promise<boolean>;
    copies?: BookCopy[];
    copyCount?: number;
    bookFormat?: BookFormat | null;
    isbn?: string | null;
    workDdc?: string | null;
    workLcc?: string | null;
    effectiveDdc?: string | null;
    effectiveLcc?: string | null;
    effectiveCallNumber?: string | null;
    copiesPending?: boolean;
    copiesError?: string;
    onCreateCopy?: (input: BookCopyInput) => Promise<boolean>;
    onUpdateCopy?: (copyId: number, input: BookCopyInput) => Promise<boolean>;
    onPromoteCopy?: (copyId: number) => Promise<boolean>;
    onDeleteCopy?: (copyId: number) => Promise<boolean>;
  };

  let {
    itemId,
    scope,
    bookTitle,
    shelfLocation = null,
    acquisitionSource = null,
    acquiredAt = null,
    purchasePrice = null,
    replacementValue = null,
    copyCondition = null,
    inventoryStatus = null,
    lastVerifiedAt = null,
    dispositionStatus = null,
    deaccessionedAt = null,
    disposalProceeds = null,
    activeLoan = null,
    shelfDatalistId = undefined,
    sourceDatalistId = undefined,
    pending = false,
    error = "",
    onSave,
    copies = [],
    copyCount = 0,
    bookFormat = null,
    isbn = null,
    workDdc = null,
    workLcc = null,
    effectiveDdc = null,
    effectiveLcc = null,
    effectiveCallNumber = null,
    copiesPending = false,
    copiesError = "",
    onCreateCopy = undefined,
    onUpdateCopy = undefined,
    onPromoteCopy = undefined,
    onDeleteCopy = undefined,
  }: Props = $props();

  let editorOpen = $state(false);
  let draftShelfLocation = $state("");
  let draftShelfRoom = $state("");
  let draftShelfBookcase = $state("");
  let draftShelfSlot = $state("");
  let draftAcquisitionSource = $state("");
  let draftAcquiredAt = $state("");
  let draftPurchasePrice = $state("");
  let draftCopyCondition = $state("");
  let localError = $state("");

  type EditableCopyFields = {
    book_format: BookFormat | null;
    isbn: string | null;
    shelf_location: string | null;
    ddc: string | null;
    lcc: string | null;
    call_number: string | null;
    acquisition_source: string | null;
    acquired_at: string | null;
    purchase_price: string | null;
    replacement_value: string | null;
    copy_condition: CopyCondition | null;
    note: string;
  };

  let copiesPanelOpen = $state(false);
  let copyFormOpen = $state(false);
  let editingCopyId = $state<number | null>(null);
  let editingCopyBaseline = $state<EditableCopyFields | null>(null);
  let draftCopyFormat = $state("");
  let draftCopyIsbn = $state("");
  let draftCopyShelf = $state("");
  let draftCopyShelfRoom = $state("");
  let draftCopyShelfBookcase = $state("");
  let draftCopyShelfSlot = $state("");
  let draftCopyDdc = $state("");
  let draftCopyLcc = $state("");
  let draftCopyCallNumber = $state("");
  let draftCopySource = $state("");
  let draftCopyAcquiredAt = $state("");
  let draftCopyPrice = $state("");
  let draftCopyReplacementValue = $state("");
  let draftCopyConditionVal = $state("");
  let draftCopyNote = $state("");
  let draftCopyMakePrimary = $state(false);
  let unhaulTargetCopyId = $state<number | "default" | null>(null);
  let draftUnhaulStatus = $state<DispositionStatus>("sold");
  let draftUnhaulDate = $state("");
  let draftUnhaulProceeds = $state("");
  let draftUnhaulNote = $state("");
  let localCopyError = $state("");

  const hasCopiesFeature = $derived(Boolean(onCreateCopy));
  const resolvedCopyCount = $derived(Math.max(copyCount, copies.length));
  const effectiveCopiesError = $derived(localCopyError || copiesError);

  function syncBookShelfPartsFromPath(path: string) {
    const parts = parseShelfLocationParts(path);
    draftShelfRoom = parts.room;
    draftShelfBookcase = parts.bookcase;
    draftShelfSlot = parts.shelf;
  }

  function syncBookShelfPathFromParts() {
    draftShelfLocation =
      formatShelfLocationPath({
        room: draftShelfRoom,
        bookcase: draftShelfBookcase,
        shelf: draftShelfSlot,
      }) ?? "";
  }

  function syncCopyShelfPartsFromPath(path: string) {
    const parts = parseShelfLocationParts(path);
    draftCopyShelfRoom = parts.room;
    draftCopyShelfBookcase = parts.bookcase;
    draftCopyShelfSlot = parts.shelf;
  }

  function syncCopyShelfPathFromParts() {
    draftCopyShelf =
      formatShelfLocationPath({
        room: draftCopyShelfRoom,
        bookcase: draftCopyShelfBookcase,
        shelf: draftCopyShelfSlot,
      }) ?? "";
  }

  function openAddCopyForm() {
    if (copiesPending) return;
    localCopyError = "";
    unhaulTargetCopyId = null;
    editingCopyId = null;
    editingCopyBaseline = null;
    draftCopyFormat = "";
    draftCopyIsbn = "";
    draftCopyShelf = "";
    syncCopyShelfPartsFromPath("");
    draftCopyDdc = "";
    draftCopyLcc = "";
    draftCopyCallNumber = "";
    draftCopySource = "";
    draftCopyAcquiredAt = "";
    draftCopyPrice = "";
    draftCopyReplacementValue = "";
    draftCopyConditionVal = "";
    draftCopyNote = "";
    draftCopyMakePrimary = false;
    copyFormOpen = true;
  }

  function openEditCopyForm(copy: BookCopy) {
    if (copiesPending) return;
    localCopyError = "";
    unhaulTargetCopyId = null;
    editingCopyId = copy.id;
    editingCopyBaseline = {
      book_format: copy.book_format ?? null,
      isbn: copy.isbn ?? null,
      shelf_location: copy.shelf_location ?? null,
      ddc: copy.ddc ?? null,
      lcc: copy.lcc ?? null,
      call_number: copy.call_number ?? null,
      acquisition_source: copy.acquisition_source ?? null,
      acquired_at: copy.acquired_at ?? null,
      purchase_price: copy.purchase_price ?? null,
      replacement_value: copy.replacement_value ?? null,
      copy_condition: copy.copy_condition ?? null,
      note: copy.note ?? "",
    };
    draftCopyFormat = copy.book_format ?? "";
    draftCopyIsbn = copy.isbn ?? "";
    draftCopyShelf = copy.shelf_location ?? "";
    syncCopyShelfPartsFromPath(draftCopyShelf);
    draftCopyDdc = copy.ddc ?? "";
    draftCopyLcc = copy.lcc ?? "";
    draftCopyCallNumber = copy.call_number ?? "";
    draftCopySource = copy.acquisition_source ?? "";
    draftCopyAcquiredAt = copy.acquired_at ?? "";
    draftCopyPrice = copy.purchase_price ?? "";
    draftCopyReplacementValue = copy.replacement_value ?? "";
    draftCopyConditionVal = copy.copy_condition ?? "";
    draftCopyNote = copy.note ?? "";
    draftCopyMakePrimary = copy.is_primary;
    copyFormOpen = true;
  }

  function openUnhaulForm(copy: BookCopy | null) {
    if (copiesPending) return;
    localCopyError = "";
    copyFormOpen = false;
    editingCopyId = null;
    editingCopyBaseline = null;
    unhaulTargetCopyId = copy ? copy.id : "default";
    draftUnhaulStatus = "sold";
    draftUnhaulDate = formatLocalIsoDate();
    draftUnhaulProceeds = "";
    draftUnhaulNote = copy?.note ?? "";
  }

  function closeUnhaulForm() {
    if (copiesPending) return;
    localCopyError = "";
    unhaulTargetCopyId = null;
  }

  async function handleUnhaulSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (copiesPending || unhaulTargetCopyId === null) return;
    localCopyError = "";

    const statusRes = parseDispositionStatusPayload(draftUnhaulStatus);
    if (!statusRes.ok || !statusRes.value) {
      localCopyError = statusRes.ok
        ? "Choose a disposition status."
        : statusRes.message;
      return;
    }
    const dateRes = parseDeaccessionedAtPayload(draftUnhaulDate || null);
    if (!dateRes.ok) {
      localCopyError = dateRes.message;
      return;
    }
    const proceedsRes = parseDisposalProceedsPayload(draftUnhaulProceeds || null);
    if (!proceedsRes.ok) {
      localCopyError = proceedsRes.message;
      return;
    }
    const noteRes = parseCopyNotePayload(draftUnhaulNote || "");
    if (!noteRes.ok) {
      localCopyError = noteRes.message;
      return;
    }

    let ok = false;
    if (unhaulTargetCopyId === "default") {
      ok = onCreateCopy
        ? await onCreateCopy({
            book_format: bookFormat ?? null,
            isbn: isbn ?? null,
            shelf_location: shelfLocation ?? null,
            acquisition_source: acquisitionSource ?? null,
            acquired_at: acquiredAt ?? null,
            purchase_price: purchasePrice ?? null,
            ...(replacementValue ? { replacement_value: replacementValue } : {}),
            copy_condition: copyCondition ?? null,
            disposition_status: statusRes.value,
            deaccessioned_at: dateRes.value,
            disposal_proceeds: proceedsRes.value,
            note: noteRes.value,
            is_primary: false,
          })
        : false;
    } else {
      ok = onUpdateCopy
        ? await onUpdateCopy(unhaulTargetCopyId, {
            disposition_status: statusRes.value,
            deaccessioned_at: dateRes.value,
            disposal_proceeds: proceedsRes.value,
            note: noteRes.value,
          })
        : false;
    }

    if (ok) {
      unhaulTargetCopyId = null;
      localCopyError = "";
    }
  }

  async function handleRestoreCopy(copyId: number) {
    if (copiesPending || !onUpdateCopy) return;
    localCopyError = "";
    await onUpdateCopy(copyId, {
      disposition_status: null,
      deaccessioned_at: null,
      disposal_proceeds: null,
    });
  }

  function closeCopyForm() {
    if (copiesPending) return;
    localCopyError = "";
    editingCopyId = null;
    editingCopyBaseline = null;
    copyFormOpen = false;
  }

  async function handleCopySubmit(event: SubmitEvent) {
    event.preventDefault();
    if (copiesPending) return;
    localCopyError = "";

    const fmtRes = parseBookFormatPayload(draftCopyFormat || null);
    if (!fmtRes.ok) {
      localCopyError = fmtRes.message;
      return;
    }
    const isbnRes = parseCopyIsbnPayload(draftCopyIsbn || null);
    if (!isbnRes.ok) {
      localCopyError = isbnRes.message;
      return;
    }
    const shelfRes = parseShelfLocationPayload(draftCopyShelf || null);
    if (!shelfRes.ok) {
      localCopyError = shelfRes.message;
      return;
    }
    const ddcRes = parseDdcPayload(draftCopyDdc || null);
    if (!ddcRes.ok) {
      localCopyError = ddcRes.message;
      return;
    }
    const lccRes = parseLccPayload(draftCopyLcc || null);
    if (!lccRes.ok) {
      localCopyError = lccRes.message;
      return;
    }
    const callNumberRes = parseCallNumberPayload(draftCopyCallNumber || null);
    if (!callNumberRes.ok) {
      localCopyError = callNumberRes.message;
      return;
    }
    const sourceRes = parseAcquisitionSourcePayload(draftCopySource || null);
    if (!sourceRes.ok) {
      localCopyError = sourceRes.message;
      return;
    }
    const acquiredRes = parseAcquiredAtPayload(draftCopyAcquiredAt || null);
    if (!acquiredRes.ok) {
      localCopyError = acquiredRes.message;
      return;
    }
    const priceRes = parsePurchasePricePayload(draftCopyPrice || null);
    if (!priceRes.ok) {
      localCopyError = priceRes.message;
      return;
    }
    const replacementRes = parseReplacementValuePayload(
      draftCopyReplacementValue || null,
    );
    if (!replacementRes.ok) {
      localCopyError = replacementRes.message;
      return;
    }
    const condRes = parseCopyConditionPayload(draftCopyConditionVal || null);
    if (!condRes.ok) {
      localCopyError = condRes.message;
      return;
    }
    const noteRes = parseCopyNotePayload(draftCopyNote || "");
    if (!noteRes.ok) {
      localCopyError = noteRes.message;
      return;
    }

    const parsedFields: EditableCopyFields = {
      book_format: fmtRes.value,
      isbn: isbnRes.value,
      shelf_location: shelfRes.value,
      ddc: ddcRes.value,
      lcc: lccRes.value,
      call_number: callNumberRes.value,
      acquisition_source: sourceRes.value,
      acquired_at: acquiredRes.value,
      purchase_price: priceRes.value,
      replacement_value: replacementRes.value,
      copy_condition: condRes.value,
      note: noteRes.value,
    };

    let ok = false;
    if (editingCopyId !== null) {
      const patch: BookCopyInput = {};
      if (
        !editingCopyBaseline ||
        parsedFields.book_format !== editingCopyBaseline.book_format
      ) {
        patch.book_format = parsedFields.book_format;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.isbn !== editingCopyBaseline.isbn
      ) {
        patch.isbn = parsedFields.isbn;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.shelf_location !== editingCopyBaseline.shelf_location
      ) {
        patch.shelf_location = parsedFields.shelf_location;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.ddc !== editingCopyBaseline.ddc
      ) {
        patch.ddc = parsedFields.ddc;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.lcc !== editingCopyBaseline.lcc
      ) {
        patch.lcc = parsedFields.lcc;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.call_number !== editingCopyBaseline.call_number
      ) {
        patch.call_number = parsedFields.call_number;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.acquisition_source !== editingCopyBaseline.acquisition_source
      ) {
        patch.acquisition_source = parsedFields.acquisition_source;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.acquired_at !== editingCopyBaseline.acquired_at
      ) {
        patch.acquired_at = parsedFields.acquired_at;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.purchase_price !== editingCopyBaseline.purchase_price
      ) {
        patch.purchase_price = parsedFields.purchase_price;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.replacement_value !== editingCopyBaseline.replacement_value
      ) {
        patch.replacement_value = parsedFields.replacement_value;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.copy_condition !== editingCopyBaseline.copy_condition
      ) {
        patch.copy_condition = parsedFields.copy_condition;
      }
      if (
        !editingCopyBaseline ||
        parsedFields.note !== editingCopyBaseline.note
      ) {
        patch.note = parsedFields.note;
      }

      if (Object.keys(patch).length === 0) {
        copyFormOpen = false;
        editingCopyId = null;
        editingCopyBaseline = null;
        localCopyError = "";
        return;
      }

      ok = onUpdateCopy ? await onUpdateCopy(editingCopyId, patch) : false;
    } else {
      // Spread so a new copy keeps every field, including its classifications.
      const { replacement_value, ...fields } = parsedFields;
      const input: BookCopyInput = {
        ...fields,
        ...(replacement_value !== null ? { replacement_value } : {}),
        is_primary: draftCopyMakePrimary,
      };
      ok = onCreateCopy ? await onCreateCopy(input) : false;
    }

    if (ok) {
      copyFormOpen = false;
      editingCopyId = null;
      editingCopyBaseline = null;
      localCopyError = "";
    }
  }

  async function handlePromoteCopy(copyId: number) {
    if (copiesPending || !onPromoteCopy) return;
    localCopyError = "";
    await onPromoteCopy(copyId);
  }

  async function handleDeleteCopy(copyId: number) {
    if (copiesPending || !onDeleteCopy) return;
    localCopyError = "";
    const ok = await onDeleteCopy(copyId);
    if (ok && editingCopyId === copyId) {
      copyFormOpen = false;
      editingCopyId = null;
      editingCopyBaseline = null;
    }
  }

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
    syncBookShelfPartsFromPath(draftShelfLocation);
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
      syncBookShelfPartsFromPath("");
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
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium bg-surface-500/10"
    >
      <span class="opacity-75">Shelf:</span>
      <span class="max-w-36 truncate">{shelfLocation}</span>
    </span>
  {/if}
  {#if acquisitionSource}
    <span
      data-acquisition-source-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium bg-surface-500/10"
    >
      <span class="opacity-75">From:</span>
      <span class="max-w-36 truncate">{acquisitionSource}</span>
    </span>
  {/if}
  {#if acquiredAt}
    <span
      data-acquired-at-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium bg-surface-500/10"
    >
      <span class="opacity-75">Acquired:</span>
      <span>{acquiredAt}</span>
    </span>
  {/if}
  {#if purchasePrice}
    <span
      data-purchase-price-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium bg-surface-500/10"
    >
      <span class="opacity-75">Price:</span>
      <span class="max-w-24 truncate">{purchasePrice}</span>
    </span>
  {/if}
  {#if replacementValue}
    <span
      data-replacement-value-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium bg-surface-500/10"
    >
      <span class="opacity-75">Replacement:</span>
      <span class="max-w-24 truncate">{replacementValue}</span>
    </span>
  {/if}
  {#if dispositionStatus}
    <span
      data-disposition-status-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium preset-tonal-warning"
    >
      <span>Previously owned · {DISPOSITION_STATUS_LABELS[dispositionStatus]}</span>
      {#if deaccessionedAt}
        <span class="opacity-80">· {deaccessionedAt}</span>
      {/if}
      {#if disposalProceeds}
        <span class="opacity-80">· {disposalProceeds}</span>
      {/if}
    </span>
  {/if}
  {#if copyCondition}
    <span
      data-copy-condition-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium bg-surface-500/10"
    >
      <span class="opacity-75">Condition:</span>
      <span>{COPY_CONDITION_LABELS[copyCondition]}</span>
    </span>
  {/if}
  {#if inventoryStatus}
    <span
      data-inventory-status-badge={`${scope}-${itemId}`}
      class={`inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium ${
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
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-container px-2.5 py-1 text-xs font-medium preset-tonal-warning"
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
    class={`btn btn-xs btn-reflow min-h-9 ${
      inventoryStatus === "present"
        ? "border-success-500/60 preset-tonal-success"
        : "preset-tonal-surface"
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
    class={`btn btn-xs btn-reflow min-h-9 ${
      inventoryStatus === "missing"
        ? "border-warning-500/60 preset-tonal-warning"
        : "preset-tonal-surface"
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
      class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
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
    class={`btn btn-xs btn-reflow min-h-9 ${
      editorOpen
        ? "preset-tonal-primary"
        : "preset-tonal-surface"
    }`}
    onclick={() => (editorOpen ? void closeEditor() : openEditor())}
  >
    {editorOpen
      ? "Close"
      : hasMetadata
        ? "Edit shelf"
        : "Shelf & purchase"}
  </button>

  {#if hasCopiesFeature}
    {#if resolvedCopyCount > 1}
      <span
        data-book-copy-count-badge={`${scope}-${itemId}`}
        class="badge preset-tonal-primary text-xs font-medium"
      >
        {resolvedCopyCount} copies
      </span>
    {/if}
    <button
      type="button"
      data-book-copies-toggle={`${scope}-${itemId}`}
      aria-disabled={copiesPending}
      aria-busy={copiesPending}
      aria-expanded={copiesPanelOpen}
      aria-label={`Manage copies and editions for ${bookTitle}`}
      class={`btn btn-xs btn-reflow min-h-9 ${
        copiesPanelOpen
          ? "preset-tonal-primary"
          : "preset-tonal-surface"
      }`}
      onclick={() => {
        if (copiesPending) return;
        copiesPanelOpen = !copiesPanelOpen;
        if (!copiesPanelOpen) {
          copyFormOpen = false;
          editingCopyId = null;
          unhaulTargetCopyId = null;
          localCopyError = "";
        }
      }}
    >
      {copiesPanelOpen
        ? "Close copies"
        : resolvedCopyCount > 1
          ? `Copies (${resolvedCopyCount})`
          : "Copies"}
    </button>
  {/if}
</div>

{#if hasCopiesFeature && copiesPanelOpen}
  <section
    aria-label={`Copies and editions for ${bookTitle}`}
    data-book-copies-panel={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-container bg-surface-500/10 p-3 text-xs"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h4 class="text-xs font-semibold text-surface-800-200">
        Copies &amp; editions
      </h4>
      {#if !copyFormOpen}
        <button
          type="button"
          data-book-copy-add={`${scope}-${itemId}`}
          aria-disabled={copiesPending}
          aria-busy={copiesPending}
          class="btn btn-xs btn-reflow min-h-9 preset-tonal-primary"
          onclick={openAddCopyForm}
        >
          Add copy
        </button>
      {/if}
    </div>

    {#if copies.length === 0}
      <div
        data-book-copy-default-summary={`${scope}-${itemId}`}
        class="rounded-container bg-surface-500/10 p-2.5 text-xs text-surface-700-300"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-1.5 font-medium text-surface-900-100">
            <span class="badge preset-tonal-primary text-xs">Primary</span>
            <span>{formatBookFormatLabel(bookFormat) || "Default copy"}</span>
            {#if isbn}
              <span class="text-surface-700-300">· ISBN {isbn}</span>
            {/if}
          </div>
          {#if onCreateCopy && !dispositionStatus}
            <button
              type="button"
              data-book-copy-unhaul={`${scope}-${itemId}-default`}
              aria-disabled={copiesPending}
              aria-busy={copiesPending}
              aria-label={`Record unhaul for ${bookTitle}`}
              class="btn btn-xs btn-reflow min-h-9 preset-tonal-warning"
              onclick={() => openUnhaulForm(null)}
            >
              Record unhaul
            </button>
          {/if}
        </div>
        {#if shelfLocation || acquisitionSource || acquiredAt || purchasePrice || replacementValue || copyCondition}
          <p class="mt-1 text-xs text-surface-700-300">
            {[
              shelfLocation,
              acquisitionSource,
              acquiredAt,
              purchasePrice,
              replacementValue ? `Replacement ${replacementValue}` : null,
              copyCondition ? COPY_CONDITION_LABELS[copyCondition] : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        {/if}
        {#if effectiveCallNumber || effectiveDdc || effectiveLcc || workDdc || workLcc}
          <p
            data-book-copy-default-classification={`${scope}-${itemId}`}
            class="mt-1 text-xs text-surface-700-300"
          >
            {[
              effectiveCallNumber ? `Call # ${effectiveCallNumber}` : null,
              effectiveDdc || workDdc ? `DDC ${effectiveDdc || workDdc}` : null,
              effectiveLcc || workLcc ? `LCC ${effectiveLcc || workLcc}` : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
        {/if}
        <p class="mt-1 text-xs text-surface-700-300">
          Add another copy to track multiple editions, formats, or shelf locations under this work.
        </p>
      </div>
    {:else}
      <ul class="grid gap-2" data-book-copies-list={`${scope}-${itemId}`}>
        {#each copies as copy (copy.id)}
          {const deaccessioned = $derived(isCopyDeaccessioned(copy))}
          <li
            data-book-copy-row={`${scope}-${itemId}-${copy.id}`}
            data-book-copy-deaccessioned={deaccessioned ? "true" : "false"}
            class={`flex flex-wrap items-start justify-between gap-2 rounded-container p-2.5 ${
              deaccessioned
                ? "bg-warning-500/10 opacity-85"
                : "bg-surface-500/10"
            }`}
          >
            <div class="min-w-0 flex-1 space-y-0.5">
              <div class="flex flex-wrap items-center gap-1.5">
                {#if copy.is_primary && !deaccessioned}
                  <span class="badge preset-tonal-primary text-xs font-semibold">
                    Primary
                  </span>
                {/if}
                {#if copy.disposition_status}
                  <span
                    data-book-copy-disposition-badge={`${scope}-${itemId}-${copy.id}`}
                    class="badge preset-tonal-warning text-xs font-semibold"
                  >
                    {DISPOSITION_STATUS_LABELS[copy.disposition_status]}
                    {#if copy.deaccessioned_at}
                      · {copy.deaccessioned_at}
                    {/if}
                    {#if copy.disposal_proceeds}
                      · {copy.disposal_proceeds}
                    {/if}
                  </span>
                {/if}
                <span class="font-semibold text-surface-900-100">
                  {formatBookFormatLabel(copy.book_format) || "Unspecified format"}
                </span>
                {#if copy.isbn}
                  <span class="text-xs text-surface-700-300">
                    ISBN {copy.isbn}
                  </span>
                {/if}
                {#if copy.copy_condition}
                  <span class="badge preset-tonal-surface text-xs">
                    {COPY_CONDITION_LABELS[copy.copy_condition]}
                  </span>
                {/if}
              </div>
              {#if copy.shelf_location || copy.acquisition_source || copy.acquired_at || copy.purchase_price || copy.replacement_value}
                <p class="text-xs text-surface-700-300">
                  {[
                    copy.shelf_location,
                    copy.acquisition_source,
                    copy.acquired_at,
                    copy.purchase_price,
                    copy.replacement_value
                      ? `Replacement ${copy.replacement_value}`
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              {/if}
              {#if copy.call_number || copy.ddc || copy.lcc || (copy.is_primary && (workDdc || workLcc))}
                <p
                  data-book-copy-classification={`${scope}-${itemId}-${copy.id}`}
                  class="text-xs text-surface-700-300"
                >
                  {[
                    copy.call_number ? `Call # ${copy.call_number}` : null,
                    copy.ddc
                      ? `DDC ${copy.ddc}`
                      : copy.is_primary && workDdc
                        ? `DDC ${workDdc} (work default)`
                        : null,
                    copy.lcc
                      ? `LCC ${copy.lcc}`
                      : copy.is_primary && workLcc
                        ? `LCC ${workLcc} (work default)`
                        : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              {/if}
              {#if copy.note}
                <p class="text-xs italic text-surface-700-300">
                  {copy.note}
                </p>
              {/if}
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              {#if onUpdateCopy}
                <button
                  type="button"
                  data-book-copy-edit={`${scope}-${itemId}-${copy.id}`}
                  aria-disabled={copiesPending}
                  aria-busy={copiesPending}
                  aria-label={`Edit copy ${copy.id} of ${bookTitle}`}
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                  onclick={() => openEditCopyForm(copy)}
                >
                  Edit
                </button>
              {/if}
              {#if !deaccessioned && onUpdateCopy}
                <button
                  type="button"
                  data-book-copy-unhaul={`${scope}-${itemId}-${copy.id}`}
                  aria-disabled={copiesPending}
                  aria-busy={copiesPending}
                  aria-label={`Record unhaul for copy ${copy.id} of ${bookTitle}`}
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-warning"
                  onclick={() => openUnhaulForm(copy)}
                >
                  Record unhaul
                </button>
              {/if}
              {#if deaccessioned && onUpdateCopy}
                <button
                  type="button"
                  data-book-copy-restore={`${scope}-${itemId}-${copy.id}`}
                  aria-disabled={copiesPending}
                  aria-busy={copiesPending}
                  aria-label={`Restore copy ${copy.id} of ${bookTitle}`}
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-success"
                  onclick={() => void handleRestoreCopy(copy.id)}
                >
                  Restore copy
                </button>
              {/if}
              {#if !copy.is_primary && !deaccessioned && onPromoteCopy}
                <button
                  type="button"
                  data-book-copy-promote={`${scope}-${itemId}-${copy.id}`}
                  aria-disabled={copiesPending}
                  aria-busy={copiesPending}
                  aria-label={`Set copy ${copy.id} of ${bookTitle} as primary`}
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-primary"
                  onclick={() => void handlePromoteCopy(copy.id)}
                >
                  Set primary
                </button>
              {/if}
              {#if onDeleteCopy}
                <button
                  type="button"
                  data-book-copy-delete={`${scope}-${itemId}-${copy.id}`}
                  aria-disabled={copiesPending}
                  aria-busy={copiesPending}
                  aria-label={`Delete copy ${copy.id} of ${bookTitle} permanently`}
                  class="btn btn-xs btn-reflow min-h-9 border-error-500/40 preset-tonal-error"
                  onclick={() => void handleDeleteCopy(copy.id)}
                >
                  Delete permanently
                </button>
              {/if}
            </div>
          </li>
        {/each}
      </ul>
    {/if}

    {#if unhaulTargetCopyId !== null}
      <form
        novalidate
        aria-label={`Record unhaul for ${bookTitle}`}
        data-book-copy-unhaul-form={`${scope}-${itemId}`}
        class="grid gap-2.5 rounded-container bg-warning-500/10 p-2.5"
        onsubmit={(event) => void handleUnhaulSubmit(event)}
      >
        <p class="text-xs font-semibold text-surface-800-200">
          Record unhaul (preserves ownership history)
        </p>
        <div class="grid gap-2 sm:grid-cols-3">
          <div>
            <label
              for={`unhaul-status-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Disposition
            </label>
            <select
              id={`unhaul-status-${scope}-${itemId}`}
              data-book-copy-unhaul-status={`${scope}-${itemId}`}
              value={draftUnhaulStatus}
              aria-disabled={copiesPending}
              onchange={(event) => {
                if (copiesPending) {
                  event.currentTarget.value = draftUnhaulStatus;
                  return;
                }
                draftUnhaulStatus = event.currentTarget.value as DispositionStatus;
              }}
              class="select min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            >
              {#each DISPOSITION_STATUS_VALUES as status (status)}
                <option value={status}>{DISPOSITION_STATUS_LABELS[status]}</option>
              {/each}
            </select>
          </div>
          <div>
            <label
              for={`unhaul-date-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Date deaccessioned
            </label>
            <input
              id={`unhaul-date-${scope}-${itemId}`}
              data-book-copy-unhaul-date={`${scope}-${itemId}`}
              type="text"
              inputmode="numeric"
              maxlength={10}
              placeholder="YYYY, YYYY-MM, or YYYY-MM-DD"
              bind:value={draftUnhaulDate}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
          <div>
            <label
              for={`unhaul-proceeds-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Disposal proceeds
            </label>
            <input
              id={`unhaul-proceeds-${scope}-${itemId}`}
              data-book-copy-unhaul-proceeds={`${scope}-${itemId}`}
              type="text"
              maxlength={MAX_DISPOSAL_PROCEEDS_LENGTH}
              placeholder="$12.00, €10"
              bind:value={draftUnhaulProceeds}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
        </div>
        <div>
          <label
            for={`unhaul-note-${scope}-${itemId}`}
            class="mb-1 block text-xs font-semibold text-surface-700-300"
          >
            Disposition note
          </label>
          <input
            id={`unhaul-note-${scope}-${itemId}`}
            data-book-copy-unhaul-note={`${scope}-${itemId}`}
            type="text"
            maxlength={MAX_COPY_NOTE_LENGTH}
            placeholder="Sold to local bookshop, gifted to a friend…"
            bind:value={draftUnhaulNote}
            readonly={copiesPending}
            class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
          />
        </div>
        <div class="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            aria-disabled={copiesPending}
            class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
            onclick={closeUnhaulForm}
          >
            Cancel
          </button>
          <button
            type="submit"
            data-book-copy-unhaul-save={`${scope}-${itemId}`}
            aria-disabled={copiesPending}
            aria-busy={copiesPending}
            class="btn btn-xs btn-reflow min-h-9 preset-filled-warning-500"
          >
            {copiesPending ? "Saving…" : "Save unhaul"}
          </button>
        </div>
      </form>
    {/if}

    {#if copyFormOpen}
      <form
        novalidate
        aria-label={editingCopyId !== null
          ? `Edit copy for ${bookTitle}`
          : `Add copy for ${bookTitle}`}
        data-book-copy-form={`${scope}-${itemId}`}
        class="grid gap-2.5 rounded-container bg-surface-500/10 p-2.5"
        onsubmit={(event) => void handleCopySubmit(event)}
      >
        <div class="grid gap-2 sm:grid-cols-2">
          <div>
            <label
              for={`copy-format-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Format
            </label>
            <select
              id={`copy-format-${scope}-${itemId}`}
              data-book-copy-format-select={`${scope}-${itemId}`}
              value={draftCopyFormat}
              aria-disabled={copiesPending}
              onchange={(event) => {
                if (copiesPending) {
                  event.currentTarget.value = draftCopyFormat;
                  return;
                }
                draftCopyFormat = event.currentTarget.value;
              }}
              class="select min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            >
              <option value="">Not set</option>
              {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                <option value={opt.value}>{opt.label}</option>
              {/each}
            </select>
          </div>
          <div>
            <label
              for={`copy-isbn-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              ISBN
            </label>
            <input
              id={`copy-isbn-${scope}-${itemId}`}
              data-book-copy-isbn-input={`${scope}-${itemId}`}
              type="text"
              maxlength={MAX_COPY_ISBN_LENGTH}
              placeholder="9780441013593"
              bind:value={draftCopyIsbn}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
        </div>
        <div class="grid gap-2 sm:grid-cols-2">
          <div>
            <label
              for={`copy-shelf-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Shelf location
            </label>
            <input
              id={`copy-shelf-${scope}-${itemId}`}
              data-book-copy-shelf-input={`${scope}-${itemId}`}
              type="text"
              list={shelfDatalistId}
              maxlength={MAX_SHELF_LOCATION_LENGTH}
              placeholder="Living Room > Bookcase A > Shelf 1"
              bind:value={draftCopyShelf}
              oninput={() => syncCopyShelfPartsFromPath(draftCopyShelf)}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
            <div class="mt-1.5 grid grid-cols-3 gap-1.5">
              <input
                type="text"
                aria-label="Copy room"
                data-book-copy-shelf-room={`${scope}-${itemId}`}
                placeholder="Room"
                bind:value={draftCopyShelfRoom}
                oninput={syncCopyShelfPathFromParts}
                readonly={copiesPending}
                class="input min-h-8 w-full rounded-lg px-2 py-0.5 text-[11px]"
              />
              <input
                type="text"
                aria-label="Copy bookcase"
                data-book-copy-shelf-bookcase={`${scope}-${itemId}`}
                placeholder="Bookcase"
                bind:value={draftCopyShelfBookcase}
                oninput={syncCopyShelfPathFromParts}
                readonly={copiesPending}
                class="input min-h-8 w-full rounded-lg px-2 py-0.5 text-[11px]"
              />
              <input
                type="text"
                aria-label="Copy shelf"
                data-book-copy-shelf-slot={`${scope}-${itemId}`}
                placeholder="Shelf"
                bind:value={draftCopyShelfSlot}
                oninput={syncCopyShelfPathFromParts}
                readonly={copiesPending}
                class="input min-h-8 w-full rounded-lg px-2 py-0.5 text-[11px]"
              />
            </div>
          </div>
          <div>
            <label
              for={`copy-source-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Acquisition source
            </label>
            <input
              id={`copy-source-${scope}-${itemId}`}
              data-book-copy-source-input={`${scope}-${itemId}`}
              type="text"
              list={sourceDatalistId}
              maxlength={MAX_ACQUISITION_SOURCE_LENGTH}
              placeholder="Powell's, Libro.fm, Gift"
              bind:value={draftCopySource}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
        </div>
        <div class="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label
              for={`copy-ddc-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Dewey (DDC)
            </label>
            <input
              id={`copy-ddc-${scope}-${itemId}`}
              data-book-copy-ddc-input={`${scope}-${itemId}`}
              type="text"
              maxlength={MAX_DDC_LENGTH}
              placeholder={workDdc ? `Default: ${workDdc}` : "e.g. 813.54"}
              bind:value={draftCopyDdc}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
          <div>
            <label
              for={`copy-lcc-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Library of Congress (LCC)
            </label>
            <input
              id={`copy-lcc-${scope}-${itemId}`}
              data-book-copy-lcc-input={`${scope}-${itemId}`}
              type="text"
              maxlength={MAX_LCC_LENGTH}
              placeholder={workLcc ? `Default: ${workLcc}` : "e.g. PS3562.E42"}
              bind:value={draftCopyLcc}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
          <div>
            <label
              for={`copy-call-number-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Call number
            </label>
            <input
              id={`copy-call-number-${scope}-${itemId}`}
              data-book-copy-call-number-input={`${scope}-${itemId}`}
              type="text"
              maxlength={MAX_CALL_NUMBER_LENGTH}
              placeholder="e.g. FIC LEG, SF 813"
              bind:value={draftCopyCallNumber}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
        </div>
        <div class="grid gap-2 sm:grid-cols-3">
          <div>
            <label
              for={`copy-acquired-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Date acquired
            </label>
            <input
              id={`copy-acquired-${scope}-${itemId}`}
              data-book-copy-acquired-input={`${scope}-${itemId}`}
              type="text"
              inputmode="numeric"
              maxlength={10}
              placeholder="YYYY, YYYY-MM, or YYYY-MM-DD"
              bind:value={draftCopyAcquiredAt}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
          <div>
            <label
              for={`copy-price-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Purchase price
            </label>
            <input
              id={`copy-price-${scope}-${itemId}`}
              data-book-copy-price-input={`${scope}-${itemId}`}
              type="text"
              maxlength={MAX_PURCHASE_PRICE_LENGTH}
              placeholder="$18.50, Free"
              bind:value={draftCopyPrice}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
          <div>
            <label
              for={`copy-replacement-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Replacement value
            </label>
            <input
              id={`copy-replacement-${scope}-${itemId}`}
              data-book-copy-replacement-input={`${scope}-${itemId}`}
              type="text"
              maxlength={MAX_REPLACEMENT_VALUE_LENGTH}
              placeholder="$45.00, €35"
              bind:value={draftCopyReplacementValue}
              readonly={copiesPending}
              class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
            />
          </div>
          <div>
            <label
              for={`copy-cond-${scope}-${itemId}`}
              class="mb-1 block text-xs font-semibold text-surface-700-300"
            >
              Copy condition
            </label>
            <select
              id={`copy-cond-${scope}-${itemId}`}
              data-book-copy-condition-select={`${scope}-${itemId}`}
              value={draftCopyConditionVal}
              aria-disabled={copiesPending}
              onchange={(event) => {
                if (copiesPending) {
                  event.currentTarget.value = draftCopyConditionVal;
                  return;
                }
                draftCopyConditionVal = event.currentTarget.value;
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
        <div>
          <label
            for={`copy-note-${scope}-${itemId}`}
            class="mb-1 block text-xs font-semibold text-surface-700-300"
          >
            Copy note
          </label>
          <input
            id={`copy-note-${scope}-${itemId}`}
            data-book-copy-note-input={`${scope}-${itemId}`}
            type="text"
            maxlength={MAX_COPY_NOTE_LENGTH}
            placeholder="Signed first edition, commute audio copy…"
            bind:value={draftCopyNote}
            readonly={copiesPending}
            class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
          />
        </div>
        <div class="flex flex-wrap items-center justify-end gap-2">
          {#if editingCopyId === null}
            <button
              type="button"
              data-book-copy-primary-toggle={`${scope}-${itemId}`}
              aria-pressed={draftCopyMakePrimary}
              aria-disabled={copiesPending}
              class={`btn btn-xs btn-reflow mr-auto min-h-9 ${
                draftCopyMakePrimary
                  ? "preset-tonal-primary"
                  : "preset-tonal-surface"
              }`}
              onclick={() => {
                if (copiesPending) return;
                draftCopyMakePrimary = !draftCopyMakePrimary;
              }}
            >
              {draftCopyMakePrimary ? "Will be primary copy" : "Make primary copy"}
            </button>
          {/if}
          <button
            type="button"
            aria-disabled={copiesPending}
            class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
            onclick={closeCopyForm}
          >
            Cancel
          </button>
          <button
            type="submit"
            data-book-copy-save={`${scope}-${itemId}`}
            aria-disabled={copiesPending}
            aria-busy={copiesPending}
            class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
          >
            {copiesPending
              ? "Saving…"
              : editingCopyId !== null
                ? "Save copy"
                : "Add copy"}
          </button>
        </div>
      </form>
    {/if}

    {#if effectiveCopiesError}
      <p
        role="alert"
        class="text-xs font-medium leading-4 text-error-700-300"
      >
        {effectiveCopiesError}
      </p>
    {/if}
  </section>
{/if}

{#if editorOpen}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <form
    novalidate
    data-shelf-acquisition-form={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-container bg-surface-500/10 p-3 text-xs"
    onkeydown={handleFormKeydown}
    onsubmit={(event) => void handleSubmit(event)}
  >
    <div class="grid gap-2 sm:grid-cols-2">
      <div>
        <label
          for={`shelf-location-${scope}-${itemId}`}
          class="mb-1 block text-xs font-semibold text-surface-700-300"
        >
          Shelf location
        </label>
        <input
          id={`shelf-location-${scope}-${itemId}`}
          data-shelf-location-input={`${scope}-${itemId}`}
          type="text"
          list={shelfDatalistId}
          maxlength={MAX_SHELF_LOCATION_LENGTH}
          placeholder="Living Room > Bookcase A > Shelf 1, Kindle"
          bind:value={draftShelfLocation}
          oninput={() => syncBookShelfPartsFromPath(draftShelfLocation)}
          readonly={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
        <div class="mt-1.5 grid grid-cols-3 gap-1.5">
          <input
            type="text"
            aria-label="Room"
            data-shelf-room-input={`${scope}-${itemId}`}
            placeholder="Room"
            bind:value={draftShelfRoom}
            oninput={syncBookShelfPathFromParts}
            readonly={pending}
            class="input min-h-8 w-full rounded-lg px-2 py-0.5 text-[11px]"
          />
          <input
            type="text"
            aria-label="Bookcase"
            data-shelf-bookcase-input={`${scope}-${itemId}`}
            placeholder="Bookcase"
            bind:value={draftShelfBookcase}
            oninput={syncBookShelfPathFromParts}
            readonly={pending}
            class="input min-h-8 w-full rounded-lg px-2 py-0.5 text-[11px]"
          />
          <input
            type="text"
            aria-label="Shelf"
            data-shelf-slot-input={`${scope}-${itemId}`}
            placeholder="Shelf"
            bind:value={draftShelfSlot}
            oninput={syncBookShelfPathFromParts}
            readonly={pending}
            class="input min-h-8 w-full rounded-lg px-2 py-0.5 text-[11px]"
          />
        </div>
      </div>
      <div>
        <label
          for={`acquisition-source-${scope}-${itemId}`}
          class="mb-1 block text-xs font-semibold text-surface-700-300"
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
          class="mb-1 block text-xs font-semibold text-surface-700-300"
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
          class="mb-1 block text-xs font-semibold text-surface-700-300"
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
          class="mb-1 block text-xs font-semibold text-surface-700-300"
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
        class="text-xs font-medium leading-4 text-error-700-300"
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
          class="btn btn-xs btn-reflow mr-auto min-h-9 border-error-500/40 preset-tonal-error"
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
    class="mt-1 w-full text-xs font-medium leading-4 text-error-700-300"
  >
    {error}
  </p>
{/if}
