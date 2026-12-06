<script lang="ts">
  import { page } from '$app/state';
  import { fly, scale } from 'svelte/transition';
  import { ArrowRight } from '@lucide/svelte';
  import bookwardMark from '#lib/assets/bookward-mark.svg';
  import { motionDuration } from '#lib/motion.js';
  import { isRestoreFenceMessage } from '#lib/restore-fence.js';

  const isRestoreFence = $derived(isRestoreFenceMessage(page.error?.message));
  const isServiceAuthMismatch = $derived(
    page.status === 503 && page.error?.code === 'service_auth_mismatch'
  );
  const GENERIC_413_MESSAGES = new Set([
    '',
    'payload too large',
    'request entity too large',
    'error: 413',
    'content-length exceeds limit'
  ]);
  const custom413Message = $derived.by(() => {
    if (page.status !== 413) return '';
    const raw = (page.error?.message ?? '').trim();
    return GENERIC_413_MESSAGES.has(raw.toLowerCase()) ? '' : raw;
  });
  const isOpml413 = $derived(page.status === 413 && /\bopml\b/i.test(custom413Message));
</script>

<svelte:head>
  <title>{page.status} — Bookward</title>
</svelte:head>

<a href="#main-content" class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500">Skip to content</a>
<main id="main-content" tabindex="-1" in:fly={{ y: 18, duration: motionDuration(320) }} class="mx-auto grid min-h-dvh max-w-xl content-center gap-6 px-6 py-12">
  <a href="/" class="flex min-w-0 flex-wrap items-center gap-3 text-xl font-semibold"><span in:scale={{ duration: motionDuration(180) }} class="grid size-11 shrink-0 overflow-hidden rounded-2xl shadow-lg shadow-primary-500/20"><img src={bookwardMark} alt="" width="128" height="128" class="size-full object-cover" aria-hidden="true" /></span><span class="text-reflow">Bookward</span></a>
  <div in:scale={{ duration: motionDuration(280) }} class="card preset-tonal-surface space-y-5 p-6 sm:p-10">
    <span in:fly={{ x: -8, duration: motionDuration(180) }} class="badge preset-tonal-warning">{page.status}</span>
    <h1 class="h2 text-reflow">{isRestoreFence ? 'Database recovery needed' : page.status === 503 ? 'A short intermission' : page.status === 404 ? 'Page not found' : page.status === 413 ? 'File too large' : 'Something went wrong'}</h1>
    <p class="text-reflow text-surface-700-300 leading-relaxed">{isRestoreFence ? page.error?.message : isServiceAuthMismatch ? 'Bookward is temporarily unavailable due to a server configuration mismatch. Please try again in a moment.' : page.status === 503 ? 'We couldn’t reach your book library. Please try again in a moment.' : page.status === 404 ? 'That page doesn’t exist or may have moved. Return to your Bookward home to continue browsing.' : page.status === 413 ? (custom413Message || 'Goodreads CSV exports must be 10 MB or smaller (up to 20,000 books). Choose a smaller CSV file and try again.') : page.error?.message ?? 'We couldn’t load this page.'}</p>
    <a class="btn btn-reflow preset-filled-primary-500 min-h-11" href={isRestoreFence ? '/?view=settings' : isOpml413 ? '/?view=sources' : page.status === 413 ? '/?view=settings' : '/'}>{isRestoreFence ? 'Open Settings recovery' : page.status === 404 ? 'Go to Bookward' : isOpml413 ? 'Back to Sources' : page.status === 413 ? 'Back to Settings' : 'Try again'}<ArrowRight size={16} /></a>
    {#if page.status === 503 && !isRestoreFence}<details class="min-w-0 text-sm text-surface-700-300"><summary class="text-reflow cursor-pointer py-2">Server administrator?</summary>{#if isServiceAuthMismatch}<p class="text-reflow pt-2 leading-relaxed">Verify that <code class="code-reflow font-mono">ENGINE_SERVICE_SECRET</code> on the web server matches <code class="code-reflow font-mono">AFTERWORD_SERVICE_SECRET</code> on the recommendation engine, then restart the updated container.</p>{:else}<p class="text-reflow pt-2">Check that the recommendation service is running and reachable from the web server.</p>{/if}</details>{/if}
  </div>
</main>
