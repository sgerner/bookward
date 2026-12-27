<script lang="ts">
	import { fromAction } from 'svelte/attachments';
	import FormField from '#lib/components/FormField.svelte';
	import InlineAlert from '#lib/components/InlineAlert.svelte';
	import LogoutMenuForm from '#lib/components/LogoutMenuForm.svelte';
	import PasswordActionAlert from '#lib/components/PasswordActionAlert.svelte';
	import PasswordInput from '#lib/components/PasswordInput.svelte';
	import ProfileField from '#lib/components/ProfileField.svelte';
	import {
		enhanceValidatedForm,
		fieldError,
		formErrorBanner,
		formSuccessBanner,
		formValue,
		type EnhanceValidatedFormOptions,
		type StructuredFormState
	} from '#lib/form-errors.js';
	import {
		buildAccountOidcStartHref,
		resolveEnrollAlert,
		resolveLinkAlert
	} from '#lib/oidc-account-state.js';
	import { createLogoutSubmit } from '#lib/reader-form-actions.js';
	import type { ActionData, PageData } from './$types';

	type AccountPageData = Omit<
		PageData,
		'sessions' | 'recentAuthVerified' | 'next' | 'staleProfile' | 'methods'
	> & {
		sessions?: PageData['sessions'];
		recentAuthVerified?: PageData['recentAuthVerified'];
		next?: PageData['next'];
		staleProfile?: boolean;
		methods: Omit<PageData['methods'], 'recent_auth_verified'> & {
			recent_auth_verified?: boolean;
		};
	};
	let { data, form: serverForm }: { data: AccountPageData; form: ActionData } = $props();
	let hookForm = $state<{ base: ActionData; state: NonNullable<StructuredFormState> } | null>(null);
	const form = $derived(hookForm && hookForm.base === serverForm ? hookForm.state : serverForm);
	const setHookFormError = (next: NonNullable<StructuredFormState> | null) => {
		hookForm = next ? { base: serverForm, state: next } : null;
	};
	const accountEnhanceOptions: EnhanceValidatedFormOptions = { setFormError: setHookFormError };
	const sessionTime = new Intl.DateTimeFormat('en', {
		dateStyle: 'medium',
		timeStyle: 'short',
		timeZone: 'UTC'
	});
	const formatSessionTimestamp = (value: string) => {
		const parsed = new Date(value);
		if (Number.isNaN(parsed.getTime())) return value;
		return `${sessionTime.format(parsed)} UTC`;
	};
	const sessionAuthMethodLabel = (method: string) =>
		method === 'oidc' ? 'Single sign-on' : 'Password';
	const activeSessions = $derived(data.sessions ?? []);
	const otherSessionsCount = $derived(
		activeSessions.filter((session) => !session.is_current).length
	);

	const hasLocalUsername = $derived(
		data.methods.has_local_username ??
			data.user.has_local_username ??
			!data.user.username.trim().toLowerCase().startsWith('oidc:')
	);
	const activeDisplayName = $derived(
		data.user.display_name.trim() || (hasLocalUsername ? data.user.username : 'SSO user')
	);
	const localLoginReady = $derived(Boolean(data.methods.password_enabled && hasLocalUsername));
	const enrollmentVerified = $derived(Boolean(data.enrollmentVerified ?? data.methods.enrollment_verified));
	const reauthConfirmed = $derived(Boolean(formSuccessBanner(form, 'confirmReauth')));
	const recentAuthVerified = $derived(
		reauthConfirmed ||
			Boolean(data.recentAuthVerified ?? data.methods.recent_auth_verified ?? enrollmentVerified)
	);
	const needsSsoLinkStepUp = $derived(
		!reauthConfirmed &&
			(Boolean(data.reauthenticationRequired) ||
				data.recentAuthVerified === false ||
				data.methods.recent_auth_verified === false ||
				Boolean(form?.formId === 'confirmReauth' && form?.error))
	);
	const canUnlinkSso = $derived(localLoginReady || data.methods.oidc_identities.length > 1);

	let logoutPending = $state(false);
	let logoutError = $state('');
	const submitLogout = createLogoutSubmit({
		isPending: () => logoutPending,
		setPending: (pending) => {
			logoutPending = pending;
			if (pending) logoutError = '';
		},
		closeMenu: () => {},
		announceError: (message) => {
			logoutError = message;
		}
	});

	const linkAlert = $derived(resolveLinkAlert(data.linkError));
	const enrollAlert = $derived(resolveEnrollAlert(data.enrollError));
	const forcedNextContext = $derived(
		data.forcePasswordChange && data.next && data.next !== '/'
			? `/account?${new URLSearchParams({ next: data.next })}`
			: undefined
	);
	const enrollOidcHref = $derived(
		buildAccountOidcStartHref('enroll', data.user.profile_id, {
			forcePasswordChange: data.forcePasswordChange,
			next: forcedNextContext
		})
	);
	const linkOidcHref = $derived(
		buildAccountOidcStartHref('link', data.user.profile_id, {
			forcePasswordChange: data.forcePasswordChange,
			next: forcedNextContext
		})
	);
	const stepUpEnrollOidcHref = $derived(buildAccountOidcStartHref('enroll', data.user.profile_id));

	const deleteAccountEnhanceOptions: EnhanceValidatedFormOptions = {
		...accountEnhanceOptions,
		formId: 'deleteAccount',
		onResult: (result) => {
			if (result.type === 'redirect') {
				try {
					localStorage.removeItem('bookward-active-profile');
				} catch {
					/* Server session is already cleared. */
				}
				if (typeof window !== 'undefined') {
					window.dispatchEvent(new CustomEvent('bookward:logout'));
				}
			}
		}
	};
</script>

<svelte:head><title>Account · Bookward</title></svelte:head>

<a href="#main-content" class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500">Skip to content</a>
<main id="main-content" tabindex="-1" class="mx-auto max-w-3xl px-4 py-10 sm:px-6">
	<div class="flex flex-wrap items-center justify-between gap-3">
		{#if !data.forcePasswordChange}
			<a href="/" class="inline-flex min-h-11 items-center text-primary-600-400">← Bookward</a>
		{/if}
		<div class={data.forcePasswordChange ? 'ml-auto' : ''}>
			<LogoutMenuForm
				inline
				profileId={data.user?.profile_id}
				pending={logoutPending}
				onSubmit={submitLogout}
			/>
		</div>
	</div>
	{#if logoutError}
		<InlineAlert tone="error" class="mt-4" message={logoutError} />
	{/if}
	<h1 class="text-reflow mt-6 text-3xl font-semibold">Account</h1>
	<p class="text-reflow mt-2 text-surface-700-300">Signed in as <strong>{activeDisplayName}</strong>. Your recommendations and reading lists are private to this profile.</p>
	{#if data.forcePasswordChange}
		<InlineAlert tone="warning" class="mt-5" message="Set a personal password before continuing. Your administrator supplied a temporary password for this first sign-in." />
	{/if}
	{#if data.reauthenticationRequired && !reauthConfirmed}
		<InlineAlert
			tone="warning"
			class="mt-5"
			message={data.forcePasswordChange
				? 'Update your temporary password below before linking single sign-on.'
				: localLoginReady
					? 'Confirm your password below before linking single sign-on.'
					: 'Confirm with single sign-on below before linking another login method.'}
		/>
	{:else if data.staleProfile}
		<InlineAlert tone="warning" class="mt-5" message="This page belonged to a different profile. Reload or review the active profile below before linking single sign-on." />
	{:else if linkAlert}
		<InlineAlert tone={linkAlert.tone} class="mt-5" message={linkAlert.message} />
	{:else if enrollAlert}
		<InlineAlert tone={enrollAlert.tone} class="mt-5" message={enrollAlert.message} />
	{:else if data.identityLinked}
		<p class="text-reflow mt-5 rounded-xl p-4 text-sm preset-tonal-success" role="status">Single sign-on is linked to this profile.</p>
	{:else if data.enrollConfirmed && !localLoginReady}
		<p class="text-reflow mt-5 rounded-xl p-4 text-sm preset-tonal-success" role="status">Single sign-on confirmed. Choose your local credentials within 10 minutes.</p>
	{:else if data.enrollConfirmed}
		<p class="text-reflow mt-5 rounded-xl p-4 text-sm preset-tonal-success" role="status">Single sign-on confirmed for the next 10 minutes.</p>
	{/if}
	{#if !data.forcePasswordChange}
	<section class="mt-8 min-w-0 rounded-2xl border border-surface-300-700 p-6" aria-labelledby="account-profile-heading">
		<h2 id="account-profile-heading" class="text-reflow text-xl font-semibold">Profile</h2>
		<p class="text-reflow mt-1 text-sm text-surface-700-300">
			Shown in menus and account settings. Leave blank to display {hasLocalUsername ? `your username (${data.user.username})` : 'SSO user'}.
		</p>
		{#if formSuccessBanner(form, 'updateProfile')}
			<p class="mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'updateProfile')}</p>
		{/if}
		{#if formErrorBanner(form, 'updateProfile')}
			<p class="mt-4 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, 'updateProfile')}</p>
		{/if}
		<form method="POST" action="?/updateProfile" {@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)} class="mt-5 grid gap-4">
			<ProfileField profileId={data.user?.profile_id} />
			<FormField
				id="account-display-name"
				label="Display name"
				hint="Optional — up to 160 characters."
				error={fieldError(form, 'updateProfile', 'display_name')}
			>
				{#snippet children(field)}
					<input
						{...field}
						class="input"
						name="display_name"
						value={formValue(form, 'updateProfile', 'display_name') ?? data.user.display_name}
						autocomplete="name"
						maxlength="160"
					/>
				{/snippet}
			</FormField>
			<button class="btn btn-reflow preset-filled-primary-500 justify-self-start" type="submit">Save display name</button>
		</form>
	</section>
	{#if hasLocalUsername}
		<section class="mt-6 min-w-0 rounded-2xl border border-surface-300-700 p-6" aria-labelledby="account-username-heading">
			<h2 id="account-username-heading" class="text-reflow text-xl font-semibold">Username</h2>
			<p class="text-reflow mt-1 text-sm text-surface-700-300">
				Current local username: <strong>{data.user.username}</strong>. Renaming rotates your browser session while keeping reading history and personal API tokens intact.
			</p>
			{#if formSuccessBanner(form, 'changeUsername')}
				<p class="mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'changeUsername')}</p>
			{/if}
			<form method="POST" action="?/changeUsername" {@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)} class="mt-5 grid gap-4">
				<ProfileField profileId={data.user?.profile_id} />
				<FormField
					id="account-rename-username"
					label="New username"
					hint="Choose a unique case-insensitive username for local sign-in."
					error={fieldError(form, 'changeUsername', 'username')}
				>
					{#snippet children(field)}
						<input
							{...field}
							class="input"
							name="username"
							value={formValue(form, 'changeUsername', 'username') ?? data.user.username}
							autocomplete="username"
							autocapitalize="none"
							spellcheck="false"
							maxlength="160"
							required
						/>
					{/snippet}
				</FormField>
				{#if data.methods.password_enabled}
					<FormField
						id="account-username-current-password"
						label="Current password"
						srLabel="to change your username"
						error={fieldError(form, 'changeUsername', 'current_password')}
					>
						{#snippet children(field)}
							<input {...field} class="input" type="password" name="current_password" autocomplete="current-password" required />
						{/snippet}
					</FormField>
				{:else if recentAuthVerified}
					<p class="text-xs text-surface-700-300">Single sign-on confirmed for the next 10 minutes.</p>
				{:else}
					<div class="grid justify-items-start gap-2">
						<p class="text-xs text-surface-700-300">Confirm with single sign-on within 10 minutes before renaming your username.</p>
						{#if data.oidcEnabled}
							<a class="btn btn-sm btn-reflow preset-tonal-primary" href={stepUpEnrollOidcHref}>Confirm with SSO</a>
						{/if}
					</div>
				{/if}
				<PasswordActionAlert {form} formId="changeUsername" />
				<button class="btn btn-reflow preset-filled-primary-500 justify-self-start" type="submit">Update username</button>
			</form>
		</section>
	{/if}
	{/if}
	<section class="{data.forcePasswordChange ? 'mt-8' : 'mt-6'} min-w-0 rounded-2xl border border-surface-300-700 p-6" aria-labelledby="account-password-heading">
		<h2 id="account-password-heading" class="text-reflow text-xl font-semibold">Password</h2>
		<p class="text-reflow mt-1 text-sm text-surface-700-300">
			{#if data.forcePasswordChange}
				Choose a personal password to continue to Bookward.
			{:else if localLoginReady}
				Change your local password.
			{:else if hasLocalUsername}
				Set a local password as another way to sign in.
			{:else}
				Choose a username and password as another way to sign in.
			{/if}
		</p>
		{#if formSuccessBanner(form, 'changePassword')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'changePassword')}</p>
		{/if}
		{#if localLoginReady || enrollmentVerified}
			<form method="POST" action="?/changePassword" {@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)} class="mt-5 grid min-w-0 gap-4">
				<ProfileField profileId={data.user?.profile_id} />
				{#if data.forcePasswordChange}
					<input type="hidden" name="next" value={data.next ?? '/'} />
				{/if}
				{#if !hasLocalUsername}
					<FormField
						id="account-username"
						label="Username"
						hint="Choose a unique username for local sign-in."
						error={fieldError(form, 'changePassword', 'username')}
						class="grid min-w-0 gap-2"
						labelClass="text-reflow block text-sm font-medium text-surface-800-200"
						hintClass="text-reflow text-xs leading-5 text-surface-700-300"
						errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
					>
						{#snippet children(field)}
							<input
								{...field}
								class="input"
								name="username"
								value={formValue(form, 'changePassword', 'username')}
								autocomplete="username"
								autocapitalize="none"
								spellcheck="false"
								maxlength="160"
								required
							/>
						{/snippet}
					</FormField>
				{/if}
				{#if localLoginReady}
					<FormField
						id="account-current-password"
						label="Current password"
						srLabel="to change your password"
						error={fieldError(form, 'changePassword', 'current_password')}
						class="grid min-w-0 gap-2"
						labelClass="text-reflow block text-sm font-medium text-surface-800-200"
						errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
					>
						{#snippet children(field)}
							<PasswordInput
								{...field}
								name="current_password"
								autocomplete="current-password"
								required
								toggleLabel="current password"
							/>
						{/snippet}
					</FormField>
				{/if}
				<FormField
					id="account-new-password"
					label="New password"
					hint="Use at least 12 characters."
					error={fieldError(form, 'changePassword', 'new_password')}
					class="grid min-w-0 gap-2"
					labelClass="text-reflow block text-sm font-medium text-surface-800-200"
					hintClass="text-reflow text-xs leading-5 text-surface-700-300"
					errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
				>
					{#snippet children(field)}
						<PasswordInput
							{...field}
							name="new_password"
							autocomplete="new-password"
							minlength={12}
							maxlength={1024}
							required
							toggleLabel="new password"
						/>
					{/snippet}
				</FormField>
				<FormField
					id="account-confirm-password"
					label="Confirm new password"
					error={fieldError(form, 'changePassword', 'confirm_password')}
					class="grid min-w-0 gap-2"
					labelClass="text-reflow block text-sm font-medium text-surface-800-200"
					errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
				>
					{#snippet children(field)}
						<PasswordInput
							{...field}
							name="confirm_password"
							autocomplete="new-password"
							minlength={12}
							maxlength={1024}
							required
							toggleLabel="confirm new password"
						/>
					{/snippet}
				</FormField>
				<PasswordActionAlert {form} formId="changePassword" />
				<button class="btn btn-reflow preset-filled-primary-500 justify-self-start" type="submit">Update password</button>
			</form>
		{:else}
			<div class="mt-4 grid min-w-0 justify-items-start gap-3">
				<PasswordActionAlert {form} formId="changePassword" class="w-full" />
				<p class="text-reflow text-sm text-surface-700-300">Confirm your single sign-on identity in a fresh sign-in before adding local credentials.</p>
				{#if data.oidcEnabled}
					<a class="btn btn-reflow preset-filled-primary-500" href={enrollOidcHref}>Confirm with SSO</a>
				{:else}
					<p class="text-reflow text-xs text-surface-700-300">Single sign-on must be configured to confirm enrollment.</p>
				{/if}
			</div>
		{/if}
	</section>
	{#if !data.forcePasswordChange}
	<section class="mt-6 min-w-0 rounded-2xl border border-surface-300-700 p-6" aria-labelledby="account-sso-heading">
		<h2 id="account-sso-heading" class="text-reflow text-xl font-semibold">Single sign-on</h2>
		<p class="text-reflow mt-1 text-sm text-surface-700-300">Link your provider once. Future SSO sign-ins open this profile automatically.</p>
		{#if formSuccessBanner(form, 'unlink')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'unlink')}</p>
		{/if}
		{#if formErrorBanner(form, 'unlink')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, 'unlink')}</p>
		{/if}
		{#if formSuccessBanner(form, 'confirmReauth')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'confirmReauth')}</p>
		{/if}
		{#if data.methods.oidc_identities.length}
			<div class="mt-4 grid min-w-0 gap-3">
				{#each data.methods.oidc_identities as identity}
					<div class="flex min-w-0 flex-wrap items-center justify-between gap-3 rounded-xl bg-surface-100-800 p-3">
						<div class="grid min-w-0 gap-1">
							<p class="text-reflow font-medium">{identity.issuer}</p>
							<p class="text-reflow text-sm text-surface-700-300">{identity.email || 'Connected identity'}</p>
						</div>
						{#if canUnlinkSso}
							<details class="min-w-0 max-w-full">
								<summary class="btn btn-sm btn-reflow cursor-pointer preset-tonal-error" aria-label={`Disconnect ${identity.email || identity.issuer} from this account`}>Disconnect</summary>
								<form method="POST" action="?/unlink" {@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)} class="mt-2 grid min-w-0 max-w-xs justify-items-start gap-2">
									<ProfileField profileId={data.user?.profile_id} />
									<input type="hidden" name="id" value={identity.id} />
									<p class="text-reflow text-xs text-surface-700-300">You will need another sign-in method to access this profile.</p>
									<button class="btn btn-sm btn-reflow preset-filled-error-500" type="submit" aria-label={`Confirm disconnect: ${identity.email || identity.issuer}`}>Confirm disconnect</button>
								</form>
							</details>
						{:else}
							<div class="grid min-w-0 max-w-full justify-items-end gap-1 text-right">
								<button
									class="btn btn-sm btn-reflow preset-tonal-surface"
									type="button"
									disabled
									aria-label={`Disconnect ${identity.email || identity.issuer} unavailable until another login method is added`}
								>Disconnect</button>
								<p class="text-reflow max-w-xs text-xs text-surface-700-300">Set a local username and password above before disconnecting your only sign-in method.</p>
							</div>
						{/if}
					</div>
				{/each}
			</div>
		{/if}
		{#if data.oidcEnabled}
			{#if localLoginReady && needsSsoLinkStepUp}
				<form method="POST" action="?/confirmReauth" {@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)} class="mt-5 grid min-w-0 gap-4">
					<ProfileField profileId={data.user?.profile_id} />
					<p class="text-reflow text-sm text-surface-700-300">Confirm your password to link single sign-on for the next 10 minutes.</p>
					<FormField
						id="confirm-reauth-current-password"
						label="Current password"
						srLabel="to confirm your identity"
						error={fieldError(form, 'confirmReauth', 'current_password')}
						class="grid min-w-0 gap-2"
						labelClass="text-reflow block text-sm font-medium text-surface-800-200"
						errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
					>
						{#snippet children(field)}
							<input {...field} class="input" type="password" name="current_password" autocomplete="current-password" required />
						{/snippet}
					</FormField>
					<PasswordActionAlert {form} formId="confirmReauth" />
					<div class="flex min-w-0 flex-wrap items-center gap-3">
						<button class="btn btn-reflow preset-tonal-primary" type="submit">Confirm password</button>
						{#if data.methods.oidc_identities.length > 0}
							<a class="btn btn-reflow preset-tonal-surface" href={stepUpEnrollOidcHref}>Confirm with SSO</a>
						{/if}
					</div>
				</form>
			{:else if !localLoginReady && !recentAuthVerified && data.methods.oidc_identities.length > 0}
				<div class="mt-5 grid min-w-0 justify-items-start gap-2">
					<p class="text-reflow text-xs text-surface-700-300">Confirm with single sign-on within 10 minutes before linking another login method.</p>
					<a class="btn btn-reflow preset-tonal-primary" href={stepUpEnrollOidcHref}>Confirm with SSO</a>
				</div>
			{:else}
				<a class="btn btn-reflow preset-tonal-primary mt-5" href={linkOidcHref}>Link SSO identity</a>
				<p class="text-reflow mt-2 text-xs text-surface-700-300">Recent authentication is active for 10 minutes when linking single sign-on.</p>
			{/if}
		{/if}
	</section>
	<section class="mt-6 min-w-0 rounded-2xl border border-surface-300-700 p-6" aria-labelledby="account-sessions-heading">
		<h2 id="account-sessions-heading" class="text-reflow text-xl font-semibold">Active sessions</h2>
		<p class="text-reflow mt-1 text-sm text-surface-700-300">Review browsers and devices currently signed in to this profile, and sign out sessions you no longer use.</p>
		{#if formSuccessBanner(form, 'revokeSession')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'revokeSession')}</p>
		{/if}
		{#if formSuccessBanner(form, 'revokeOtherSessions')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'revokeOtherSessions')}</p>
		{/if}
		{#if formErrorBanner(form, 'revokeSession')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, 'revokeSession')}</p>
		{/if}
		{#if formErrorBanner(form, 'revokeOtherSessions')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, 'revokeOtherSessions')}</p>
		{/if}
		{#if activeSessions.length}
			<div class="mt-4 grid min-w-0 gap-3">
				{#each activeSessions as session (session.session_id)}
					<div class="flex min-w-0 flex-wrap items-start justify-between gap-3 rounded-xl bg-surface-100-800 p-3">
						<div class="grid min-w-0 gap-1">
							<div class="flex min-w-0 flex-wrap items-center gap-2">
								<p class="text-reflow font-medium">{session.client_label}</p>
								{#if session.is_current}
									<span class="badge text-reflow max-w-full whitespace-normal leading-tight preset-tonal-primary">Current session</span>
								{/if}
							</div>
							<p class="text-reflow text-sm text-surface-700-300">
								{sessionAuthMethodLabel(session.auth_method)}{#if session.ip_prefix}{' '}<span aria-hidden="true">·</span> Network <code class="url-reflow font-mono text-xs">{session.ip_prefix}</code>{/if}
							</p>
							<p class="text-reflow text-xs text-surface-700-300">
								Signed in {formatSessionTimestamp(session.created_at)} <span aria-hidden="true">·</span> Last active {formatSessionTimestamp(session.last_seen_at)}
							</p>
						</div>
						{#if !session.is_current}
							<details class="min-w-0 max-w-full">
								<summary
									class="btn btn-sm btn-reflow cursor-pointer preset-tonal-error"
									aria-label={`Revoke ${session.client_label} session`}
								>Revoke</summary>
								<form
									method="POST"
									action="?/revokeSession"
									{@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)}
									class="mt-2 grid min-w-0 max-w-xs justify-items-start gap-2"
								>
									<ProfileField profileId={data.user?.profile_id} />
									<input type="hidden" name="session_id" value={session.session_id} />
									<p class="text-reflow text-xs text-surface-700-300">This browser or device will need to sign in again.</p>
									<button
										class="btn btn-sm btn-reflow preset-filled-error-500"
										type="submit"
										aria-label={`Confirm revoke: ${session.client_label}`}
									>Confirm revoke</button>
								</form>
							</details>
						{/if}
					</div>
				{/each}
			</div>
		{:else}
			<p class="text-reflow mt-4 text-sm text-surface-700-300">No active sessions found for this profile.</p>
		{/if}
		{#if otherSessionsCount > 0}
			<details class="mt-5 min-w-0 max-w-full">
				<summary class="btn btn-reflow cursor-pointer preset-tonal-error">Sign out other sessions</summary>
				<form
					method="POST"
					action="?/revokeOtherSessions"
					{@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)}
					class="mt-3 grid min-w-0 max-w-md justify-items-start gap-2"
				>
					<ProfileField profileId={data.user?.profile_id} />
					<p class="text-reflow text-xs text-surface-700-300">
						Sign out {otherSessionsCount === 1 ? '1 other active session' : `all ${otherSessionsCount} other active sessions`} while keeping this browser signed in.
					</p>
					<button class="btn btn-sm btn-reflow preset-filled-error-500" type="submit">Confirm sign out other sessions</button>
				</form>
			</details>
		{/if}
	</section>
	<section class="mt-6 min-w-0 rounded-2xl border border-surface-300-700 p-6" aria-labelledby="account-reset-history-heading">
		<h2 id="account-reset-history-heading" class="text-reflow text-xl font-semibold">Reset reading history</h2>
		<p class="text-reflow mt-1 text-sm text-surface-700-300">Clear your read books, imported shelf history, curation feedback, derived candidate scores, and recommendation decision evidence, disconnect automatic Goodreads RSS polling, and queue fresh recommendations while keeping your Shortlist, login account, configured sources, and profile backup snapshots.</p>
		{#if formSuccessBanner(form, 'resetHistory')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'resetHistory')}</p>
		{/if}
		<form method="POST" action="?/resetHistory" {@attach fromAction(enhanceValidatedForm, () => accountEnhanceOptions)} class="mt-5 grid min-w-0 gap-4">
			<ProfileField profileId={data.user?.profile_id} />
			{#if data.methods.password_enabled}
				<FormField
					id="reset-history-current-password"
					label="Current password"
					srLabel="to reset your reading history"
					error={fieldError(form, 'resetHistory', 'current_password')}
					class="grid min-w-0 gap-2"
					labelClass="text-reflow block text-sm font-medium text-surface-800-200"
					errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
				>
					{#snippet children(field)}
						<input {...field} class="input" type="password" name="current_password" autocomplete="current-password" required />
					{/snippet}
				</FormField>
			{:else if recentAuthVerified}
				<p class="text-reflow text-xs text-surface-700-300">Single sign-on confirmed for the next 10 minutes.</p>
			{:else}
				<div class="grid min-w-0 justify-items-start gap-2">
					<p class="text-reflow text-xs text-surface-700-300">Confirm with single sign-on within 10 minutes before resetting your reading history.</p>
					{#if data.oidcEnabled}
						<a class="btn btn-sm btn-reflow preset-tonal-primary" href={stepUpEnrollOidcHref}>Confirm with SSO</a>
					{/if}
				</div>
			{/if}
			<FormField
				id="reset-history-confirm"
				label="Confirmation"
				srLabel="to reset your reading history"
				hint="Type RESET in uppercase to confirm."
				error={fieldError(form, 'resetHistory', 'confirm')}
				class="grid min-w-0 gap-2"
				labelClass="text-reflow block text-sm font-medium text-surface-800-200"
				hintClass="text-reflow text-xs leading-5 text-surface-700-300"
				errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
			>
				{#snippet children(field)}
					<input {...field} class="input" name="confirm" autocomplete="off" pattern="RESET" title="Type RESET in uppercase to confirm." required />
				{/snippet}
			</FormField>
			<PasswordActionAlert {form} formId="resetHistory" />
			<button class="btn btn-reflow preset-tonal-error justify-self-start" type="submit">Reset reading history</button>
		</form>
	</section>
	<section class="mt-6 min-w-0 rounded-2xl border border-error-500/40 p-6" aria-labelledby="account-delete-heading">
		<h2 id="account-delete-heading" class="text-reflow text-xl font-semibold">Delete account</h2>
		<p class="text-reflow mt-1 text-sm text-surface-700-300">Permanently erase this account, connected SSO identities, active sessions, API tokens, personal profile database, encryption key, and profile backup snapshots. This cannot be undone.</p>
		<form
			method="POST"
			action="?/deleteAccount"
			{@attach fromAction(enhanceValidatedForm, () => deleteAccountEnhanceOptions)}
			class="mt-5 grid min-w-0 gap-4"
		>
			<ProfileField profileId={data.user?.profile_id} />
			{#if data.methods.password_enabled}
				<FormField
					id="delete-account-current-password"
					label="Current password"
					srLabel="to delete your account"
					error={fieldError(form, 'deleteAccount', 'current_password')}
					class="grid min-w-0 gap-2"
					labelClass="text-reflow block text-sm font-medium text-surface-800-200"
					errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
				>
					{#snippet children(field)}
						<input {...field} class="input" type="password" name="current_password" autocomplete="current-password" required />
					{/snippet}
				</FormField>
			{:else if recentAuthVerified}
				<p class="text-reflow text-xs text-surface-700-300">Single sign-on confirmed for the next 10 minutes.</p>
			{:else}
				<div class="grid min-w-0 justify-items-start gap-2">
					<p class="text-reflow text-xs text-surface-700-300">Confirm with single sign-on within 10 minutes before deleting this account.</p>
					{#if data.oidcEnabled}
						<a class="btn btn-sm btn-reflow preset-tonal-primary" href={stepUpEnrollOidcHref}>Confirm with SSO</a>
					{/if}
				</div>
			{/if}
			<FormField
				id="delete-account-confirm"
				label="Confirmation"
				srLabel="to delete your account"
				hint="Type DELETE in uppercase to confirm."
				error={fieldError(form, 'deleteAccount', 'confirm')}
				class="grid min-w-0 gap-2"
				labelClass="text-reflow block text-sm font-medium text-surface-800-200"
				hintClass="text-reflow text-xs leading-5 text-surface-700-300"
				errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
			>
				{#snippet children(field)}
					<input {...field} class="input" name="confirm" autocomplete="off" pattern="DELETE" title="Type DELETE in uppercase to confirm." required />
				{/snippet}
			</FormField>
			<PasswordActionAlert {form} formId="deleteAccount" />
			<button class="btn btn-reflow preset-filled-error-500 justify-self-start" type="submit">Delete account</button>
		</form>
	</section>
	{#if data.user.role === 'admin'}<a class="btn btn-reflow preset-tonal-surface mt-6" href="/admin">Manage accounts</a>{/if}
	{/if}
</main>
