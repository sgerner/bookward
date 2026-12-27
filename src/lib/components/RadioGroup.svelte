<script module lang="ts">
	export type RadioItemState = {
		checked: boolean;
		tabIndex: 0 | -1;
		select: () => void;
	};

	export type RadioOption<Value = string | number | boolean> = {
		value: Value;
		label: string;
		ariaLabel?: string;
		description?: string;
		disabled?: boolean;
		class?: string;
	};
</script>

<script lang="ts" generics="Item">
	import { fromAction } from 'svelte/attachments';
	import { Check } from '@lucide/svelte';
	import type { Snippet } from 'svelte';
	import { fade, scale } from 'svelte/transition';
	import { rovingFocus } from '#lib/actions/roving-focus.js';
	import { motionDuration } from '#lib/motion.js';

	function defaultGetValue(entry: Item): string | number | boolean {
		if (entry && typeof entry === 'object' && 'value' in entry) {
			return (entry as unknown as RadioOption).value;
		}
		return entry as unknown as string | number | boolean;
	}

	function defaultGetLabel(entry: Item): string {
		if (entry && typeof entry === 'object' && 'label' in entry) {
			return String((entry as unknown as RadioOption).label);
		}
		return String(entry);
	}

	function defaultIsDisabled(entry: Item): boolean {
		if (entry && typeof entry === 'object' && 'disabled' in entry) {
			return Boolean((entry as unknown as RadioOption).disabled);
		}
		return false;
	}

	let {
		items,
		value = $bindable<string | number | boolean | null>(null),
		getValue = defaultGetValue,
		getLabel = defaultGetLabel,
		isItemDisabled = defaultIsDisabled,
		labelledBy,
		label,
		labelClass = 'sr-only',
		describedBy,
		busy,
		disabled = false,
		ariaDisabled = false,
		columns = 1,
		selectOnMove = false,
		clearable = false,
		clearOnReselect,
		activeClass = 'preset-filled-secondary-500',
		inactiveClass = 'preset-tonal-surface',
		focusClass = 'focus-ring',
		buttonClass = 'btn btn-sm btn-reflow min-h-10 min-w-0',
		class: className = '',
		onSelect,
		onClear,
		item: renderItem,
	}: {
		items: readonly Item[];
		value?: string | number | boolean | null;
		getValue?: (entry: Item) => string | number | boolean;
		getLabel?: (entry: Item) => string;
		isItemDisabled?: (entry: Item) => boolean;
		labelledBy?: string;
		label?: string;
		labelClass?: string;
		describedBy?: string;
		busy?: boolean;
		disabled?: boolean;
		ariaDisabled?: boolean;
		columns?: number;
		selectOnMove?: boolean;
		clearable?: boolean;
		clearOnReselect?: boolean;
		activeClass?: string;
		inactiveClass?: string;
		focusClass?: string;
		buttonClass?: string;
		class?: string;
		onSelect?: (entry: Item) => void;
		onClear?: () => void;
		item?: Snippet<[Item, RadioItemState, number]>;
	} = $props();

	const fallbackLabelId = $props.id();
	const resolvedLabelledBy = $derived(labelledBy ?? (label ? fallbackLabelId : undefined));

	let root = $state<HTMLDivElement | null>(null);
	let focusedEnabledPos = $state<number | null>(null);
	const resolvedClearOnReselect = $derived(clearOnReselect ?? clearable);

	const enabledIndices = $derived(
		items.flatMap((entry, index) => (disabled || isItemDisabled(entry) ? [] : [index])),
	);

	const selectedIndex = $derived(
		value === null || value === undefined
			? -1
			: items.findIndex((entry) => getValue(entry) === value),
	);

	const enabledSelectedPos = $derived(
		selectedIndex >= 0 ? enabledIndices.indexOf(selectedIndex) : -1,
	);

	const activeEnabledPos = $derived.by(() => {
		if (enabledIndices.length === 0) return -1;
		if (
			focusedEnabledPos !== null &&
			focusedEnabledPos >= 0 &&
			focusedEnabledPos < enabledIndices.length
		) {
			return focusedEnabledPos;
		}
		return enabledSelectedPos >= 0 ? enabledSelectedPos : 0;
	});

	const activeIndex = $derived(
		activeEnabledPos >= 0 ? (enabledIndices[activeEnabledPos] ?? -1) : -1,
	);

	$effect(() => {
		if (enabledSelectedPos >= 0) {
			focusedEnabledPos = enabledSelectedPos;
		} else if (
			typeof document !== 'undefined' &&
			root &&
			(!document.activeElement || !root.contains(document.activeElement))
		) {
			focusedEnabledPos = null;
		}
	});

	export function focusFirst() {
		focusedEnabledPos = 0;
		if (!root) return;
		const radios = Array.from(root.querySelectorAll<HTMLElement>('[role="radio"]:not(:disabled)'));
		for (let index = 0; index < radios.length; index += 1) {
			radios[index].setAttribute('tabindex', index === 0 ? '0' : '-1');
		}
		radios[0]?.focus();
	}

	function activateIndex(index: number) {
		const entry = items[index];
		if (entry === undefined || disabled || ariaDisabled || isItemDisabled(entry)) return;
		const enabledPos = enabledIndices.indexOf(index);
		if (enabledPos >= 0) {
			focusedEnabledPos = enabledPos;
		}
		if (resolvedClearOnReselect && selectedIndex === index) {
			value = null;
			onClear?.();
		} else {
			value = getValue(entry);
			onSelect?.(entry);
		}
	}

	function clearSelection() {
		if (disabled || ariaDisabled) return;
		value = null;
		onClear?.();
	}

	function optionAriaLabel(entry: Item): string | undefined {
		if (entry && typeof entry === 'object' && 'ariaLabel' in entry) {
			return (entry as unknown as RadioOption).ariaLabel;
		}
		return undefined;
	}

	function optionTitle(entry: Item): string | undefined {
		if (entry && typeof entry === 'object' && 'description' in entry) {
			return (entry as unknown as RadioOption).description;
		}
		return undefined;
	}

	function optionClass(entry: Item): string {
		if (entry && typeof entry === 'object' && 'class' in entry) {
			return (entry as unknown as RadioOption).class ?? '';
		}
		return '';
	}
</script>

{#if !labelledBy && label}
	<span id={fallbackLabelId} class={labelClass}>{label}</span>
{/if}
<div
	bind:this={root}
	role="radiogroup"
	aria-labelledby={resolvedLabelledBy}
	aria-describedby={describedBy}
	aria-busy={busy}
	aria-disabled={ariaDisabled || undefined}
	class={className}
	{@attach fromAction(rovingFocus, () => ({
		columns,
		selectedIndex: enabledSelectedPos,
		onActiveIndexChange: (enabledPos) => {
			focusedEnabledPos = enabledPos;
		},
		onMove: selectOnMove
			? (enabledPos) => {
					const targetIndex = enabledIndices[enabledPos];
					if (targetIndex !== undefined) activateIndex(targetIndex);
				}
			: undefined,
		onClear: clearable
			? clearSelection
			: undefined,
	}))}
>
	{#each items as entry, index (getValue(entry))}
		{const checked = $derived(selectedIndex === index)}
		{const itemDisabled = $derived(disabled || isItemDisabled(entry))}
		{const itemTabIndex: 0 | -1 = $derived(!itemDisabled && activeIndex === index ? 0 : -1)}
		{#if renderItem}
			{@render renderItem(
				entry,
				{
					checked,
					tabIndex: itemTabIndex,
					select: () => activateIndex(index),
				},
				index,
			)}
		{:else}
			<button
				type="button"
				role="radio"
				disabled={itemDisabled}
				aria-disabled={ariaDisabled || undefined}
				aria-label={optionAriaLabel(entry)}
				aria-checked={checked}
				tabindex={itemTabIndex}
				title={optionTitle(entry)}
				data-active={checked ? 'true' : 'false'}
				class={`radio-group-option inline-flex items-center gap-1.5 ${buttonClass} ${checked ? `font-semibold ${activeClass}` : `font-normal ${inactiveClass}`} ${focusClass} ${optionClass(entry)}`.trim()}
				onclick={() => activateIndex(index)}
			>
				{#if checked}<span
						in:scale={{ duration: motionDuration(150) }}
						out:fade={{ duration: motionDuration(90) }}
						class="inline-flex shrink-0"
						aria-hidden="true"><Check size={14} strokeWidth={2.4} aria-hidden="true" /></span
					>{/if}<span class="text-reflow">{getLabel(entry)}</span>
			</button>
		{/if}
	{/each}
</div>

<style>
	.radio-group-option {
		border: 1px solid var(--control-border, currentColor);
		transition:
			background-color 140ms ease,
			border-color 140ms ease,
			color 140ms ease,
			box-shadow 140ms ease;
	}

	.radio-group-option[data-active='true'] {
		border: 2px solid var(--control-border-strong, currentColor);
	}

	@media (forced-colors: active) {
		.radio-group-option {
			forced-color-adjust: none;
			border: 1px solid ButtonText;
			background-color: ButtonFace;
			color: ButtonText;
		}

		.radio-group-option[data-active='true'] {
			border: 2px solid Highlight;
			background-color: Highlight;
			color: HighlightText;
		}

		.radio-group-option:disabled {
			border-color: GrayText;
			background-color: ButtonFace;
			color: GrayText;
			opacity: 1;
		}
	}
</style>
