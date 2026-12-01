<script module lang="ts">
	export function nextChipPressed(pressed: boolean): boolean {
		return !pressed;
	}
</script>

<script lang="ts">
	import { Check } from '@lucide/svelte';
	import type { Snippet } from 'svelte';
	import { fade, scale } from 'svelte/transition';

	let {
		pressed = $bindable(false),
		label = '',
		ariaLabel,
		activeClass = 'preset-filled-secondary-500',
		inactiveClass = 'preset-tonal-secondary',
		focusClass = 'focus-ring',
		class: className = 'badge badge-sm min-h-8 min-w-8 px-2.5',
		disabled = false,
		onToggle,
		children,
	}: {
		pressed?: boolean;
		label?: string;
		ariaLabel?: string;
		activeClass?: string;
		inactiveClass?: string;
		focusClass?: string;
		class?: string;
		disabled?: boolean;
		onToggle?: (nextPressed: boolean) => void;
		children?: Snippet;
	} = $props();

	function motionDuration(duration: number): number {
		if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return duration;
		return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : duration;
	}

	function handleClick() {
		if (disabled) return;
		const next = nextChipPressed(pressed);
		pressed = next;
		onToggle?.(next);
	}
</script>

<button
	type="button"
	{disabled}
	aria-label={ariaLabel}
	aria-pressed={pressed}
	data-pressed={pressed ? 'true' : 'false'}
	class={`chip-toggle inline-flex items-center gap-1 ${className} ${pressed ? `font-semibold ${activeClass}` : `font-normal ${inactiveClass}`} ${focusClass}`.trim()}
	onclick={handleClick}
>
	{#if pressed}<span
			in:scale={{ duration: motionDuration(150) }}
			out:fade={{ duration: motionDuration(90) }}
			class="inline-flex shrink-0"
			aria-hidden="true"><Check size={13} strokeWidth={2.5} aria-hidden="true" /></span
		>{/if}{#if children}{@render children()}{:else}<span class="text-reflow">{label}</span>{/if}
</button>

<style>
	.chip-toggle {
		max-width: 100%;
		height: auto;
		white-space: normal;
		line-height: 1.25;
		border: 1px solid var(--control-border, currentColor);
		transition:
			background-color 140ms ease,
			border-color 140ms ease,
			color 140ms ease,
			box-shadow 140ms ease;
	}

	.chip-toggle[data-pressed='true'] {
		border: 2px solid var(--control-border-strong, currentColor);
	}

	.chip-toggle:not(:disabled):focus-visible {
		position: relative;
		z-index: 1;
		outline: 2px solid var(--focus-ring-outer);
		outline-offset: 2px;
		box-shadow:
			0 0 0 2px var(--focus-ring-inner),
			0 0 0 4px var(--focus-ring-outer);
	}

	@media (prefers-reduced-motion: reduce) {
		.chip-toggle {
			transition: none;
		}
	}

	@media (forced-colors: active) {
		.chip-toggle {
			border: 1px solid ButtonText;
		}

		.chip-toggle[data-pressed='true'] {
			border: 2px solid Highlight;
		}

		.chip-toggle:not(:disabled):focus-visible {
			outline: 2px solid Highlight;
			outline-offset: 2px;
		}
	}
</style>
