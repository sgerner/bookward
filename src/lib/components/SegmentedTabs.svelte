<script module lang="ts">
	export type SegmentedTabOption<Value extends string = string> = {
		value: Value;
		label: string;
		count?: number;
		disabled?: boolean;
	};
</script>

<script lang="ts" generics="Value extends string = string">
	import { fade, scale } from 'svelte/transition';
	import { rovingFocus } from '#lib/actions/roving-focus.js';
	import { motionDuration } from '#lib/motion.js';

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
		class: className = 'flex min-w-0 w-full flex-wrap items-center gap-1 rounded-container preset-tonal-surface p-1 sm:w-auto',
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
	use:rovingFocus={{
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
	}}
>
	{#each tabs as tab, index (tab.value)}
		{@const selected = selectedIndex === index}
		<button
			type="button"
			role="tab"
			id={`${idPrefix}-${tab.value}`}
			aria-controls={panelId}
			aria-selected={selected}
			disabled={tab.disabled}
			tabindex={!tab.disabled && activeIndex === index ? 0 : -1}
			data-selected={selected ? 'true' : 'false'}
			class={`segmented-tab text-reflow relative flex min-h-9 min-w-0 flex-1 items-center justify-center gap-1 rounded-base px-2 py-1.5 pb-2 text-center text-xs leading-tight sm:flex-none sm:px-3 ${selected ? `font-semibold ${activeClass}` : `font-normal ${inactiveClass}`} ${focusClass}`.trim()}
			onclick={() => activateIndex(index)}
		>
			<span class="text-reflow">{tab.label}</span>{#if tab.count !== undefined}{' '}<span
					class="segmented-tab-count ml-0.5 tabular-nums">{tab.count}</span
				>{/if}{#if selected}<span
					in:scale={{ duration: motionDuration(150) }}
					out:fade={{ duration: motionDuration(90) }}
					class="segmented-tab-bar"
					aria-hidden="true"
				></span>{/if}
		</button>
	{/each}
</div>

<style>
	.segmented-tablist {
		border: 1px solid var(--control-border, currentColor);
	}

	.segmented-tab {
		border: 1px solid var(--control-border, currentColor);
		transition:
			background-color 140ms ease,
			border-color 140ms ease,
			color 140ms ease,
			box-shadow 140ms ease;
	}

	.segmented-tab[data-selected='true'] {
		border: 2px solid var(--control-border-strong, currentColor);
	}

	.segmented-tab-count {
		color: inherit;
	}

	.segmented-tab-bar {
		position: absolute;
		right: 0.5rem;
		bottom: 0.1875rem;
		left: 0.5rem;
		height: 2px;
		border-radius: 9999px;
		background-color: currentColor;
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

		.segmented-tab-bar {
			forced-color-adjust: none;
			background-color: HighlightText;
		}
	}
</style>
