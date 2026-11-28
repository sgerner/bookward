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

	let {
		tabs,
		value = $bindable(),
		ariaLabel,
		ariaLabelledBy,
		idPrefix = 'tab',
		panelId,
		selectOnMove = true,
		activeClass = 'preset-filled-secondary-500',
		inactiveClass = 'preset-tonal-surface text-surface-700-300 hover:preset-tonal-secondary',
		class: className = 'flex min-w-0 w-full flex-wrap items-center gap-1 rounded-container preset-tonal-surface p-1 sm:w-auto',
		onSelect,
	}: {
		tabs: readonly SegmentedTabOption<Value>[];
		value: Value;
		ariaLabel?: string;
		ariaLabelledBy?: string;
		idPrefix?: string;
		panelId?: string;
		selectOnMove?: boolean;
		activeClass?: string;
		inactiveClass?: string;
		class?: string;
		onSelect?: (nextValue: Value) => void;
	} = $props();

	let root = $state<HTMLDivElement | null>(null);
	let focusedIndex = $state<number | null>(null);

	const selectedIndex = $derived(tabs.findIndex((entry) => entry.value === value));

	const activeIndex = $derived.by(() => {
		if (tabs.length === 0) return -1;
		if (focusedIndex !== null && focusedIndex >= 0 && focusedIndex < tabs.length) {
			return focusedIndex;
		}
		return selectedIndex >= 0 ? selectedIndex : 0;
	});

	$effect(() => {
		if (selectedIndex >= 0) {
			focusedIndex = selectedIndex;
		} else if (
			typeof document !== 'undefined' &&
			root &&
			(!document.activeElement || !root.contains(document.activeElement))
		) {
			focusedIndex = null;
		}
	});

	function motionDuration(duration: number): number {
		if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return duration;
		return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : duration;
	}

	function activateIndex(index: number) {
		const entry = tabs[index];
		if (!entry || entry.disabled) return;
		focusedIndex = index;
		value = entry.value;
		onSelect?.(entry.value);
	}
</script>

<div
	bind:this={root}
	role="tablist"
	aria-label={ariaLabel}
	aria-labelledby={ariaLabelledBy}
	class={`segmented-tablist ${className}`.trim()}
	use:rovingFocus={{
		columns: 1,
		selectedIndex,
		itemSelector: '[role="tab"]:not(:disabled)',
		onActiveIndexChange: (index) => {
			focusedIndex = index;
		},
		onMove: selectOnMove
			? (index) => {
					activateIndex(index);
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
			tabindex={activeIndex === index ? 0 : -1}
			data-selected={selected ? 'true' : 'false'}
			class={`segmented-tab text-reflow relative flex min-h-9 min-w-0 flex-1 items-center justify-center gap-1 rounded-base px-2 py-1.5 pb-2 text-center text-xs leading-tight sm:flex-none sm:px-3 ${selected ? `font-semibold ${activeClass}` : `font-normal ${inactiveClass}`}`}
			onclick={() => activateIndex(index)}
		>
			<span class="text-reflow">{tab.label}</span>{#if tab.count !== undefined}<span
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

	.segmented-tab:not(:disabled):focus-visible {
		position: relative;
		z-index: 1;
		outline: 2px solid var(--focus-ring-outer);
		outline-offset: 2px;
		box-shadow:
			0 0 0 2px var(--focus-ring-inner),
			0 0 0 4px var(--focus-ring-outer);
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
			border: 1px solid ButtonText;
		}

		.segmented-tab[data-selected='true'] {
			border: 2px solid Highlight;
		}

		.segmented-tab-bar {
			background-color: Highlight;
		}

		.segmented-tab:not(:disabled):focus-visible {
			outline: 2px solid Highlight;
			outline-offset: 2px;
		}
	}
</style>
