<script lang="ts">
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

	let buttonEl: HTMLButtonElement | undefined = $state();
	let previousError = '';

	$effect(() => {
		const currentError = error;
		const becameErrored = Boolean(currentError) && !previousError;
		previousError = currentError;
		if (
			becameErrored &&
			buttonEl &&
			typeof document !== 'undefined' &&
			document.activeElement === buttonEl &&
			typeof buttonEl.scrollIntoView === 'function'
		) {
			buttonEl.scrollIntoView({ block: 'nearest', behavior: 'instant' });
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
	data-pagination-footer
	use:discoverSentinel={{
		enabled: observeEnabled,
		loading,
		error,
		resetKey,
		onIntersect: onLoadMore
	}}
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
