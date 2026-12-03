<script lang="ts">
  import { page } from '$app/state';
  import { fly, scale } from 'svelte/transition';
  import { ArrowRight } from '@lucide/svelte';
  import bookwardMark from '#lib/assets/bookward-mark.svg';
  import { motionDuration } from '#lib/motion.js';
  import { isRestoreFenceMessage } from '#lib/restore-fence.js';

  const DEFAULT_UNAVAILABLE_MESSAGE = "Bookward's recommendation engine is unavailable.";
  const isRestoreFence = $derived(isRestoreFenceMessage(page.error?.message));
  const isServiceAuthMismatch = $derived(
    page.status === 503 && page.error?.code === 'service_auth_mismatch'
  );

  const errorMessage = $derived.by(() => {
    if (isRestoreFence) {
      return page.error?.message ?? '';
    }
    if (isServiceAuthMismatch) {
      return 'Bookward is temporarily unavailable due to a server configuration mismatch. Please try again in a moment.';
    }
    const upstream = page.error?.message?.trim();
    if (page.status === 503) {
      return upstream && upstream !== DEFAULT_UNAVAILABLE_MESSAGE
        ? upstream
        : 'We couldn’t reach your book library. Please try again in a moment.';
    }
    if (page.status === 404) {
      return 'That page doesn’t exist or may have moved. Return to your Bookward home to continue browsing.';
    }
    if (page.status === 413) {
      return 'Goodreads CSV exports must be 10 MB or smaller (up to 20,000 books). Choose a smaller CSV file and try again.';
    }
    return upstream || 'We couldn’t load this page.';
  });
</script>

<svelte:head>
  <title>{page.status} — Bookward</title>
</svelte:head>

<a href="#main-content" class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500">Skip to content</a>
<main id="main-content" tabindex="-1" in:fly={{ y: 18, duration: motionDuration(320) }} class="mx-auto grid min-h-dvh max-w-xl content-center gap-6 px-6 py-12">
  <a href="/" class="flex items-center gap-3 text-xl font-semibold"><span in:scale={{ duration: motionDuration(180) }} class="grid size-11 overflow-hidden rounded-2xl shadow-lg shadow-primary-500/20"><img src={bookwardMark} alt="" width="128" height="128" class="size-full object-cover" aria-hidden="true" /></span>Bookward</a>
  <div in:scale={{ duration: motionDuration(280) }} class="card preset-tonal-surface space-y-5 p-6 sm:p-10">
    <span in:fly={{ x: -8, duration: motionDuration(180) }} class="badge preset-tonal-warning">{page.status}</span>
    <h1 class="h2">{isRestoreFence ? 'Database recovery needed' : page.status === 503 ? 'A short intermission' : page.status === 404 ? 'Page not found' : page.status === 413 ? 'File too large' : 'Something went wrong'}</h1>
    <p class="text-surface-700-300 leading-relaxed">{errorMessage}</p>
    <div class="flex flex-wrap gap-3">
      <a class="btn btn-reflow preset-filled-primary-500 min-h-11" href={isRestoreFence || page.status === 413 ? '/?view=settings' : '/'}>{isRestoreFence ? 'Open Settings recovery' : page.status === 404 ? 'Go to Bookward' : page.status === 413 ? 'Back to Settings' : 'Try again'}<ArrowRight size={16} /></a>
      {#if page.status >= 500 && !isRestoreFence && !isServiceAuthMismatch}
        <a class="btn btn-reflow preset-tonal-surface min-h-11" href="/?view=settings">Open Settings</a>
      {/if}
    </div>
    {#if page.status === 503 && !isRestoreFence}<details class="text-sm text-surface-700-300"><summary class="cursor-pointer py-2">Server administrator?</summary>{#if isServiceAuthMismatch}<p class="pt-2 leading-relaxed">Verify that <code class="break-words font-mono">ENGINE_SERVICE_SECRET</code> on the web server matches <code class="break-words font-mono">AFTERWORD_SERVICE_SECRET</code> on the recommendation engine, then restart the updated container.</p>{:else}<p class="pt-2">Check that the recommendation service is running and reachable from the web server.</p>{/if}</details>{/if}
  </div>
</main>
