<script module lang="ts">
	export type SegmentedTabOption<Value extends string = string> = {
		value: Value;
		label: string;
		count?: number;
		disabled?: boolean;
		/** For tab sets where each tab has its own panel. */
		panelId?: string;
	};
</script>

<script lang="ts" generics="Value extends string = string">
	import { fromAction } from 'svelte/attachments';
	import { rovingFocus } from '#lib/actions/roving-focus.js';

	let {
		tabs,
		value = $bindable(),
		label,
		labelClass = 'sr-only',
		labelledBy,
		ariaLabelledBy,
		ariaLabel,
		describedBy,
		idPrefix = 'tab',
		panelId,
		selectOnMove = true,
		activeClass = 'preset-filled-secondary-500',
		inactiveClass = 'preset-tonal-surface text-surface-700-300 hover:preset-tonal-secondary',
		focusClass = 'focus-ring',
		variant = 'pill',
		class: className = 'flex min-w-0 flex-wrap items-center gap-2',
		onSelect,
	}: {
		tabs: readonly SegmentedTabOption<Value>[];
		value: Value;
		label?: string;
		labelClass?: string;
		labelledBy?: string;
		ariaLabelledBy?: string;
		ariaLabel?: string;
		describedBy?: string;
		idPrefix?: string;
		panelId?: string;
		selectOnMove?: boolean;
		activeClass?: string;
		inactiveClass?: string;
		focusClass?: string;
		variant?: 'pill' | 'underline';
		class?: string;
		onSelect?: (nextValue: Value) => void;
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
		tabs.flatMap((entry, index) => (entry.disabled ? [] : [index])),
	);
	const selectedIndex = $derived(tabs.findIndex((entry) => entry.value === value));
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

	function activateIndex(index: number) {
		const entry = tabs[index];
		if (!entry || entry.disabled) return;
		const enabledPos = enabledIndices.indexOf(index);
		if (enabledPos >= 0) {
			focusedEnabledPos = enabledPos;
		}
		value = entry.value;
		onSelect?.(entry.value);
	}
</script>

{#if !explicitLabelledBy && label}
	<span id={fallbackLabelId} class={labelClass}>{label}</span>
{/if}
<div
	bind:this={root}
	role="tablist"
	aria-label={resolvedAriaLabel}
	aria-labelledby={resolvedLabelledBy}
	aria-describedby={describedBy}
	class={`segmented-tablist ${className}`.trim()}
	{@attach fromAction(rovingFocus, () => ({
		columns: 1,
		selectedIndex: enabledSelectedPos,
		itemSelector: '[role="tab"]:not(:disabled)',
		onActiveIndexChange: (enabledPos) => {
			focusedEnabledPos = enabledPos;
		},
		onMove: selectOnMove
			? (enabledPos) => {
					const targetIndex = enabledIndices[enabledPos];
					if (targetIndex !== undefined) activateIndex(targetIndex);
				}
			: undefined,
	}))}
>
	{#each tabs as tab, index (tab.value)}
		{const selected = $derived(selectedIndex === index)}
		<button
			type="button"
			role="tab"
			id={`${idPrefix}-${tab.value}`}
			aria-controls={tab.panelId ?? panelId}
			aria-selected={selected}
			disabled={tab.disabled}
			tabindex={!tab.disabled && activeIndex === index ? 0 : -1}
			data-selected={selected ? 'true' : 'false'}
			data-variant={variant}
			class={`segmented-tab relative flex min-h-10 min-w-0 items-center justify-center gap-1.5 text-center text-sm leading-tight ${variant === 'pill' ? 'rounded-full px-4 py-2' : 'px-3 pt-2 pb-2.5'} ${selected ? `font-semibold ${activeClass}` : `font-normal ${inactiveClass}`} ${focusClass}`.trim()}
			onclick={() => activateIndex(index)}
		>
			<span>{tab.label}</span>{#if tab.count !== undefined}{' '}<span
					class="segmented-tab-count rounded-full px-1.5 py-0.5 text-xs leading-none tabular-nums">{tab.count}</span
				>{/if}
		</button>
	{/each}
</div>

<style>
	.segmented-tab {
		transition:
			background-color 160ms ease,
			border-color 160ms ease,
			color 160ms ease;
	}

	.segmented-tab[data-variant='pill'] {
		border: 1px solid transparent;
	}

	.segmented-tab[data-variant='underline'] {
		margin-bottom: -1px;
		border-bottom: 2px solid transparent;
	}

	.segmented-tab[data-variant='underline'][data-selected='true'] {
		border-bottom-color: var(--color-primary-500);
	}

	.segmented-tab-count {
		background-color: color-mix(in oklab, currentColor 16%, transparent);
		color: inherit;
	}

	@media (prefers-reduced-motion: reduce) {
		.segmented-tab {
			transition: none;
		}
	}

	@media (forced-colors: active) {
		.segmented-tablist {
			border: 1px solid ButtonText;
		}

		.segmented-tab {
			forced-color-adjust: none;
			border: 1px solid ButtonText;
			background-color: ButtonFace;
			color: ButtonText;
		}

		.segmented-tab[data-selected='true'] {
			border: 2px solid Highlight;
			background-color: Highlight;
			color: HighlightText;
		}

		.segmented-tab:disabled {
			border-color: GrayText;
			background-color: ButtonFace;
			color: GrayText;
			opacity: 1;
		}

	}
</style>
