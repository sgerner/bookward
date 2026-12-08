<script lang="ts">
	import { Eye, EyeOff } from '@lucide/svelte';
	import type { HTMLInputAttributes } from 'svelte/elements';

	type Props = {
		id?: string;
		name?: string;
		value?: string;
		autocomplete?: HTMLInputAttributes['autocomplete'];
		minlength?: number | null;
		maxlength?: number | null;
		required?: boolean;
		disabled?: boolean;
		placeholder?: string;
		class?: string;
		inputClass?: string;
		toggleLabel?: string;
		'aria-describedby'?: string;
		'aria-invalid'?: 'true';
	};

	let {
		id,
		name,
		value = $bindable(),
		autocomplete,
		minlength,
		maxlength,
		required = false,
		disabled = false,
		placeholder,
		class: wrapperClass = '',
		inputClass = 'input min-w-0 w-full',
		toggleLabel = 'password',
		'aria-describedby': ariaDescribedBy,
		'aria-invalid': ariaInvalid
	}: Props = $props();

	let visible = $state(false);
	const cleanLabel = $derived(toggleLabel.trim() || 'password');
	const buttonLabel = $derived(visible ? `Hide ${cleanLabel}` : `Show ${cleanLabel}`);
</script>

<div class="relative flex min-w-0 items-center {wrapperClass}">
	<input
		{id}
		{name}
		bind:value
		type={visible ? 'text' : 'password'}
		{autocomplete}
		{minlength}
		{maxlength}
		{required}
		{disabled}
		{placeholder}
		aria-describedby={ariaDescribedBy}
		aria-invalid={ariaInvalid}
		class="{inputClass} pr-12"
	/>
	<button
		type="button"
		class="absolute right-1 inline-flex size-10 items-center justify-center rounded-lg text-surface-700-300 transition-colors hover:bg-surface-200-800/70 hover:text-surface-950-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:pointer-events-none disabled:opacity-50"
		aria-label={buttonLabel}
		aria-pressed={visible}
		{disabled}
		onclick={() => {
			visible = !visible;
		}}
	>
		{#if visible}
			<EyeOff size={18} aria-hidden="true" />
		{:else}
			<Eye size={18} aria-hidden="true" />
		{/if}
	</button>
</div>
