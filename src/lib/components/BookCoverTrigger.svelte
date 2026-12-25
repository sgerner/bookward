<script lang="ts">
	import type { Snippet } from 'svelte';
	import { scale } from 'svelte/transition';
	import { BookOpen, Image } from '@lucide/svelte';
	import type { MouseEventHandler } from 'svelte/elements';
	import { motionDuration } from '#lib/motion.js';

	type Props = {
		title: string;
		score: number;
		hasCover?: boolean;
		expanded?: boolean;
		ariaControls?: string;
		id?: string;
		class?: string;
		onclick?: MouseEventHandler<HTMLButtonElement>;
		onEditCover?: MouseEventHandler<HTMLButtonElement>;
		editCoverExpanded?: boolean;
		editCoverControls?: string;
		children?: Snippet;
	};

	let {
		title,
		score,
		hasCover = false,
		expanded = false,
		ariaControls,
		id,
		class: className = 'aspect-[2/3] self-start',
		onclick,
		onEditCover,
		editCoverExpanded = false,
		editCoverControls,
		children,
	}: Props = $props();

	const fallbackId = $props.id();
	const baseId = $derived(id ?? fallbackId);
	const titleId = $derived(`${baseId}-title`);
	const actionId = $derived(`${baseId}-action`);
	const formattedScore = $derived(Number(score).toFixed(1));
</script>

<div
	class={`${hasCover ? 'pointer-events-none absolute inset-0 z-0' : 'hidden'} h-full w-full overflow-hidden rounded-[inherit] sm:pointer-events-auto sm:relative sm:inset-auto sm:z-auto sm:block sm:h-auto sm:rounded-none sm:rounded-tl-[inherit] sm:preset-tonal-surface sm:before:pointer-events-none sm:before:absolute sm:before:inset-0 sm:before:z-10 sm:before:bg-gradient-to-t sm:before:from-primary-950/30 sm:before:via-transparent sm:before:to-secondary-500/10 sm:before:content-[''] ${className}`.trim()}
>
	<span
		class="pointer-events-none absolute inset-0 hidden flex-col items-center justify-center gap-3 p-4 text-center text-surface-600-400 sm:flex"
		aria-hidden="true"
	>
		<BookOpen size={28} aria-hidden="true" />
		<span id={titleId} class="line-clamp-3 text-xs">{title}</span>
	</span>
	{#if children}
		{@render children()}
	{/if}
	<div
		class="pointer-events-none absolute inset-0 preset-filled-surface-50-950 opacity-[0.82] sm:hidden"
		aria-hidden="true"
	></div>
	<div
		class="pointer-events-none absolute inset-0 bg-gradient-to-br from-primary-500/10 via-transparent to-secondary-500/15 sm:hidden"
		aria-hidden="true"
	></div>
	<button
		type="button"
		class="focus-ring-inset hidden rounded-[inherit] text-left sm:absolute sm:inset-0 sm:z-20 sm:block"
		aria-labelledby={`${titleId} ${actionId}`}
		aria-expanded={expanded}
		aria-controls={ariaControls}
		{onclick}
	>
		<span id={actionId} class="sr-only">view details</span>
	</button>
	{#if onEditCover}
		<button
			type="button"
			data-book-cover-edit-trigger
			class="focus-ring-inset hidden min-h-9 min-w-9 items-center justify-center rounded-lg border border-surface-300-700/70 bg-surface-50/90 p-1.5 text-surface-900 shadow-sm backdrop-blur-xs transition hover:bg-surface-100 dark:bg-surface-950/85 dark:text-surface-50 dark:hover:bg-surface-900 sm:absolute sm:top-2 sm:right-2 sm:z-30 sm:inline-flex"
			aria-label={`Change cover for ${title}`}
			title={`Change cover for ${title}`}
			aria-expanded={editCoverExpanded}
			aria-controls={editCoverControls}
			onclick={onEditCover}
		>
			<Image size={15} aria-hidden="true" />
		</button>
	{/if}
	<span class="pointer-events-none absolute bottom-3 left-3 z-20 hidden sm:block">
		<span
			in:scale={{ duration: motionDuration(160) }}
			class="badge pointer-events-none preset-filled-primary-500"
			title="Relative ranking score, not a probability or star rating"
		>Rank {formattedScore}</span>
	</span>
</div>
