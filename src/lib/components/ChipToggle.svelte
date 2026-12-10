<script module lang="ts">
	export function nextChipPressed(pressed: boolean): boolean {
		return !pressed;
	}
</script>

<script lang="ts">
	import { Check } from '@lucide/svelte';
	import type { Snippet } from 'svelte';
	import { fade, scale } from 'svelte/transition';
	import { motionDuration } from '#lib/motion.js';

	let {
		pressed = $bindable(false),
		label = '',
		ariaLabel,
		ariaLabelledBy,
		ariaDescribedBy,
		tabIndex,
		activeClass = 'preset-filled-secondary-500',
		inactiveClass = 'preset-tonal-secondary',
		focusClass = 'focus-ring',
		class: className = 'badge badge-sm min-h-8 min-w-8 px-2.5',
		disabled = false,
		ariaDisabled = false,
		onToggle,
		children,
	}: {
		pressed?: boolean;
		label?: string;
		ariaLabel?: string;
		ariaLabelledBy?: string;
		ariaDescribedBy?: string;
		tabIndex?: 0 | -1;
		activeClass?: string;
		inactiveClass?: string;
		focusClass?: string;
		class?: string;
		disabled?: boolean;
		ariaDisabled?: boolean;
		onToggle?: (nextPressed: boolean) => void;
		children?: Snippet;
	} = $props();

	function handleClick() {
		if (disabled || ariaDisabled) return;
		const next = nextChipPressed(pressed);
		if (onToggle) {
			onToggle(next);
			return;
		}
		pressed = next;
	}
</script>

<button
	type="button"
	{disabled}
	aria-disabled={ariaDisabled || undefined}
	tabindex={tabIndex}
	aria-label={ariaLabel}
	aria-labelledby={ariaLabelledBy}
	aria-describedby={ariaDescribedBy}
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

	@media (forced-colors: active) {
		.chip-toggle {
			forced-color-adjust: none;
			border: 1px solid ButtonText;
			background-color: ButtonFace;
			color: ButtonText;
		}

		.chip-toggle[data-pressed='true'] {
			border: 2px solid Highlight;
			background-color: Highlight;
			color: HighlightText;
		}

		.chip-toggle:disabled {
			border-color: GrayText;
			background-color: ButtonFace;
			color: GrayText;
			opacity: 1;
		}
	}
</style>
