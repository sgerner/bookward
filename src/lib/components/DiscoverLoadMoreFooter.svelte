<script lang="ts">
	import { fromAction } from 'svelte/attachments';
	import { ArrowRight, RefreshCw } from '@lucide/svelte';
	import { discoverSentinel } from '#lib/actions/discover-sentinel.js';
	import InlineAlert from '#lib/components/InlineAlert.svelte';

	let {
		observeEnabled = true,
		loading = false,
		error = '',
		resetKey = undefined,
		onLoadMore
	}: {
		observeEnabled?: boolean;
		loading?: boolean;
		error?: string;
		resetKey?: string | number;
		onLoadMore: () => void;
	} = $props();

	let footerEl: HTMLDivElement | undefined = $state();
	let buttonEl: HTMLButtonElement | undefined = $state();
	let previousError = '';

	$effect(() => {
		const currentError = error;
		const becameErrored = Boolean(currentError) && !previousError;
		previousError = currentError;
		if (!becameErrored || typeof document === 'undefined') return;

		const active = document.activeElement;
		if (buttonEl && active === buttonEl && typeof buttonEl.scrollIntoView === 'function') {
			buttonEl.scrollIntoView({ block: 'nearest', behavior: 'instant' });
			return;
		}

		if (
			footerEl &&
			active instanceof HTMLElement &&
			active !== document.body &&
			active !== document.documentElement &&
			typeof footerEl.compareDocumentPosition === 'function' &&
			(footerEl.compareDocumentPosition(active) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0 &&
			!active.closest('dialog, [popover], [data-popover-root][data-popover-open="true"]') &&
			typeof window !== 'undefined' &&
			window.innerHeight > 0 &&
			typeof active.getBoundingClientRect === 'function' &&
			typeof active.scrollIntoView === 'function'
		) {
			const rect = active.getBoundingClientRect();
			if (
				rect.width > 0 &&
				rect.height > 0 &&
				(rect.top < 0 || rect.bottom > window.innerHeight)
			) {
				active.scrollIntoView({ block: 'nearest', behavior: 'instant' });
			}
		}
	});

	function handleClick(event: MouseEvent) {
		if (loading) {
			event.preventDefault();
			return;
		}
		onLoadMore();
	}
</script>

<div
	bind:this={footerEl}
	data-pagination-footer
	{@attach fromAction(discoverSentinel, () => ({
		enabled: observeEnabled,
		loading,
		error,
		resetKey,
		onIntersect: onLoadMore
	}))}
	class="col-span-full flex flex-col items-center gap-2 pt-1"
>
	<InlineAlert message={error} />
	<button
		bind:this={buttonEl}
		type="button"
		class="btn btn-sm btn-reflow preset-tonal-secondary"
		onclick={handleClick}
		aria-disabled={loading}
		aria-busy={loading}
	>
		{#if loading}
			<RefreshCw size={14} class="animate-spin" aria-hidden="true" />
		{:else if error}
			<RefreshCw size={14} aria-hidden="true" />
		{:else}
			<ArrowRight size={14} aria-hidden="true" />
		{/if}
		{error ? 'Try again' : 'Load more'}
	</button>
</div>
