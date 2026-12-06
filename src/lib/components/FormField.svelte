<script lang="ts">
	import type { Snippet } from 'svelte';

	export type FormFieldControlAttrs = {
		id: string;
		'aria-describedby'?: string;
		'aria-invalid'?: 'true';
	};

	type Props = {
		id: string;
		label?: string | null;
		srLabel?: string | null;
		labelMeta?: string | null;
		hint?: string | null;
		error?: string | null;
		errorRole?: 'alert' | 'status' | null;
		invalid?: boolean;
		describedBy?: string | Array<string | null | undefined | false> | null;
		class?: string;
		labelClass?: string;
		labelMetaClass?: string;
		hintClass?: string;
		errorClass?: string;
		children: Snippet<[FormFieldControlAttrs]>;
	};

	let {
		id,
		label = null,
		srLabel = null,
		labelMeta = null,
		hint = null,
		error = null,
		errorRole = null,
		invalid = false,
		describedBy = null,
		class: className = 'grid gap-2',
		labelClass = 'block text-sm font-medium text-surface-800-200',
		labelMetaClass = 'text-xs text-surface-600-400',
		hintClass = 'text-xs leading-5 text-surface-700-300',
		errorClass = 'text-xs font-medium leading-5 text-error-600-400',
		children
	}: Props = $props();

	const cleanLabel = $derived(typeof label === 'string' && label.trim() ? label.trim() : '');
	const cleanLabelMeta = $derived(
		typeof labelMeta === 'string' && labelMeta.trim() ? labelMeta.trim() : ''
	);
	const cleanHint = $derived(typeof hint === 'string' && hint.trim() ? hint.trim() : '');
	const cleanError = $derived(typeof error === 'string' && error.trim() ? error.trim() : '');
	const resolvedErrorRole = $derived(
		errorRole === 'alert' || errorRole === 'status' ? errorRole : undefined
	);
	const isInvalid = $derived(Boolean(cleanError || invalid));
	const hintId = $derived(`${id}-hint`);
	const errorId = $derived(`${id}-error`);

	const describedByAttr = $derived.by(() => {
		const extra = Array.isArray(describedBy)
			? describedBy
			: typeof describedBy === 'string'
				? describedBy.split(/\s+/)
				: [];
		const tokens: string[] = [];
		if (cleanError) tokens.push(errorId);
		if (cleanHint && cleanHint.toLowerCase() !== cleanError.toLowerCase()) tokens.push(hintId);
		for (const item of extra) {
			if (typeof item !== 'string') continue;
			for (const token of item.trim().split(/\s+/)) {
				if (token && !tokens.includes(token)) tokens.push(token);
			}
		}
		return tokens.length > 0 ? tokens.join(' ') : undefined;
	});

	const controlAttrs = $derived<FormFieldControlAttrs>({
		id,
		...(describedByAttr ? { 'aria-describedby': describedByAttr } : {}),
		...(isInvalid ? { 'aria-invalid': 'true' as const } : {})
	});
</script>

<div class={className}>
	{#if cleanLabel && cleanLabelMeta}
		<div class="flex items-baseline justify-between gap-3">
			<label for={id} class={labelClass}
				>{cleanLabel}{#if srLabel && srLabel.trim()}<span class="sr-only">{` ${srLabel.trim()}`}</span>{/if}</label
			>
			<span class={labelMetaClass}>{cleanLabelMeta}</span>
		</div>
	{:else if cleanLabel}
		<label for={id} class={labelClass}
			>{cleanLabel}{#if srLabel && srLabel.trim()}<span class="sr-only">{` ${srLabel.trim()}`}</span>{/if}</label
		>
	{/if}
	{@render children(controlAttrs)}
	{#if cleanHint}
		<p id={hintId} class={hintClass}>{cleanHint}</p>
	{/if}
	{#if cleanError}
		<p id={errorId} class={errorClass} role={resolvedErrorRole}>{cleanError}</p>
	{/if}
</div>

<style>
	div :global([aria-invalid='true']),
	div :global(.input:has(.input-ghost[aria-invalid='true'])) {
		--tw-ring-color: var(--color-error-500);
		border-color: var(--color-error-500);
	}
</style>
