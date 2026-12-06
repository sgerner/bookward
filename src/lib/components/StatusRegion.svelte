<script lang="ts">
	import {
		LIVE_STATUS_DEBOUNCE_MS,
		liveStatus,
	} from '#lib/live-status.js';

	let {
		message = '',
		role = 'status',
		immediate = false,
		announceOnMount = false,
		debounceMs = LIVE_STATUS_DEBOUNCE_MS,
		contextKey = undefined,
		paused = false,
		class: className = 'sr-only',
	}: {
		message?: string | null;
		role?: 'status' | 'alert';
		immediate?: boolean;
		announceOnMount?: boolean;
		debounceMs?: number;
		contextKey?: string;
		paused?: boolean;
		class?: string;
	} = $props();

	const ariaLive = $derived(role === 'alert' ? 'assertive' : 'polite');
</script>

<div
	class={className}
	{role}
	aria-live={ariaLive}
	aria-atomic="true"
	use:liveStatus={{
		message,
		immediate,
		announceOnMount,
		debounceMs,
		contextKey,
		paused,
	}}
></div>
