<script lang="ts">
  import { untrack } from "svelte";
  import { Check } from "@lucide/svelte";
  import SwitchControl from "#lib/components/SwitchControl.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import {
    MAX_CUSTOM_FIELD_TEXT_LENGTH,
    normalizeCustomFieldValues,
    type CustomFieldDefinition,
    type CustomFieldValuesMap,
  } from "#lib/custom-fields.js";

  type Props = {
    bookType: "candidate" | "read";
    bookId: number;
    bookTitle: string;
    definitions: readonly CustomFieldDefinition[];
    initialValues?: CustomFieldValuesMap;
    profileHeaders?: Record<string, string>;
    onSaved?: (values: CustomFieldValuesMap) => void;
  };

  let {
    bookType,
    bookId,
    bookTitle,
    definitions,
    initialValues,
    profileHeaders = {},
    onSaved,
  }: Props = $props();

  let loading = $state(false);
  let saving = $state(false);
  let error = $state("");
  let notice = $state("");
  let savedValues = $state<CustomFieldValuesMap>({});
  let draftStrings = $state<Record<string, string>>({});
  let draftBooleans = $state<Record<string, boolean>>({});
  let dirtySlugs = $state<Set<string>>(new Set());

  const targetKey = $derived(
    definitions.length === 0
      ? ""
      : `${bookType}:${bookId}:${definitions.map((d) => d.id).join(",")}`,
  );

  function hydrateDrafts(values: CustomFieldValuesMap) {
    savedValues = values;
    const nextStrings: Record<string, string> = {};
    const nextBools: Record<string, boolean> = {};
    for (const field of definitions) {
      const val = values[field.slug];
      if (field.field_type === "boolean") {
        nextBools[field.slug] = val === true;
      } else {
        nextStrings[field.slug] = val === undefined ? "" : String(val);
      }
    }
    draftStrings = nextStrings;
    draftBooleans = nextBools;
    dirtySlugs = new Set();
  }

  $effect(() => {
    const key = targetKey;
    if (!key) {
      loading = false;
      return;
    }
    const currentType = bookType;
    const currentId = bookId;
    const currentHeaders = { ...profileHeaders };
    error = "";
    notice = "";
    const seeded = untrack(() => initialValues);
    if (seeded) {
      hydrateDrafts(normalizeCustomFieldValues(seeded));
    }
    let aborted = false;
    loading = true;
    void fetch(`/api/custom-fields/books/${currentType}/${currentId}`, {
      headers: currentHeaders,
    })
      .then(async (response) => {
        const payload = await response.json().catch(() => null);
        if (aborted) return;
        if (!response.ok) {
          error = payloadErrorMessage(
            payload,
            "Custom field values could not be loaded.",
          );
          return;
        }
        hydrateDrafts(normalizeCustomFieldValues(payload?.values));
      })
      .catch((err) => {
        if (aborted) return;
        error = clientFetchErrorMessage(
          err,
          "Custom field values could not be loaded.",
        );
      })
      .finally(() => {
        if (!aborted) loading = false;
      });
    return () => {
      aborted = true;
    };
  });

  function markDirty(slug: string) {
    const next = new Set(dirtySlugs);
    next.add(slug);
    dirtySlugs = next;
    notice = "";
    error = "";
  }

  const hasChanges = $derived(dirtySlugs.size > 0);

  async function handleSave(event: SubmitEvent) {
    event.preventDefault();
    if (saving || definitions.length === 0) return;

    const outgoing: Record<string, string | boolean | null> = {};
    for (const field of definitions) {
      if (!dirtySlugs.has(field.slug)) continue;
      if (field.field_type === "boolean") {
        outgoing[field.slug] = Boolean(draftBooleans[field.slug]);
      } else {
        const raw = (draftStrings[field.slug] ?? "").trim();
        outgoing[field.slug] = raw === "" ? null : raw;
      }
    }
    if (Object.keys(outgoing).length === 0) return;

    saving = true;
    error = "";
    notice = "";
    try {
      const response = await fetch(
        `/api/custom-fields/books/${bookType}/${bookId}`,
        {
          method: "PUT",
          headers: { "content-type": "application/json", ...profileHeaders },
          body: JSON.stringify({ values: outgoing }),
        },
      );
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        error = payloadErrorMessage(
          payload,
          "Custom field values could not be saved.",
        );
        return;
      }
      const nextValues = normalizeCustomFieldValues(payload?.values);
      hydrateDrafts(nextValues);
      onSaved?.(nextValues);
      notice = "Custom fields saved.";
    } catch (err) {
      error = clientFetchErrorMessage(
        err,
        "Custom field values could not be saved.",
      );
    } finally {
      saving = false;
    }
  }
</script>

{#if definitions.length > 0}
  <section
    class="border-t border-surface-300-700/50 pt-4"
    data-book-custom-fields-section={`${bookType}-${bookId}`}
  >
    <StatusRegion message={notice} immediate />
    <StatusRegion role="alert" message={error} immediate />

    <h3 class="mb-3 text-sm font-semibold text-surface-950-50">
      Custom fields
    </h3>

    {#if error}
      <p
        role="alert"
        data-book-custom-fields-error
        class="mb-3 rounded-lg border border-error-500/40 bg-error-500/10 px-2.5 py-1.5 text-xs font-medium text-error-700-300"
      >
        {error}
      </p>
    {/if}

    {#if notice}
      <p
        data-book-custom-fields-notice
        class="mb-3 rounded-lg border border-success-500/40 bg-success-500/10 px-2.5 py-1.5 text-xs font-medium text-success-700-300"
      >
        {notice}
      </p>
    {/if}

    <form
      novalidate
      onsubmit={handleSave}
      data-book-custom-fields-form={`${bookType}-${bookId}`}
      class="grid gap-3"
    >
      {#each definitions as field (field.id)}
        {#if field.field_type === "boolean"}
          <div class="flex items-center justify-between gap-3 rounded-lg bg-surface-500/5 px-3 py-2">
            <span
              id={`cf-label-${bookType}-${bookId}-${field.slug}`}
              class="text-xs font-medium text-surface-900-100"
            >
              {field.label}
            </span>
            <SwitchControl
              id={`cf-input-${bookType}-${bookId}-${field.slug}`}
              checked={Boolean(draftBooleans[field.slug])}
              ariaLabel={`${field.label} for ${bookTitle}`}
              disabled={saving || loading}
              onToggle={(nextChecked) => {
                draftBooleans = {
                  ...draftBooleans,
                  [field.slug]: nextChecked,
                };
                markDirty(field.slug);
              }}
            />
          </div>
        {:else if field.field_type === "select"}
          <div class="grid gap-1">
            <label
              for={`cf-input-${bookType}-${bookId}-${field.slug}`}
              class="text-xs font-medium text-surface-900-100"
            >
              {field.label}
            </label>
            <select
              id={`cf-input-${bookType}-${bookId}-${field.slug}`}
              data-custom-field-input={field.slug}
              value={draftStrings[field.slug] ?? ""}
              disabled={saving || loading}
              onchange={(event) => {
                draftStrings = {
                  ...draftStrings,
                  [field.slug]: (event.currentTarget as HTMLSelectElement).value,
                };
                markDirty(field.slug);
              }}
              class="select min-h-10 w-full rounded-lg px-2.5 text-xs preset-tonal-surface"
            >
              <option value="">Not set</option>
              {#each field.options as opt (opt)}
                <option value={opt}>{opt}</option>
              {/each}
              {#if savedValues[field.slug] && typeof savedValues[field.slug] === "string" && !field.options.includes(String(savedValues[field.slug]))}
                <option value={String(savedValues[field.slug])}>
                  {String(savedValues[field.slug])}
                </option>
              {/if}
            </select>
          </div>
        {:else if field.field_type === "number"}
          <div class="grid gap-1">
            <label
              for={`cf-input-${bookType}-${bookId}-${field.slug}`}
              class="text-xs font-medium text-surface-900-100"
            >
              {field.label}
            </label>
            <input
              id={`cf-input-${bookType}-${bookId}-${field.slug}`}
              type="number"
              step="any"
              data-custom-field-input={field.slug}
              value={draftStrings[field.slug] ?? ""}
              disabled={saving || loading}
              oninput={(event) => {
                draftStrings = {
                  ...draftStrings,
                  [field.slug]: (event.currentTarget as HTMLInputElement).value,
                };
                markDirty(field.slug);
              }}
              class="input min-h-10 w-full rounded-lg px-2.5 text-xs preset-tonal-surface"
            />
          </div>
        {:else if field.field_type === "date"}
          <div class="grid gap-1">
            <label
              for={`cf-input-${bookType}-${bookId}-${field.slug}`}
              class="text-xs font-medium text-surface-900-100"
            >
              {field.label}
            </label>
            <input
              id={`cf-input-${bookType}-${bookId}-${field.slug}`}
              type="date"
              data-custom-field-input={field.slug}
              value={draftStrings[field.slug] ?? ""}
              disabled={saving || loading}
              oninput={(event) => {
                draftStrings = {
                  ...draftStrings,
                  [field.slug]: (event.currentTarget as HTMLInputElement).value,
                };
                markDirty(field.slug);
              }}
              class="input min-h-10 w-full rounded-lg px-2.5 text-xs preset-tonal-surface"
            />
          </div>
        {:else}
          <div class="grid gap-1">
            <label
              for={`cf-input-${bookType}-${bookId}-${field.slug}`}
              class="text-xs font-medium text-surface-900-100"
            >
              {field.label}
            </label>
            <input
              id={`cf-input-${bookType}-${bookId}-${field.slug}`}
              type="text"
              maxlength={MAX_CUSTOM_FIELD_TEXT_LENGTH}
              data-custom-field-input={field.slug}
              value={draftStrings[field.slug] ?? ""}
              disabled={saving || loading}
              oninput={(event) => {
                draftStrings = {
                  ...draftStrings,
                  [field.slug]: (event.currentTarget as HTMLInputElement).value,
                };
                markDirty(field.slug);
              }}
              class="input min-h-10 w-full rounded-lg px-2.5 text-xs preset-tonal-surface"
            />
          </div>
        {/if}
      {/each}

      <div class="flex flex-wrap items-center gap-2 pt-1">
        <button
          type="submit"
          data-save-book-custom-fields={`${bookType}-${bookId}`}
          aria-label={`Save custom fields for ${bookTitle}`}
          disabled={!hasChanges && !saving}
          aria-disabled={saving}
          aria-busy={saving}
          class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
        >
          <Check size={13} aria-hidden="true" />
          Save custom fields
        </button>
      </div>
    </form>
  </section>
{/if}
