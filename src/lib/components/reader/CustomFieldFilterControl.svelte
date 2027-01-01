<script lang="ts">
  import { X } from "@lucide/svelte";
  import type { CustomFieldDefinition } from "#lib/custom-fields.js";

  type Props = {
    definitions: readonly CustomFieldDefinition[];
    fieldSlug: string;
    filterValue: string;
    scope: "shortlist" | "history";
    onFieldChange: (nextSlug: string) => void;
    onValueChange: (nextValue: string) => void;
    onClear: () => void;
  };

  let {
    definitions,
    fieldSlug,
    filterValue,
    scope,
    onFieldChange,
    onValueChange,
    onClear,
  }: Props = $props();

  const selectedDef = $derived(
    definitions.find((def) => def.slug === fieldSlug),
  );
  const isActive = $derived(Boolean(selectedDef && filterValue.trim()));
  const scopeLabel = $derived(
    scope === "history" ? "reading history" : "shortlist",
  );
</script>

{#if definitions.length > 0}
  <div
    data-custom-field-filter={scope}
    class="flex flex-wrap items-end gap-2"
  >
    <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
      <span>Custom field</span>
      <select
        aria-label={`Filter ${scopeLabel} by custom field`}
        data-custom-field-filter-select={scope}
        value={fieldSlug}
        onchange={(event) => {
          onFieldChange((event.currentTarget as HTMLSelectElement).value);
        }}
        class={`select mt-1 min-h-11 w-full ${
          isActive
            ? "preset-tonal-primary ring-1 ring-primary-500/60"
            : "preset-tonal-surface"
        }`}
      >
        <option value="">Any custom field</option>
        {#each definitions as def (def.id)}
          <option value={def.slug}>{def.label}</option>
        {/each}
      </select>
    </label>

    {#if selectedDef}
      {#if selectedDef.field_type === "boolean"}
        <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-36">
          <span>{selectedDef.label}</span>
          <select
            aria-label={`Filter ${scopeLabel} by ${selectedDef.label}`}
            data-custom-field-filter-value={scope}
            value={filterValue}
            onchange={(event) =>
              onValueChange((event.currentTarget as HTMLSelectElement).value)}
            class={`select mt-1 min-h-11 w-full ${
              isActive
                ? "preset-tonal-primary ring-1 ring-primary-500/60"
                : "preset-tonal-surface"
            }`}
          >
            <option value="">Any</option>
            <option value="true">Yes</option>
            <option value="false">No</option>
          </select>
        </label>
      {:else if selectedDef.field_type === "select"}
        <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
          <span>{selectedDef.label}</span>
          <select
            aria-label={`Filter ${scopeLabel} by ${selectedDef.label}`}
            data-custom-field-filter-value={scope}
            value={filterValue}
            onchange={(event) =>
              onValueChange((event.currentTarget as HTMLSelectElement).value)}
            class={`select mt-1 min-h-11 w-full ${
              isActive
                ? "preset-tonal-primary ring-1 ring-primary-500/60"
                : "preset-tonal-surface"
            }`}
          >
            <option value="">Any option</option>
            {#each selectedDef.options as opt (opt)}
              <option value={opt}>{opt}</option>
            {/each}
          </select>
        </label>
      {:else if selectedDef.field_type === "number"}
        <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-36">
          <span>{selectedDef.label}</span>
          <input
            type="number"
            step="any"
            aria-label={`Filter ${scopeLabel} by ${selectedDef.label}`}
            data-custom-field-filter-value={scope}
            value={filterValue}
            oninput={(event) =>
              onValueChange((event.currentTarget as HTMLInputElement).value)}
            class="input mt-1 min-h-11 w-full rounded-lg px-2.5 text-xs preset-tonal-surface"
          />
        </label>
      {:else if selectedDef.field_type === "date"}
        <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-40">
          <span>{selectedDef.label}</span>
          <input
            type="date"
            aria-label={`Filter ${scopeLabel} by ${selectedDef.label}`}
            data-custom-field-filter-value={scope}
            value={filterValue}
            oninput={(event) =>
              onValueChange((event.currentTarget as HTMLInputElement).value)}
            class="input mt-1 min-h-11 w-full rounded-lg px-2.5 text-xs preset-tonal-surface"
          />
        </label>
      {:else}
        <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-48">
          <span>{selectedDef.label}</span>
          <input
            type="text"
            placeholder={`Match ${selectedDef.label.toLowerCase()}…`}
            aria-label={`Filter ${scopeLabel} by ${selectedDef.label}`}
            data-custom-field-filter-value={scope}
            value={filterValue}
            oninput={(event) =>
              onValueChange((event.currentTarget as HTMLInputElement).value)}
            class="input mt-1 min-h-11 w-full rounded-lg px-2.5 text-xs preset-tonal-surface"
          />
        </label>
      {/if}

      {#if isActive}
        <button
          type="button"
          data-custom-field-filter-clear={scope}
          aria-label={`Clear ${selectedDef.label} filter`}
          onclick={onClear}
          class="btn btn-xs btn-reflow min-h-11 preset-tonal-surface"
        >
          <X size={13} aria-hidden="true" />
          Clear
        </button>
      {/if}
    {/if}
  </div>
{/if}
