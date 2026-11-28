<script module lang="ts">
	export type ToggleButtonOption<Value = string | number | boolean> = {
		value: Value;
		label: string;
		ariaLabel?: string;
		disabled?: boolean;
		class?: string;
	};
</script>

<script lang="ts" generics="Value extends string | number | boolean = string | number | boolean">
	import { Check } from '@lucide/svelte';
	import { fade, scale } from 'svelte/transition';

	let {
		options,
		value = $bindable(),
		ariaLabel,
		ariaLabelledBy,
		activeClass = 'preset-filled-primary-500',
		inactiveClass = 'preset-tonal-surface',
		buttonClass = 'btn btn-sm btn-reflow min-h-10',
		class: className = 'flex flex-wrap gap-2',
		disabled = false,
		onSelect,
	}: {
		options: readonly ToggleButtonOption<Value>[];
		value: Value;
		ariaLabel?: string;
		ariaLabelledBy?: string;
		activeClass?: string;
		inactiveClass?: string;
		buttonClass?: string;
		class?: string;
		disabled?: boolean;
		onSelect?: (nextValue: Value) => void;
	} = $props();

	function motionDuration(duration: number): number {
		if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return duration;
		return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : duration;
	}

	function selectOption(option: ToggleButtonOption<Value>) {
		if (disabled || option.disabled) return;
		value = option.value;
		onSelect?.(option.value);
	}
</script>

<div role="group" aria-label={ariaLabel} aria-labelledby={ariaLabelledBy} class={className}>
	{#each options as option (option.value)}
		{@const pressed = value === option.value}
		{@const isDisabled = disabled || Boolean(option.disabled)}
		<button
			type="button"
			disabled={isDisabled}
			aria-label={option.ariaLabel}
			aria-pressed={pressed}
			data-pressed={pressed ? 'true' : 'false'}
			class={`toggle-group-btn ${buttonClass} ${pressed ? `font-semibold ${activeClass}` : `font-normal ${inactiveClass}`} ${option.class ?? ''}`.trim()}
			onclick={() => selectOption(option)}
		>{#if pressed}<span
					in:scale={{ duration: motionDuration(150) }}
					out:fade={{ duration: motionDuration(90) }}
					class="inline-flex shrink-0"
					aria-hidden="true"><Check size={14} strokeWidth={2.4} aria-hidden="true" /></span
				>{/if}<span class="text-reflow">{option.label}</span></button
		>
	{/each}
</div>

<style>
	.toggle-group-btn {
		min-width: 0;
		border: 1px solid var(--control-border, currentColor);
		transition:
			background-color 140ms ease,
			border-color 140ms ease,
			color 140ms ease,
			box-shadow 140ms ease;
	}

	.toggle-group-btn[data-pressed='true'] {
		border: 2px solid var(--control-border-strong, currentColor);
	}

	.toggle-group-btn:not(:disabled):focus-visible {
		position: relative;
		z-index: 1;
		outline: 2px solid var(--focus-ring-outer);
		outline-offset: 2px;
		box-shadow:
			0 0 0 2px var(--focus-ring-inner),
			0 0 0 4px var(--focus-ring-outer);
	}

	.toggle-group-btn[data-pressed='true']:not(:disabled):focus-visible {
		box-shadow:
			0 0 0 2px var(--focus-ring-swatch-inner),
			0 0 0 4px var(--focus-ring-outer);
	}

	@media (prefers-reduced-motion: reduce) {
		.toggle-group-btn {
			transition: none;
		}
	}

	@media (forced-colors: active) {
		.toggle-group-btn {
			border: 1px solid ButtonText;
		}

		.toggle-group-btn[data-pressed='true'] {
			border: 2px solid Highlight;
		}

		.toggle-group-btn:not(:disabled):focus-visible {
			outline: 2px solid Highlight;
			outline-offset: 2px;
		}
	}
</style>
