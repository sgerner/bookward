<script lang="ts">
	import { fromAction } from 'svelte/attachments';
	import type { ActionData, PageData } from './$types';
	import type { SetupLinkErrorStatus } from './+page.server';
	import { ArrowRight, KeyRound, RefreshCw, ShieldAlert, TriangleAlert } from '@lucide/svelte';
	import FormField from '#lib/components/FormField.svelte';
	import InlineAlert from '#lib/components/InlineAlert.svelte';
	import PasswordInput from '#lib/components/PasswordInput.svelte';
	import {
		enhanceValidatedForm,
		fieldError,
		formErrorBanner,
		type EnhanceValidatedFormOptions,
		type StructuredFormState
	} from '#lib/form-errors.js';
	import bookwardMark from '#lib/assets/bookward-mark.svg';

	let { data, form: serverForm }: { data: PageData; form: ActionData } = $props();
	let hookForm = $state<{ base: ActionData; state: NonNullable<StructuredFormState> } | null>(null);
	const form = $derived(hookForm && hookForm.base === serverForm ? hookForm.state : serverForm);
	const setHookFormError = (next: NonNullable<StructuredFormState> | null) => {
		hookForm = next ? { base: serverForm, state: next } : null;
	};
	let submitting = $state(false);
	const setupEnhanceOptions: EnhanceValidatedFormOptions = {
		formId: 'setupPassword',
		setFormError: setHookFormError,
		shouldCancel: () => submitting,
		onStart: () => {
			submitting = true;
		},
		onFinish: () => {
			submitting = false;
		}
	};

	const expiresFormatter = new Intl.DateTimeFormat('en', {
		dateStyle: 'medium',
		timeStyle: 'short',
		timeZone: 'UTC'
	});

	function formatExpiry(raw: string | undefined): string {
		if (!raw) return '';
		const parsed = new Date(raw);
		if (Number.isNaN(parsed.getTime())) return raw;
		return `${expiresFormatter.format(parsed)} UTC`;
	}

	const formTokenStatus = $derived.by((): SetupLinkErrorStatus | null => {
		if (!form || form.formId !== 'setupPassword') return null;
		if ('rateLimited' in form && form.rateLimited) return 'rate_limited';
		if ('tokenStatus' in form && typeof form.tokenStatus === 'string') {
			return form.tokenStatus as SetupLinkErrorStatus;
		}
		return null;
	});
	const effectiveStatus = $derived(formTokenStatus ?? data.status);
	const effectiveMessage = $derived.by(() => {
		if (formTokenStatus && form && typeof form.message === 'string' && form.message.trim()) {
			return form.message;
		}
		return 'message' in data && typeof data.message === 'string' ? data.message : '';
	});

	const activeSessionUser = $derived(
		'activeSessionUser' in data ? (data.activeSessionUser ?? null) : null
	);
	const activeSessionHasLocal = $derived(
		activeSessionUser
			? (activeSessionUser.has_local_username ??
					!activeSessionUser.username.trim().toLowerCase().startsWith('oidc:'))
			: false
	);
	const activeSessionLabel = $derived(
		activeSessionUser
			? activeSessionHasLocal
				? activeSessionUser.username
				: activeSessionUser.display_name?.trim() || 'another account'
			: ''
	);
	const activeSessionDisplayName = $derived(
		activeSessionUser &&
			activeSessionHasLocal &&
			activeSessionUser.display_name &&
			activeSessionUser.display_name !== activeSessionUser.username
			? activeSessionUser.display_name
			: ''
	);
	const hasDifferentActiveSession = $derived(
		effectiveStatus === 'valid' &&
			data.status === 'valid' &&
			Boolean(activeSessionUser) &&
			activeSessionUser!.username.trim().toLowerCase() !== data.username.trim().toLowerCase()
	);

	const isReset = $derived(
		effectiveStatus === 'valid' && data.status === 'valid' && data.purpose === 'reset'
	);
	const pageHeading = $derived(
		effectiveStatus !== 'valid'
			? 'Setup link unavailable'
			: isReset
				? 'Reset your password'
				: 'Set your password'
	);
	const formRateLimited = $derived(
		Boolean(form && form.formId === 'setupPassword' && 'rateLimited' in form && form.rateLimited)
	);
	const errorTitle = $derived.by(() => {
		if (effectiveStatus === 'valid') return '';
		switch (effectiveStatus) {
			case 'expired':
				return 'This setup link has expired';
			case 'used':
				return 'This setup link has already been used';
			case 'revoked':
				return 'This setup link was revoked';
			case 'rate_limited':
				return 'Too many attempts';
			default:
				return 'This setup link is not valid';
		}
	});
</script>

<svelte:head>
	<title>{pageHeading} · Bookward</title>
	<meta name="robots" content="noindex, nofollow" />
</svelte:head>

<a
	href="#main-content"
	class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500"
>
	Skip to content
</a>
<main id="main-content" tabindex="-1" class="setup-page relative isolate grid min-h-dvh place-items-center px-5 py-10 text-surface-900-100">
	<section class="w-full max-w-lg" aria-labelledby="setup-password-title">
		<div class="setup-card card relative overflow-hidden rounded-[2rem] border bg-surface-50-950/90 p-6 backdrop-blur-xl sm:p-9">
			<div class="setup-accent-bar absolute inset-x-0 top-0 h-1" aria-hidden="true"></div>

			<a href="/login" class="mb-7 inline-flex items-center gap-3 text-surface-950-50 no-underline">
				<img src={bookwardMark} alt="" width="128" height="128" class="size-11 rounded-2xl shadow-lg shadow-primary-500/20" />
				<span>
					<span class="block text-base font-semibold tracking-tight">Bookward</span>
					<span class="mt-0.5 block text-[0.6rem] font-bold tracking-[0.22em] text-surface-700-300">READ WITH INTENTION</span>
				</span>
			</a>

			{#if effectiveStatus === 'valid' && data.status === 'valid'}
				<div class="mb-5 flex items-center gap-3">
					<span class="grid size-11 shrink-0 place-items-center rounded-2xl preset-tonal-primary">
						<KeyRound size={20} />
					</span>
					<span class="text-xs font-bold uppercase tracking-[0.18em] text-surface-600-400">
						{isReset ? 'Password reset' : 'Account setup'}
					</span>
				</div>

				<h1 id="setup-password-title" class="text-3xl font-semibold tracking-tight text-surface-950-50">
					{isReset ? 'Reset your password' : 'Set your password'}
				</h1>
				<p id="setup-link-description" class="text-reflow mt-3 text-base leading-7 text-surface-700-300">
					Choose a personal password for <strong class="font-semibold text-surface-950-50">{data.username}</strong>{#if data.display_name && data.display_name !== data.username}{' '}({data.display_name}){/if}. You will be signed in immediately.
				</p>
				{#if data.expires_at}
					<p class="text-reflow mt-2 text-xs text-surface-600-400">
						Single-use link expires {formatExpiry(data.expires_at)}.
					</p>
				{/if}

				{#if hasDifferentActiveSession}
					<InlineAlert tone="warning" class="mt-6 border border-warning-500/35">
						<div class="flex items-start gap-3">
							<TriangleAlert size={18} class="mt-0.5 shrink-0" aria-hidden="true" />
							<p class="min-w-0 leading-relaxed">
								You are currently signed in as <strong class="font-semibold">{activeSessionLabel}</strong>{#if activeSessionDisplayName}{' '}({activeSessionDisplayName}){/if} on this browser. Setting a password for <strong class="font-semibold">{data.username}</strong> will sign out <strong class="font-semibold">{activeSessionLabel}</strong>.
							</p>
						</div>
					</InlineAlert>
				{/if}

				<form
					class="mt-6 grid gap-5"
					method="POST"
					{@attach fromAction(enhanceValidatedForm, () => setupEnhanceOptions)}
					aria-describedby="setup-link-description"
				>
					<input type="hidden" name="target_username" value={data.username} />
					<FormField
						id="setup-link-password"
						label="New password"
						labelClass="block text-sm font-semibold text-surface-800-200"
						hintClass="text-sm font-normal leading-6 text-surface-700-300"
						hint="Use at least 12 characters."
						error={fieldError(form, 'setupPassword', 'password')}
					>
						{#snippet children(field)}
							<PasswordInput
								{...field}
								inputClass="input min-h-12 w-full"
								name="password"
								autocomplete="new-password"
								minlength={12}
								maxlength={1024}
								required
								toggleLabel="new password"
							/>
						{/snippet}
					</FormField>

					<FormField
						id="setup-link-confirm-password"
						label="Confirm password"
						labelClass="block text-sm font-semibold text-surface-800-200"
						error={fieldError(form, 'setupPassword', 'confirm_password')}
					>
						{#snippet children(field)}
							<PasswordInput
								{...field}
								inputClass="input min-h-12 w-full"
								name="confirm_password"
								autocomplete="new-password"
								minlength={12}
								maxlength={1024}
								required
								toggleLabel="confirm password"
							/>
						{/snippet}
					</FormField>

					{#if hasDifferentActiveSession}
						{const switchError = $derived(fieldError(form, 'setupPassword', 'confirm_session_switch'))}
						<div class="grid gap-1.5">
							<label
								for="setup-link-confirm-session-switch"
								class="flex cursor-pointer items-center gap-3 rounded-xl border border-surface-300-700 bg-surface-100-900/60 px-3.5 py-3 text-sm font-medium text-surface-900-100 transition hover:bg-surface-100-900"
							>
								<input
									id="setup-link-confirm-session-switch"
									class="checkbox shrink-0"
									type="checkbox"
									name="confirm_session_switch"
									value="1"
									required
									aria-invalid={switchError ? 'true' : undefined}
									aria-describedby={switchError ? 'setup-link-confirm-session-switch-error' : undefined}
								/>
								<span class="text-reflow min-w-0">
									Sign out {activeSessionLabel} and sign in as {data.username}
								</span>
							</label>
							{#if switchError}
								<p
									id="setup-link-confirm-session-switch-error"
									class="text-reflow text-xs font-medium leading-5 text-error-600-400"
									role="alert"
								>
									{switchError}
								</p>
							{/if}
						</div>
					{/if}

					{#if formErrorBanner(form, 'setupPassword')}
						<InlineAlert
							tone={formRateLimited ? 'warning' : 'error'}
							message={formErrorBanner(form, 'setupPassword')!}
						/>
					{/if}

					<button
						class="setup-submit btn btn-reflow group min-h-12 w-full justify-between text-left"
						type="submit"
						aria-disabled={submitting}
						aria-busy={submitting}
					>
						<span class="min-w-0">{submitting ? 'Saving password…' : isReset ? 'Save new password' : 'Set password and sign in'}</span>
						{#if submitting}
							<RefreshCw size={17} class="shrink-0 animate-spin" />
						{:else}
							<ArrowRight size={17} class="shrink-0 transition-transform group-hover:translate-x-0.5" />
						{/if}
					</button>
				</form>
			{:else}
				<div class="mb-5 flex items-center gap-3">
					<span class="grid size-11 shrink-0 place-items-center rounded-2xl {effectiveStatus === 'rate_limited' ? 'preset-tonal-warning' : 'preset-tonal-error'}">
						<ShieldAlert size={20} />
					</span>
					<span class="text-xs font-bold uppercase tracking-[0.18em] text-surface-600-400">
						{effectiveStatus === 'rate_limited' ? 'Rate limited' : 'Link unavailable'}
					</span>
				</div>

				<h1 id="setup-password-title" class="text-2xl font-semibold tracking-tight text-surface-950-50 sm:text-3xl">
					{errorTitle}
				</h1>
				<InlineAlert
					tone={effectiveStatus === 'rate_limited' ? 'warning' : 'error'}
					class="mt-5"
					message={effectiveMessage}
				/>
				<p class="text-reflow mt-4 text-sm leading-6 text-surface-700-300">
					{#if effectiveStatus === 'used'}
						If you already set your password, sign in below. Otherwise, ask your Bookward administrator to generate a fresh link.
					{:else if effectiveStatus === 'rate_limited'}
						Wait for the cooldown window to pass before retrying this link.
					{:else}
						Ask your Bookward administrator to issue a new single-use setup or reset link from Manage accounts.
					{/if}
				</p>
				<div class="mt-6">
					<a class="btn btn-reflow min-h-11 preset-filled-primary-500" href="/login">
						Go to sign in
					</a>
				</div>
			{/if}
		</div>
	</section>
</main>

<style>
	.setup-page {
		background:
			radial-gradient(ellipse at 12% 4%, color-mix(in oklab, var(--color-primary-500) 30%, transparent), transparent 35%),
			radial-gradient(ellipse at 88% 8%, color-mix(in oklab, var(--color-secondary-500) 26%, transparent), transparent 33%),
			radial-gradient(ellipse at 52% 100%, color-mix(in oklab, var(--color-tertiary-500) 23%, transparent), transparent 43%),
			var(--color-surface-50-950);
	}

	.setup-card {
		border-color: color-mix(in oklab, var(--color-primary-500) 32%, var(--color-surface-50-950));
		box-shadow:
			0 32px 100px -38px color-mix(in oklab, var(--color-primary-500) 36%, transparent),
			inset 0 1px 0 color-mix(in oklab, var(--color-secondary-500) 18%, transparent);
	}

	.setup-accent-bar {
		background: linear-gradient(90deg, var(--color-primary-500), var(--color-secondary-500), var(--color-tertiary-500));
	}

	.setup-submit {
		background: linear-gradient(120deg, var(--color-primary-500), color-mix(in oklab, var(--color-secondary-500) 52%, var(--color-primary-500)));
		color: var(--color-primary-contrast-500);
		box-shadow: 0 18px 34px -20px color-mix(in oklab, var(--color-primary-500) 80%, transparent);
	}
</style>
