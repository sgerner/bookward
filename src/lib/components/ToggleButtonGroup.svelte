<script module lang="ts">
	export type ToggleButtonOption<Value = string | number | boolean> = {
		value: Value;
		label: string;
		ariaLabel?: string;
		describedBy?: string;
		disabled?: boolean;
		class?: string;
	};
</script>

<script lang="ts" generics="Value extends string | number | boolean = string | number | boolean">
	import { fromAction } from 'svelte/attachments';
	import { rovingFocus } from '#lib/actions/roving-focus.js';
	import ChipToggle from './ChipToggle.svelte';

	let {
		options,
		value = $bindable(),
		label,
		labelClass = 'sr-only',
		labelledBy,
		ariaLabelledBy,
		ariaLabel,
		describedBy,
		columns = 1,
		selectOnMove = false,
		clearable = false,
		activeClass = 'preset-filled-secondary-500',
		inactiveClass = 'preset-tonal-surface',
		focusClass = 'focus-ring',
		buttonClass = 'btn btn-sm btn-reflow min-h-10 min-w-0',
		class: className = 'flex flex-wrap gap-2',
		disabled = false,
		ariaDisabled = false,
		onSelect,
		onClear,
	}: {
		options: readonly ToggleButtonOption<Value>[];
		value: Value;
		label?: string;
		labelClass?: string;
		labelledBy?: string;
		ariaLabelledBy?: string;
		ariaLabel?: string;
		describedBy?: string;
		columns?: number;
		selectOnMove?: boolean;
		clearable?: boolean;
		activeClass?: string;
		inactiveClass?: string;
		focusClass?: string;
		buttonClass?: string;
		class?: string;
		disabled?: boolean;
		ariaDisabled?: boolean;
		onSelect?: (nextValue: Value) => void;
		onClear?: () => void;
	} = $props();

	const fallbackLabelId = $props.id();
	const explicitLabelledBy = $derived(labelledBy ?? ariaLabelledBy);
	const resolvedLabelledBy = $derived(
		explicitLabelledBy ?? (label ? fallbackLabelId : undefined),
	);
	const resolvedAriaLabel = $derived(resolvedLabelledBy ? undefined : ariaLabel);

	let root = $state<HTMLDivElement | null>(null);
	let focusedEnabledPos = $state<number | null>(null);

	const enabledIndices = $derived(
		options.flatMap((option, index) => (disabled || option.disabled ? [] : [index])),
	);
	const selectedIndex = $derived(options.findIndex((option) => option.value === value));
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
	const activeOptionIndex = $derived(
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

	function activateOptionIndex(index: number) {
		const option = options[index];
		if (!option || disabled || ariaDisabled || option.disabled) return;
		const enabledPos = enabledIndices.indexOf(index);
		if (enabledPos >= 0) {
			focusedEnabledPos = enabledPos;
		}
		if (clearable && value === option.value) {
			onClear?.();
			return;
		}
		value = option.value;
		onSelect?.(option.value);
	}
</script>

{#if !explicitLabelledBy && label}
	<span id={fallbackLabelId} class={labelClass}>{label}</span>
{/if}
<div
	bind:this={root}
	role="group"
	aria-label={resolvedAriaLabel}
	aria-labelledby={resolvedLabelledBy}
	aria-describedby={describedBy}
	class={className}
	{@attach fromAction(rovingFocus, () => ({
		columns,
		selectedIndex: enabledSelectedPos,
		itemSelector: 'button[aria-pressed]:not(:disabled)',
		onActiveIndexChange: (enabledPos) => {
			focusedEnabledPos = enabledPos;
		},
		onMove: selectOnMove
			? (enabledPos) => {
					const targetIndex = enabledIndices[enabledPos];
					if (targetIndex !== undefined) activateOptionIndex(targetIndex);
				}
			: undefined,
		onClear: clearable ? () => onClear?.() : undefined,
	}))}
>
	{#each options as option, index (option.value)}
		{const pressed = $derived(value === option.value)}
		{const isDisabled = $derived(disabled || Boolean(option.disabled))}
		<ChipToggle
			{pressed}
			disabled={isDisabled}
			ariaDisabled={ariaDisabled && !isDisabled}
			tabIndex={!isDisabled && activeOptionIndex === index ? 0 : -1}
			label={option.label}
			ariaLabel={option.ariaLabel}
			ariaDescribedBy={option.describedBy}
			{activeClass}
			{inactiveClass}
			{focusClass}
			class={`${buttonClass} ${option.class ?? ''}`.trim()}
			onToggle={() => activateOptionIndex(index)}
		/>
	{/each}
</div>
