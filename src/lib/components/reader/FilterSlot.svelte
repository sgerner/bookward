<script lang="ts">
  import type { Snippet } from "svelte";
  import { slide } from "svelte/transition";
  import { motionDuration } from "#lib/motion.js";

  let {
    show,
    id,
    class: className = "",
    children,
  }: { show: boolean; id?: string; class?: string; children: Snippet } = $props();
</script>

{#if show}
  <div
    {id}
    class={`min-w-0 ${className}`.trim()}
    transition:slide={{ duration: motionDuration(200) }}
  >
    {@render children()}
  </div>
{/if}
