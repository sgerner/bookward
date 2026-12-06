<script lang="ts">
	import { TriangleAlert } from '@lucide/svelte';
	import { fly } from 'svelte/transition';
	import { motionDuration } from '#lib/motion.js';

	let {
		id = 'mark-read-error',
		message = '',
		transitionDuration
	}: {
		id?: string;
		message?: string;
		transitionDuration?: number;
	} = $props();
</script>

{#if message}
	<div
		{id}
		in:fly={{ y: -8, duration: transitionDuration ?? motionDuration(180) }}
		class="mt-5 flex items-start gap-2 rounded-xl border border-error-500/30 preset-tonal-error p-3 text-sm"
		role="alert"
	>
		<TriangleAlert size={16} class="mt-0.5 shrink-0" aria-hidden="true" />
		<span>{message}</span>
	</div>
{/if}
