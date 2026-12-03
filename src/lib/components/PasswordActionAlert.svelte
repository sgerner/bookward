<script lang="ts">
	import InlineAlert from '#lib/components/InlineAlert.svelte';
	import {
		resolvePasswordActionAlert,
		type PasswordActionFeedback
	} from '#lib/lockout-ui.js';

	let {
		form,
		formId,
		class: className = ''
	}: {
		form: PasswordActionFeedback | null | undefined;
		formId: string;
		class?: string;
	} = $props();

	const alert = $derived(resolvePasswordActionAlert(form, formId));
</script>

{#if alert}
	{#if alert.rateLimited}
		<InlineAlert tone="warning" size="md" class={className}>
			<p class="font-medium">{alert.message}</p>
			<p class="mt-1 text-xs opacity-90">
				An administrator can also unlock this account in Manage accounts or with <code class="rounded bg-surface-950/10 px-1 py-0.5 font-mono">auth_admin unlock</code>.
			</p>
		</InlineAlert>
	{:else}
		<InlineAlert tone="error" size="md" class={className} message={alert.message} />
	{/if}
{/if}
