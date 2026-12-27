<script lang="ts">
	import { fromAction } from 'svelte/attachments';
	import type { ActionData, PageData } from './$types';
	import { ArrowRight, BookOpen, Check, KeyRound, RefreshCw, Sparkles } from '@lucide/svelte';
	import FormField from '#lib/components/FormField.svelte';
	import InlineAlert from '#lib/components/InlineAlert.svelte';
	import PasswordInput from '#lib/components/PasswordInput.svelte';
	import {
		enhanceValidatedForm,
		fieldError,
		formErrorBanner,
		formValue,
		isCredentialError,
		type EnhanceValidatedFormOptions,
		type StructuredFormState
	} from '#lib/form-errors.js';
	import bookwardMark from '#lib/assets/bookward-mark.svg';

	type LoginPageData = Omit<PageData, 'error_tone'> & {
		error_tone?: PageData['error_tone'];
	};

	let { data, form: serverForm }: { data: LoginPageData; form: ActionData } = $props();
	let hookForm = $state<{ base: ActionData; state: NonNullable<StructuredFormState> } | null>(null);
	const form = $derived(hookForm && hookForm.base === serverForm ? hookForm.state : serverForm);
	const setHookFormError = (next: NonNullable<StructuredFormState> | null) => {
		hookForm = next ? { base: serverForm, state: next } : null;
	};
	let submitting = $state(false);
	const loginBanner = $derived(formErrorBanner(form, 'login'));
	const loginCredentialError = $derived(Boolean(isCredentialError(form, 'login') && loginBanner));
	const loginRateLimited = $derived(
		Boolean(form && form.formId === 'login' && 'rateLimited' in form && form.rateLimited)
	);
	const loginAction = $derived(
		data.manual_login || data.error || data.notice ? '?/login&manual=1' : '?/login'
	);
	const oidcStartHref = $derived(
		`/auth/oidc/start?intent=login&next=${encodeURIComponent(data.next)}${data.manual_login ? '&prompt=select_account' : ''}`
	);
	const loginEnhanceOptions: EnhanceValidatedFormOptions = {
		setFormError: setHookFormError,
		shouldCancel: () => submitting,
		onStart: () => {
			submitting = true;
		},
		onFinish: () => {
			submitting = false;
		}
	};
</script>

<svelte:head>
	<title>{data.setup_required ? 'Set up' : 'Sign in'} · Bookward</title>
	<meta name="robots" content="noindex, nofollow" />
</svelte:head>

<a href="#main-content" class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500">Skip to content</a>
<main id="main-content" tabindex="-1" class="login-page relative isolate grid min-h-dvh overflow-hidden text-surface-900-100">
	<div
		class="mx-auto grid min-h-dvh w-full max-w-7xl items-center gap-8 px-5 py-8 sm:px-8 sm:py-12 lg:grid-cols-[minmax(0,1fr)_minmax(25rem,32rem)] lg:gap-16 lg:px-12 lg:py-14"
	>
		<section class="hidden min-w-0 lg:block" aria-labelledby="welcome-title">
			<a href="/" class="inline-flex items-center gap-3 text-surface-950-50 no-underline">
				<img src={bookwardMark} alt="" width="128" height="128" class="size-12 rounded-2xl shadow-lg shadow-primary-500/20" />
				<span>
					<span class="block text-lg font-semibold tracking-tight">Bookward</span>
					<span class="mt-0.5 block text-[0.65rem] font-bold tracking-[0.24em] text-surface-700-300">READ WITH INTENTION</span>
				</span>
			</a>

			<div class="mt-20 max-w-2xl">
				<span class="badge gap-2 preset-tonal-primary"><Sparkles size={14} /> A PERSONAL READING COMPANION</span>
				<p id="welcome-title" class="mt-7 max-w-xl text-5xl font-semibold leading-[1.05] tracking-tight text-surface-950-50 xl:text-6xl">
					Find your next favorite book.
				</p>
				<p class="mt-6 max-w-lg text-lg leading-8 text-surface-700-300">
					A thoughtful space for the books you love, the lists you trust, and the stories waiting for you.
				</p>
			</div>

			<div class="relative mt-14 max-w-xl">
				<div class="absolute -left-6 top-0 size-48 rounded-full bg-primary-500/20 blur-3xl" aria-hidden="true"></div>
				<div class="relative flex items-center gap-5 rounded-3xl border border-primary-500/15 bg-surface-50-950/70 p-5 shadow-xl shadow-primary-500/5 backdrop-blur-xl">
					<div class="relative grid size-20 shrink-0 place-items-center overflow-hidden rounded-[1.65rem] bg-gradient-to-br from-primary-500 via-secondary-500 to-tertiary-500 shadow-lg shadow-primary-500/20">
						<img src={bookwardMark} alt="" width="128" height="128" class="size-16 rounded-[1.2rem]" aria-hidden="true" />
					</div>
					<div class="min-w-0">
						<p class="text-xs font-bold uppercase tracking-[0.18em] text-surface-600-400">Your own reading world</p>
						<p class="mt-2 text-lg font-semibold leading-snug text-surface-950-50">Personal picks, all in one place.</p>
						<div class="mt-3 flex items-center gap-2 text-sm font-medium text-surface-700-300">
							<Check size={15} class="shrink-0 text-success-500" /> Private to your profile
						</div>
					</div>
				</div>
			</div>
		</section>

		<section class="mx-auto w-full max-w-lg" aria-labelledby="login-title">
			<div class="login-card card relative overflow-hidden rounded-[2rem] border bg-surface-50-950/90 p-6 backdrop-blur-xl sm:p-9">
				<div class="login-accent-bar absolute inset-x-0 top-0 h-1" aria-hidden="true"></div>

				<a href="/" class="mb-8 inline-flex items-center gap-3 text-surface-950-50 no-underline lg:hidden">
					<img src={bookwardMark} alt="" width="128" height="128" class="size-11 rounded-2xl shadow-lg shadow-primary-500/20" />
					<span>
						<span class="block text-base font-semibold tracking-tight">Bookward</span>
						<span class="mt-0.5 block text-[0.6rem] font-bold tracking-[0.22em] text-surface-700-300">READ WITH INTENTION</span>
					</span>
				</a>

				<div class="mb-6 flex items-center gap-3">
					<span class="grid size-12 shrink-0 place-items-center rounded-2xl preset-tonal-primary">
						{#if data.setup_required}<KeyRound size={21} />{:else}<BookOpen size={21} />{/if}
					</span>
					<span class="text-xs font-bold uppercase tracking-[0.18em] text-surface-600-400">
						{data.setup_required ? 'First-time setup' : 'Welcome back'}
					</span>
				</div>

				{#if data.setup_required}
					<h1 id="login-title" class="text-3xl font-semibold tracking-tight text-surface-950-50 sm:text-4xl">Set up Bookward</h1>
					<p id="setup-description" class="mt-3 text-base leading-7 text-surface-700-300">
						Choose a username and password for the first administrator. Setup closes as soon as this account is created.
					</p>
					<form class="mt-8 grid gap-5" method="POST" action="?/setup" {@attach fromAction(enhanceValidatedForm, () => loginEnhanceOptions)} aria-describedby="setup-description">
						<FormField
							id="setup-username"
							label="Username"
							labelClass="block text-sm font-semibold text-surface-800-200"
							error={fieldError(form, 'setup', 'username')}
						>
							{#snippet children(field)}
								<input
									{...field}
									class="input min-h-12 w-full"
									name="username"
									value={formValue(form, 'setup', 'username')}
									autocomplete="username"
									autocapitalize="none"
									spellcheck="false"
									required
									maxlength="160"
								/>
							{/snippet}
						</FormField>
						<FormField
							id="setup-display-name"
							label="Display name"
							labelClass="block text-sm font-semibold text-surface-800-200"
							hintClass="text-sm font-normal leading-6 text-surface-700-300"
							hint="Optional — defaults to your username."
							error={fieldError(form, 'setup', 'display_name')}
						>
							{#snippet children(field)}
								<input
									{...field}
									class="input min-h-12 w-full"
									name="display_name"
									value={formValue(form, 'setup', 'display_name')}
									autocomplete="name"
									maxlength="160"
								/>
							{/snippet}
						</FormField>
						<FormField
							id="setup-password"
							label="Password"
							labelClass="block text-sm font-semibold text-surface-800-200"
							hintClass="text-sm font-normal leading-6 text-surface-700-300"
							hint="Use at least 12 characters."
							error={fieldError(form, 'setup', 'password')}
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
									toggleLabel="password"
								/>
							{/snippet}
						</FormField>
						<FormField
							id="setup-confirm-password"
							label="Confirm password"
							labelClass="block text-sm font-semibold text-surface-800-200"
							error={fieldError(form, 'setup', 'confirm_password')}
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
						{#if formErrorBanner(form, 'setup')}<p class="rounded-xl border border-error-500/30 p-3 text-sm leading-6 preset-tonal-error" role="alert">{formErrorBanner(form, 'setup')}</p>{/if}
						<button class="login-submit btn btn-reflow group min-h-12 w-full justify-between text-left" type="submit" aria-disabled={submitting} aria-busy={submitting}>
							<span class="min-w-0">{submitting ? 'Creating administrator…' : 'Create administrator'}</span>{#if submitting}<RefreshCw size={17} class="shrink-0 animate-spin" />{:else}<ArrowRight size={17} class="shrink-0 transition-transform group-hover:translate-x-0.5" />{/if}
						</button>
					</form>
					<p class="mt-6 border-t border-surface-300-700/40 pt-5 text-sm leading-6 text-surface-700-300">
						This first account becomes the administrator. You can add more accounts later from Manage accounts.
					</p>
				{:else}
					<h1 id="login-title" class="text-3xl font-semibold tracking-tight text-surface-950-50 sm:text-4xl">Sign in</h1>
					<p class="mt-3 text-base leading-7 text-surface-700-300">Your Bookward profile opens automatically after you sign in.</p>
					{#if data.notice}<p class="mt-5 rounded-xl border border-surface-300-700/60 p-3 text-sm leading-6 preset-tonal-surface" role="status">{data.notice}</p>{/if}
					{#if data.error}
						<InlineAlert
							tone={data.error_tone ?? 'error'}
							message={data.error}
							class={`mt-5 border ${data.error_tone === 'warning' ? 'border-warning-500/30' : 'border-error-500/30'} leading-6`}
						/>
					{/if}
					<form class="mt-8 grid gap-5" method="POST" action={loginAction} {@attach fromAction(enhanceValidatedForm, () => loginEnhanceOptions)}>
						<input type="hidden" name="next" value={data.next} />
						{#if loginBanner}
							{#if loginRateLimited}
								<div
									id="login-error-summary"
									class="rounded-xl border border-warning-500/30 p-3.5 text-sm leading-6 preset-tonal-warning"
									role="alert"
								>
									<p class="font-medium">{loginBanner}</p>
									<p class="mt-1 text-xs opacity-90">
										An administrator can also unlock this account in Manage accounts or with <code class="rounded bg-surface-950/10 px-1 py-0.5 font-mono">auth_admin unlock</code>.
									</p>
								</div>
							{:else}
								<p
									id="login-error-summary"
									class="rounded-xl border border-error-500/30 p-3 text-sm leading-6 preset-tonal-error"
									role="alert"
								>
									{loginBanner}
								</p>
							{/if}
						{/if}
						<FormField
							id="login-username"
							label="Username"
							labelClass="block text-sm font-semibold text-surface-800-200"
							error={fieldError(form, 'login', 'username')}
							invalid={loginCredentialError}
							describedBy={loginCredentialError ? 'login-error-summary' : undefined}
						>
							{#snippet children(field)}
								<input
									{...field}
									class="input min-h-12 w-full"
									name="username"
									value={formValue(form, 'login', 'username')}
									autocomplete="username"
									autocapitalize="none"
									spellcheck="false"
									required
									maxlength="160"
								/>
							{/snippet}
						</FormField>
						<FormField
							id="login-password"
							label="Password"
							labelClass="block text-sm font-semibold text-surface-800-200"
							error={fieldError(form, 'login', 'password')}
							invalid={loginCredentialError}
							describedBy={loginCredentialError ? 'login-error-summary' : undefined}
						>
							{#snippet children(field)}
								<PasswordInput
									{...field}
									inputClass="input min-h-12 w-full"
									name="password"
									autocomplete="current-password"
									required
									toggleLabel="password"
								/>
							{/snippet}
						</FormField>
						<button class="login-submit btn btn-reflow group min-h-12 w-full justify-between text-left" type="submit" aria-disabled={submitting} aria-busy={submitting}>
							<span class="min-w-0">{submitting ? 'Signing in…' : 'Sign in'}</span>{#if submitting}<RefreshCw size={17} class="shrink-0 animate-spin" />{:else}<ArrowRight size={17} class="shrink-0 transition-transform group-hover:translate-x-0.5" />{/if}
						</button>
					</form>
					{#if data.oidc_enabled}
						<div class="my-6 flex items-center gap-3 text-xs font-semibold uppercase tracking-[0.16em] text-surface-600-400">
							<span class="h-px flex-1 bg-surface-300-700/50"></span><span>or</span><span class="h-px flex-1 bg-surface-300-700/50"></span>
						</div>
						<a class="btn btn-reflow min-h-12 w-full justify-between preset-tonal-surface text-left" href={oidcStartHref}>
							<span class="inline-flex min-w-0 items-center gap-2"><KeyRound size={16} class="shrink-0" /> <span>Continue with single sign-on</span></span><ArrowRight size={16} class="shrink-0" />
						</a>
					{/if}
				{/if}
			</div>
			<p class="mt-5 text-center text-xs leading-5 text-surface-700-300">Private recommendations. A reading life that stays yours.</p>
		</section>
	</div>
</main>

<style>
	.login-page {
		background:
			radial-gradient(ellipse at 12% 4%, color-mix(in oklab, var(--color-primary-500) 30%, transparent), transparent 35%),
			radial-gradient(ellipse at 88% 8%, color-mix(in oklab, var(--color-secondary-500) 26%, transparent), transparent 33%),
			radial-gradient(ellipse at 52% 100%, color-mix(in oklab, var(--color-tertiary-500) 23%, transparent), transparent 43%),
			var(--color-surface-50-950);
	}

	.login-card {
		border-color: color-mix(in oklab, var(--color-primary-500) 32%, var(--color-surface-50-950));
		box-shadow:
			0 32px 100px -38px color-mix(in oklab, var(--color-primary-500) 36%, transparent),
			inset 0 1px 0 color-mix(in oklab, var(--color-secondary-500) 18%, transparent);
	}

	.login-accent-bar {
		background: linear-gradient(90deg, var(--color-primary-500), var(--color-secondary-500) 52%, var(--color-tertiary-500));
	}

	.login-submit {
		border: 1px solid color-mix(in oklab, var(--color-primary-500) 70%, transparent);
		background: linear-gradient(110deg, var(--color-primary-500), var(--color-secondary-500) 58%, var(--color-tertiary-500));
		color: var(--color-primary-contrast-500);
		box-shadow: 0 10px 28px color-mix(in oklab, var(--color-primary-500) 28%, transparent);
		transition: filter 160ms ease, box-shadow 160ms ease, transform 160ms ease;
	}

	.login-submit:not([aria-disabled='true']):hover {
		filter: brightness(1.08);
		box-shadow: 0 14px 34px color-mix(in oklab, var(--color-primary-500) 38%, transparent);
	}

	.login-submit:not([aria-disabled='true']):active {
		transform: translateY(1px);
	}

	.login-submit[aria-disabled='true'] {
		cursor: not-allowed;
		opacity: 0.65;
	}
</style>
