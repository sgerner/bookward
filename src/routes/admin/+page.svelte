<script lang="ts">
	import { fromAction } from 'svelte/attachments';
	import { Check, Copy, Link2 } from '@lucide/svelte';
	import FormField from '#lib/components/FormField.svelte';
	import InlineAlert from '#lib/components/InlineAlert.svelte';
	import LogoutMenuForm from '#lib/components/LogoutMenuForm.svelte';
	import PasswordActionAlert from '#lib/components/PasswordActionAlert.svelte';
	import ProfileField from '#lib/components/ProfileField.svelte';
	import StatusRegion from '#lib/components/StatusRegion.svelte';
	import { formatWaitDuration } from '#lib/lockout-ui.js';
	import {
		adminFormId,
		enhanceValidatedForm,
		fieldError,
		formErrorBanner,
		formSuccessBanner,
		formValue,
		type EnhanceValidatedFormOptions,
		type StructuredFormState
	} from '#lib/form-errors.js';
	import { buildAccountOidcStartHref, resolveEnrollAlert } from '#lib/oidc-account-state.js';
	import { createLogoutSubmit } from '#lib/reader-form-actions.js';
	import type { ActionData, PageData } from './$types';
	type AdminAccountItem = Omit<
		PageData['accounts'][number],
		'active_session_count' | 'last_active_at'
	> & {
		active_session_count?: number;
		last_active_at?: string | null;
	};
	type AdminPageData = Omit<
		PageData,
		| 'accounts'
		| 'enrollment_verified'
		| 'recent_auth_verified'
		| 'has_oidc_identity'
		| 'enrollConfirmed'
		| 'enrollError'
	> & {
		accounts: AdminAccountItem[];
		enrollment_verified?: PageData['enrollment_verified'];
		recent_auth_verified?: PageData['recent_auth_verified'];
		has_oidc_identity?: PageData['has_oidc_identity'];
		enrollConfirmed?: PageData['enrollConfirmed'];
		enrollError?: PageData['enrollError'];
	};
	type AdminAccountSession = {
		session_id: string;
		client_label: string;
		auth_method: 'password' | 'oidc';
		ip_prefix: string;
		created_at: string;
		last_seen_at: string;
		idle_expires_at: string;
		absolute_expires_at: string;
		is_current?: boolean;
	};
	type AccountSessionsDrawer = {
		open: boolean;
		loading: boolean;
		loaded: boolean;
		error: string;
		sessions: AdminAccountSession[];
	};
	let { data, form: serverForm }: { data: AdminPageData; form: ActionData } = $props();
	let hookForm = $state<{ base: ActionData; state: NonNullable<StructuredFormState> } | null>(null);
	const form = $derived(hookForm && hookForm.base === serverForm ? hookForm.state : serverForm);
	const setHookFormError = (next: NonNullable<StructuredFormState> | null) => {
		hookForm = next ? { base: serverForm, state: next } : null;
	};
	let sessionDrawers = $state<Record<string, AccountSessionsDrawer>>({});
	let stepUpOverride = $state<{ base: boolean; value: boolean } | null>(null);
	const serverRecentAuthVerified = $derived(
		Boolean(data.recent_auth_verified ?? data.enrollment_verified)
	);
	const recentAuthVerified = $derived(
		stepUpOverride && stepUpOverride.base === serverRecentAuthVerified
			? stepUpOverride.value
			: serverRecentAuthVerified
	);

	function sessionAuthMethodLabel(method: string): string {
		return method === 'oidc' ? 'Single sign-on' : 'Password';
	}

	async function loadAccountSessions(accountId: string) {
		const existing = sessionDrawers[accountId];
		sessionDrawers[accountId] = {
			open: true,
			loading: true,
			loaded: existing?.loaded ?? false,
			error: '',
			sessions: existing?.sessions ?? []
		};
		try {
			const response = await fetch(
				`/api/admin/accounts/${encodeURIComponent(accountId)}/sessions`,
				{
					headers: data.user?.profile_id
						? { 'x-bookward-profile': data.user.profile_id }
						: undefined
				}
			);
			const payload = (await response.json().catch(() => null)) as {
				sessions?: AdminAccountSession[];
				message?: string;
				detail?: string;
			} | null;
			if (!response.ok) {
				const message =
					payload?.message || payload?.detail || 'Active sessions could not be loaded.';
				sessionDrawers[accountId] = {
					...sessionDrawers[accountId],
					loading: false,
					error: message
				};
				return;
			}
			sessionDrawers[accountId] = {
				...sessionDrawers[accountId],
				loading: false,
				loaded: true,
				error: '',
				sessions: Array.isArray(payload?.sessions) ? payload.sessions : []
			};
		} catch {
			sessionDrawers[accountId] = {
				...sessionDrawers[accountId],
				loading: false,
				error: 'Active sessions could not be loaded.'
			};
		}
	}

	function toggleAccountSessions(accountId: string) {
		const existing = sessionDrawers[accountId];
		if (existing?.open) {
			sessionDrawers[accountId] = { ...existing, open: false };
			return;
		}
		void loadAccountSessions(accountId);
	}

	const adminEnhanceOptions: EnhanceValidatedFormOptions = {
		formId: adminFormId,
		setFormError: setHookFormError,
		onResult: (result) => {
			if (result.type === 'success' && result.data && typeof result.data === 'object') {
				const payload = result.data as Record<string, unknown>;
				if (payload.recentAuthVerified === true) {
					stepUpOverride = { base: serverRecentAuthVerified, value: true };
				}
				const targetAccountId =
					typeof payload.accountId === 'string' ? payload.accountId : '';
				if (targetAccountId && sessionDrawers[targetAccountId]) {
					if (typeof payload.revokedSessionId === 'string') {
						const removedId = payload.revokedSessionId;
						sessionDrawers[targetAccountId] = {
							...sessionDrawers[targetAccountId],
							sessions: sessionDrawers[targetAccountId].sessions.filter(
								(item) => item.session_id !== removedId
							)
						};
						void loadAccountSessions(targetAccountId);
					} else if (payload.revokedAll === true) {
						sessionDrawers[targetAccountId] = {
							...sessionDrawers[targetAccountId],
							sessions: []
						};
						void loadAccountSessions(targetAccountId);
					}
				}
			} else if (result.type === 'failure' && result.status === 401) {
				const payload = (result.data ?? {}) as Record<string, unknown>;
				const failedFormId = typeof payload.formId === 'string' ? payload.formId : '';
				if (
					failedFormId.startsWith('revokeUserSession-') ||
					failedFormId.startsWith('revokeAllUserSessions-')
				) {
					stepUpOverride = { base: serverRecentAuthVerified, value: false };
				}
			}
		}
	};
	const backupTime = new Intl.DateTimeFormat('en', {
		dateStyle: 'medium',
		timeStyle: 'short',
		timeZone: 'UTC'
	});
	function formatUtcTime(raw: string | null | undefined): string {
		if (!raw) return '';
		const parsed = new Date(raw);
		if (Number.isNaN(parsed.getTime())) return raw;
		return `${backupTime.format(parsed)} UTC`;
	}

	let copiedUrl = $state('');
	let copyError = $state('');
	let copyStatusMessage = $state('');
	let copyStatusSeq = $state(0);
	async function copySetupLink(linkUrl: string, linkType: 'invite' | 'reset') {
		copyError = '';
		try {
			await navigator.clipboard.writeText(linkUrl);
			copiedUrl = linkUrl;
			copyStatusMessage =
				linkType === 'reset'
					? 'Reset link copied to clipboard.'
					: 'Setup link copied to clipboard.';
			copyStatusSeq += 1;
		} catch {
			copyStatusMessage = '';
			copyError = 'Could not copy automatically. Select the link field and copy it manually.';
		}
	}

	type SetupLinkCard = {
		url: string;
		expiresAt: string;
		purpose: 'invite' | 'reset';
		accountId: string;
		username: string;
		isLocalhost: boolean;
	};

	function formSetupLink(targetForm: StructuredFormState, expectedFormId: string): SetupLinkCard | null {
		if (!targetForm || targetForm.error || targetForm.formId !== expectedFormId) return null;
		const candidate = (targetForm as { setupLink?: SetupLinkCard }).setupLink;
		return candidate && typeof candidate.url === 'string' && candidate.url ? candidate : null;
	}

	const createdSetupLink = $derived(formSetupLink(form, 'create'));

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

	const enrollAlert = $derived(resolveEnrollAlert(data.enrollError, 'admin'));

	function formatBackupBytes(bytes: number) {
		const safe = Math.max(0, Number(bytes ?? 0));
		if (safe === 0) return '0 KB';
		if (safe < 1024 * 1024) return `${Math.max(1, Math.round(safe / 1024))} KB`;
		return `${(safe / (1024 * 1024)).toFixed(1)} MB`;
	}

	const accountsSectionError = $derived.by(() => {
		if (
			!form?.error ||
			!form.formId ||
			form.formId === 'create' ||
			form.formId === 'createAuthBackup'
		)
			return undefined;
		const renderedInRow = data.accounts.some(
			(account) =>
				form.formId === `setStatus-${account.id}` ||
				form.formId === `unlock-${account.id}` ||
				form.formId === `setRole-${account.id}` ||
				(account.id !== data.current_user_id &&
					(form.formId === `resetPassword-${account.id}` ||
						form.formId === `generateSetupLink-${account.id}` ||
						form.formId === `revokeSetupLink-${account.id}` ||
						form.formId === `deleteAccount-${account.id}` ||
						form.formId === `revokeUserSession-${account.id}` ||
						form.formId === `revokeAllUserSessions-${account.id}` ||
						form.formId === `confirmReauth-${account.id}`))
		);
		if (renderedInRow) return undefined;
		return typeof form.message === 'string' && form.message.trim() ? form.message.trim() : undefined;
	});

	const unattachedProfiles = $derived.by(() => {
		const byId = new Map<
			string,
			{
				profile_id: string;
				profile_display_name?: string;
				profile_status?: string;
				has_restore_journal?: boolean;
				has_recovery_hold?: boolean;
			}
		>();
		for (const item of data.unattached_fenced_profiles ?? []) {
			if (!item?.profile_id) continue;
			byId.set(item.profile_id, { ...item });
		}
		for (const item of data.unattached_held_profiles ?? []) {
			if (!item?.profile_id) continue;
			const prev = byId.get(item.profile_id);
			byId.set(item.profile_id, {
				...prev,
				...item,
				has_restore_journal: Boolean(prev?.has_restore_journal || item.has_restore_journal),
				has_recovery_hold: Boolean(prev?.has_recovery_hold || item.has_recovery_hold)
			});
		}
		return [...byId.values()];
	});
</script>

<svelte:head><title>Manage accounts · Bookward</title></svelte:head>

<a href="#main-content" class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500">Skip to content</a>
<main id="main-content" tabindex="-1" class="mx-auto max-w-4xl px-4 py-10 sm:px-6">
	<StatusRegion
		message={copyStatusMessage}
		immediate
		announceOnMount
		contextKey={String(copyStatusSeq)}
	/>
	<div class="flex flex-wrap items-center justify-between gap-3">
		<a href="/" class="inline-flex min-h-11 items-center text-primary-600-400">← Bookward</a>
		<LogoutMenuForm
			inline
			profileId={data.user?.profile_id}
			pending={logoutPending}
			onSubmit={submitLogout}
		/>
	</div>
	{#if logoutError}
		<InlineAlert tone="error" class="mt-4" message={logoutError} />
	{/if}
	<h1 class="text-reflow mt-6 text-3xl font-semibold">Manage accounts</h1>
	<p class="text-reflow mt-2 text-surface-700-300">Each account opens one private profile. Existing data stays with the original administrator profile.</p>
	{#if enrollAlert}
		<InlineAlert tone={enrollAlert.tone} class="mt-5" message={enrollAlert.message} />
	{:else if data.enrollConfirmed}
		<p class="text-reflow mt-5 rounded-xl p-4 text-sm preset-tonal-success" role="status">Single sign-on confirmed for the next 10 minutes.</p>
	{/if}
	<section class="mt-8 min-w-0 rounded-2xl border border-surface-300-700 p-6" aria-labelledby="admin-create-account-heading">
		<h2 id="admin-create-account-heading" class="text-reflow text-xl font-semibold">Create an account</h2>
		<p class="text-reflow mt-1 text-sm text-surface-700-300">Create a reader profile and share a single-use 24-hour setup link so they can choose their own password.</p>
		{#if formSuccessBanner(form, 'create')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'create')}</p>
		{/if}
		{#if createdSetupLink}
			<div class="mt-4 grid min-w-0 gap-3 rounded-xl border border-primary-500/30 bg-surface-100-900/70 p-4" role="region" aria-label={`Setup link for ${createdSetupLink.username}`}>
				<div class="flex min-w-0 flex-wrap items-center justify-between gap-2">
					<p class="text-reflow inline-flex items-center gap-2 text-sm font-semibold text-surface-950-50">
						<Link2 size={16} aria-hidden="true" />
						Single-use setup link for {createdSetupLink.username}
					</p>
					<span class="text-reflow text-xs text-surface-700-300">Expires {formatUtcTime(createdSetupLink.expiresAt)}</span>
				</div>
				<div class="flex min-w-0 flex-wrap items-center gap-2">
					<input
						type="text"
						readonly
						value={createdSetupLink.url}
						aria-label={`Single-use setup link for ${createdSetupLink.username}`}
						class="input url-reflow min-w-0 flex-1 font-mono text-xs select-all"
					/>
					<button
						type="button"
						class="btn btn-sm btn-reflow preset-filled-primary-500"
						onclick={() => copySetupLink(createdSetupLink.url, createdSetupLink.purpose)}
					>
						{#if copiedUrl === createdSetupLink.url}
							<Check size={15} aria-hidden="true" /> Copied
						{:else}
							<Copy size={15} aria-hidden="true" /> Copy link
						{/if}
					</button>
					{#if createdSetupLink.accountId}
						<form method="POST" action="?/revokeSetupLink" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)}>
							<ProfileField profileId={data.user?.profile_id} />
							<input type="hidden" name="account_id" value={createdSetupLink.accountId} />
							<button class="btn btn-sm btn-reflow preset-tonal-error" type="submit">Revoke link</button>
						</form>
					{/if}
				</div>
				{#if copyError}
					<p class="text-reflow text-xs text-error-600-400" role="alert">{copyError}</p>
				{/if}
				{#if createdSetupLink.isLocalhost}
					<InlineAlert
						tone="warning"
						message="This link uses a localhost or loopback address and will only work on this device. Set AFTERWORD_PUBLIC_URL to your Bookward address so household members can open it."
					/>
				{/if}
			</div>
		{/if}
		<form method="POST" action="?/create" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)} class="mt-5 grid min-w-0 items-start gap-4 sm:grid-cols-3">
			<ProfileField profileId={data.user?.profile_id} />
			<FormField
				id="create-username"
				label="Username"
				error={fieldError(form, 'create', 'username')}
				class="grid min-w-0 gap-2"
				labelClass="text-reflow block text-sm font-medium text-surface-800-200"
				errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
			>
				{#snippet children(field)}
					<input
						{...field}
						class="input"
						name="username"
						value={formValue(form, 'create', 'username')}
						autocomplete="off"
						maxlength="160"
						required
					/>
				{/snippet}
			</FormField>
			<FormField
				id="create-display-name"
				label="Display name"
				error={fieldError(form, 'create', 'display_name')}
				class="grid min-w-0 gap-2"
				labelClass="text-reflow block text-sm font-medium text-surface-800-200"
				errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
			>
				{#snippet children(field)}
					<input
						{...field}
						class="input"
						name="display_name"
						value={formValue(form, 'create', 'display_name')}
						maxlength="160"
					/>
				{/snippet}
			</FormField>
			<FormField
				id="create-role"
				label="Role"
				error={fieldError(form, 'create', 'role')}
				class="grid min-w-0 gap-2"
				labelClass="text-reflow block text-sm font-medium text-surface-800-200"
				errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
			>
				{#snippet children(field)}
					<select {...field} class="select" name="role">
						<option value="user" selected={formValue(form, 'create', 'role') !== 'admin'}>User</option>
						<option value="admin" selected={formValue(form, 'create', 'role') === 'admin'}>Administrator</option>
					</select>
				{/snippet}
			</FormField>
			{#if formErrorBanner(form, 'create')}
				<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-error sm:col-span-3" role="alert">{formErrorBanner(form, 'create')}</p>
			{/if}
			<button class="btn btn-reflow preset-filled-primary-500 justify-self-start sm:col-span-3" type="submit">Create profile</button>
		</form>
	</section>
	<section class="mt-8 grid min-w-0 gap-4" aria-labelledby="admin-accounts-heading">
		<h2 id="admin-accounts-heading" class="text-reflow text-xl font-semibold">Accounts</h2>
		{#if formSuccessBanner(form, 'deleteAccount')}
			<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'deleteAccount')}</p>
		{/if}
		{#if accountsSectionError}
			<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-error" role="alert">{accountsSectionError}</p>
		{/if}
		{#each data.accounts as account}
			{const hasLocalUsername = $derived(account.has_local_username ?? !account.username.trim().toLowerCase().startsWith('oidc:'))}
			{const hasPassword = $derived(account.has_password !== false)}
			{const loginLabel = $derived(hasLocalUsername ? account.username : 'SSO-only')}
			{const headingLabel = $derived(account.display_name || loginLabel)}
			{const accountHeadingId = $derived(`account-heading-${account.id}`)}
			{const lockedCount = $derived(account.locked_bucket_count ?? 0)}
			{const failedCount = $derived(account.recent_failed_attempts ?? 0)}
			{const statusFormId = $derived(`setStatus-${account.id}`)}
			{const unlockFormId = $derived(`unlock-${account.id}`)}
			{const roleFormId = $derived(`setRole-${account.id}`)}
			{const nextRole = $derived(account.role === 'admin' ? 'user' : 'admin')}
			{const demoteConfirmTarget = $derived(hasLocalUsername ? account.username : account.display_name.trim() || 'DEMOTE')}
			{const roleHasError = $derived(Boolean(
				fieldError(form, roleFormId, 'current_password') ||
					fieldError(form, roleFormId, 'confirm_username') ||
					formErrorBanner(form, roleFormId)
			))}
			{const roleRateLimited = $derived(Boolean(
				form && form.formId === roleFormId && 'rateLimited' in form && form.rateLimited
			))}
			{const resetFormId = $derived(`resetPassword-${account.id}`)}
			{const generateLinkFormId = $derived(`generateSetupLink-${account.id}`)}
			{const generateLinkHasError = $derived(Boolean(
				fieldError(form, generateLinkFormId, 'current_password') ||
					formErrorBanner(form, generateLinkFormId)
			))}
			{const generateLinkRateLimited = $derived(Boolean(
				form && form.formId === generateLinkFormId && 'rateLimited' in form && form.rateLimited
			))}
			{const revokeLinkFormId = $derived(`revokeSetupLink-${account.id}`)}
			{const rowSetupLink = $derived(formSetupLink(form, generateLinkFormId))}
			{const pendingLink = $derived(account.pending_setup_link ?? null)}
			{const deleteFormId = $derived(`deleteAccount-${account.id}`)}
			{const deleteHasError = $derived(Boolean(
				fieldError(form, deleteFormId, 'current_password') ||
					fieldError(form, deleteFormId, 'confirm_username') ||
					formErrorBanner(form, deleteFormId)
			))}
			{const deleteRateLimited = $derived(Boolean(
				form && form.formId === deleteFormId && 'rateLimited' in form && form.rateLimited
			))}
			{const revokeSessionFormId = $derived(`revokeUserSession-${account.id}`)}
			{const revokeAllFormId = $derived(`revokeAllUserSessions-${account.id}`)}
			{const confirmReauthFormId = $derived(`confirmReauth-${account.id}`)}
			{const activeSessionCount = $derived(account.active_session_count ?? 0)}
			{const sessionsDrawer = $derived(sessionDrawers[account.id])}
			{const sessionsPanelId = $derived(`sessions-panel-${account.id}`)}
			{const sessionsOpen = $derived(Boolean(
				sessionsDrawer?.open ||
					(account.id !== data.current_user_id &&
						(form?.formId === revokeSessionFormId ||
							form?.formId === revokeAllFormId ||
							form?.formId === confirmReauthFormId))
			))}
			<article class="min-w-0 rounded-2xl border border-surface-300-700 p-5" aria-labelledby={accountHeadingId}>
				<div class="flex min-w-0 flex-wrap items-start justify-between gap-4">
					<div class="min-w-0">
						<div class="flex min-w-0 flex-wrap items-center gap-2">
							<h3 id={accountHeadingId} class="text-reflow font-semibold">{headingLabel}</h3>
							{#if account.has_restore_journal}
								<span class="badge text-reflow max-w-full whitespace-normal leading-tight preset-tonal-warning">Restore fenced</span>
							{/if}
							{#if account.has_recovery_hold}
								<span class="badge preset-tonal-warning">Recovery hold</span>
							{/if}
							{#if pendingLink}
								<span class="badge text-reflow max-w-full whitespace-normal leading-tight preset-tonal-primary">
									{pendingLink.purpose === 'invite' ? 'Pending invite link' : 'Pending reset link'}
								</span>
							{/if}
							{#if lockedCount > 0}
								<span class="badge max-w-full whitespace-normal text-left leading-tight preset-tonal-warning">
									<span class="text-reflow">Rate-limited ({lockedCount} {lockedCount === 1 ? 'source' : 'sources'} <span aria-hidden="true">·</span> {formatWaitDuration(account.lockout_retry_after_seconds)} left)</span>
								</span>
							{/if}
						</div>
						<p class="text-reflow text-sm text-surface-700-300">
							{loginLabel} <span aria-hidden="true">·</span> {account.role} <span aria-hidden="true">·</span> {account.status}{#if account.profile_id}{' '}<span aria-hidden="true">·</span> Profile ID: {account.profile_id}{/if}{' '}<span aria-hidden="true">·</span> {activeSessionCount} {activeSessionCount === 1 ? 'active session' : 'active sessions'}{' '}<span aria-hidden="true">·</span> {#if account.last_active_at}Last active {formatUtcTime(account.last_active_at)}{:else}Never signed in{/if}{#if failedCount > 0}{' '}<span aria-hidden="true">·</span> {failedCount} recent failed sign-in attempt{failedCount === 1 ? '' : 's'}{/if}
						</p>
						{#if account.has_recovery_hold}
							<p class="url-reflow mt-1.5 font-mono text-xs text-surface-600-400 select-all">
								Release on host CLI: python -m afterword_engine.auth_admin release-hold {account.profile_id} --confirm
							</p>
						{/if}
					</div>
					<div class="flex min-w-0 max-w-full flex-wrap items-start gap-2">
						{#if account.id !== data.current_user_id}
							<button
								type="button"
								class="btn btn-sm btn-reflow {sessionsOpen ? 'preset-tonal-primary' : 'preset-tonal-surface'}"
								aria-expanded={sessionsOpen}
								aria-controls={sessionsPanelId}
								aria-label={`Sessions (${activeSessionCount}) for ${headingLabel}`}
								onclick={() => toggleAccountSessions(account.id)}
							>
								Sessions ({activeSessionCount})
							</button>
						{/if}
						<form method="POST" action="?/unlock" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)} class="min-w-0 max-w-full">
							<ProfileField profileId={data.user?.profile_id} />
							<input type="hidden" name="account_id" value={account.id} />
							<button
								class="btn btn-sm btn-reflow {lockedCount > 0 ? 'preset-tonal-warning' : 'preset-tonal-surface'}"
								type="submit"
								aria-label={`Unlock account ${headingLabel}`}
							>
								Unlock
							</button>
						</form>

						<details open={roleHasError} class="max-w-full">
							<summary
								class="btn btn-sm btn-reflow cursor-pointer {nextRole === 'admin' ? 'preset-tonal-primary' : 'preset-tonal-warning'}"
								aria-label={nextRole === 'admin' ? `Promote ${headingLabel} to administrator` : `Demote ${headingLabel} to reader`}
							>
								{nextRole === 'admin' ? 'Make admin' : 'Make reader'}
							</summary>
							<form
								method="POST"
								action="?/setRole"
								{@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)}
								class="mt-3 grid max-w-xs min-w-0 gap-3 rounded-xl border border-surface-300-700 bg-surface-50-900 p-3"
							>
								<ProfileField profileId={data.user?.profile_id} />
								<input type="hidden" name="account_id" value={account.id} />
								<input type="hidden" name="role" value={nextRole} />
								<p class="text-xs text-surface-700-300">
									{#if nextRole === 'admin'}
										Grants account management access while keeping reading history and API tokens intact.
									{:else}
										Removes administrator access and signs out active sessions while keeping reading history and API tokens intact.
									{/if}
								</p>
								{#if data.password_enabled !== false}
									<FormField
										id={`role-password-${account.id}`}
										label="Your password"
										srLabel={`to change role for ${headingLabel}`}
										error={fieldError(form, roleFormId, 'current_password')}
										class="grid min-w-0 gap-1"
										labelClass="block text-xs font-medium text-surface-800-200"
									>
										{#snippet children(field)}
											<input {...field} class="input min-w-0 text-sm" type="password" name="current_password" autocomplete="current-password" required />
										{/snippet}
									</FormField>
								{:else if recentAuthVerified}
									<p class="text-xs text-surface-700-300">Single sign-on confirmed for the next 10 minutes.</p>
								{:else}
									<div class="grid justify-items-start gap-2">
										<p class="text-xs text-surface-700-300">Confirm with single sign-on within 10 minutes before changing account roles.</p>
										<a
											class="btn btn-sm btn-reflow preset-tonal-primary"
											href={buildAccountOidcStartHref('enroll', data.user?.profile_id ?? '', { next: '/admin' })}
										>Confirm with SSO</a>
									</div>
								{/if}
								{#if nextRole === 'user'}
									<FormField
										id={`role-confirm-${account.id}`}
										label={hasLocalUsername ? 'Confirm username' : 'Confirm account'}
										srLabel={`to demote ${headingLabel}`}
										hint={`Type ${demoteConfirmTarget} to confirm.`}
										error={fieldError(form, roleFormId, 'confirm_username')}
										class="grid min-w-0 gap-1"
										labelClass="block text-xs font-medium text-surface-800-200"
									>
										{#snippet children(field)}
											<input {...field} class="input min-w-0 text-sm" name="confirm_username" autocomplete="off" required />
										{/snippet}
									</FormField>
								{/if}
								{#if formErrorBanner(form, roleFormId)}
									<p class="rounded-xl p-2 text-xs {roleRateLimited ? 'preset-tonal-warning' : 'preset-tonal-error'}" role="alert">{formErrorBanner(form, roleFormId)}</p>
								{/if}
								<button
									class="btn btn-sm btn-reflow {nextRole === 'admin' ? 'preset-filled-primary-500' : 'preset-filled-warning-500'} justify-self-start"
									type="submit"
									aria-label={nextRole === 'admin' ? `Confirm promoting ${headingLabel} to administrator` : `Confirm demoting ${headingLabel} to reader`}
								>
									{nextRole === 'admin' ? 'Promote to admin' : 'Demote to reader'}
								</button>
							</form>
						</details>

						{#if account.id !== data.current_user_id}
							{const confirmTarget = $derived(hasLocalUsername ? account.username : account.display_name.trim() || 'DELETE')}
							<form method="POST" action="?/setStatus" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)} class="min-w-0 max-w-full">
								<ProfileField profileId={data.user?.profile_id} /><input type="hidden" name="account_id" value={account.id} /><input type="hidden" name="status" value={account.status === 'active' ? 'disabled' : 'active'} /><button class="btn btn-sm btn-reflow {account.status === 'active' ? 'preset-tonal-error' : 'preset-tonal-success'}" type="submit" aria-label={`${account.status === 'active' ? 'Disable' : 'Enable'} account ${headingLabel}`}>{account.status === 'active' ? 'Disable' : 'Enable'}</button>
							</form>
							<details open={deleteHasError} class="min-w-0 max-w-full">
								<summary class="btn btn-sm btn-reflow cursor-pointer preset-tonal-error" aria-label={`Delete account ${headingLabel}`}>Delete</summary>
								<form method="POST" action="?/deleteAccount" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)} class="mt-3 grid max-w-xs min-w-0 gap-3 rounded-xl border border-surface-300-700 bg-surface-50-900 p-3">
									<ProfileField profileId={data.user?.profile_id} />
									<input type="hidden" name="account_id" value={account.id} />
									<p class="text-reflow text-xs text-surface-700-300">Permanently removes this login, profile database, encryption key, and snapshots.</p>
									{#if data.password_enabled !== false}
										<FormField
											id={`delete-password-${account.id}`}
											label="Your password"
											srLabel={`to delete ${headingLabel}`}
											error={fieldError(form, deleteFormId, 'current_password')}
											class="grid min-w-0 gap-1"
											labelClass="text-reflow block text-xs font-medium text-surface-800-200"
											errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
										>
											{#snippet children(field)}
												<input {...field} class="input min-w-0 text-sm" type="password" name="current_password" autocomplete="current-password" required />
											{/snippet}
										</FormField>
									{:else if recentAuthVerified}
										<p class="text-reflow text-xs text-surface-700-300">Single sign-on confirmed for the next 10 minutes.</p>
									{:else}
										<div class="grid min-w-0 justify-items-start gap-2">
											<p class="text-reflow text-xs text-surface-700-300">Confirm with single sign-on within 10 minutes before deleting an account.</p>
											<a
												class="btn btn-sm btn-reflow preset-tonal-primary"
												href={buildAccountOidcStartHref('enroll', data.user?.profile_id ?? '', { next: '/admin' })}
											>Confirm with SSO</a>
										</div>
									{/if}
									<FormField
										id={`delete-confirm-${account.id}`}
										label={hasLocalUsername ? 'Confirm username' : 'Confirm account'}
										srLabel={`for ${headingLabel}`}
										hint={`Type ${confirmTarget} to confirm.`}
										error={fieldError(form, deleteFormId, 'confirm_username')}
										class="grid min-w-0 gap-1"
										labelClass="text-reflow block text-xs font-medium text-surface-800-200"
										hintClass="text-reflow text-xs leading-5 text-surface-700-300"
										errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
									>
										{#snippet children(field)}
											<input {...field} class="input min-w-0 text-sm" name="confirm_username" autocomplete="off" required />
										{/snippet}
									</FormField>
									{#if formErrorBanner(form, deleteFormId)}
										<p class="text-reflow rounded-xl p-2 text-xs {deleteRateLimited ? 'preset-tonal-warning' : 'preset-tonal-error'}" role="alert">{formErrorBanner(form, deleteFormId)}</p>
									{/if}
									<button class="btn btn-sm btn-reflow preset-filled-error-500 justify-self-start" type="submit" aria-label={`Confirm deleting account ${headingLabel}`}>Delete permanently</button>
								</form>
							</details>
						{:else}
							<a class="btn btn-sm btn-reflow preset-tonal-surface" href="/account">Account settings</a>
						{/if}
					</div>
				</div>
				{#if formSuccessBanner(form, unlockFormId)}
					<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, unlockFormId)}</p>
				{/if}
				{#if formErrorBanner(form, unlockFormId)}
					<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, unlockFormId)}</p>
				{/if}
				{#if formSuccessBanner(form, statusFormId)}
					<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, statusFormId)}</p>
				{/if}
				{#if formErrorBanner(form, statusFormId)}
					<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, statusFormId)}</p>
				{/if}
				{#if formSuccessBanner(form, roleFormId)}
					<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, roleFormId)}</p>
				{/if}
				{#if account.id !== data.current_user_id}
					{#if sessionsOpen}
						<div
							id={sessionsPanelId}
							class="mt-4 grid min-w-0 gap-3 border-t border-surface-300-700/40 pt-4"
							role="region"
							aria-label={`Active sessions for ${headingLabel}`}
						>
							{#if formSuccessBanner(form, confirmReauthFormId)}
								<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, confirmReauthFormId)}</p>
							{/if}
							{#if formSuccessBanner(form, revokeSessionFormId)}
								<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, revokeSessionFormId)}</p>
							{/if}
							{#if formSuccessBanner(form, revokeAllFormId)}
								<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, revokeAllFormId)}</p>
							{/if}
							{#if formErrorBanner(form, revokeSessionFormId)}
								<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, revokeSessionFormId)}</p>
							{/if}
							{#if formErrorBanner(form, revokeAllFormId)}
								<p class="text-reflow rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, revokeAllFormId)}</p>
							{/if}

							{#if recentAuthVerified}
								<div class="flex min-w-0 flex-wrap items-center justify-between gap-2">
									<p class="text-reflow text-xs text-surface-700-300">
										Recent authentication active for 10 minutes
									</p>
									{#if (sessionsDrawer?.sessions.length ?? 0) > 0 || (!sessionsDrawer?.loaded && activeSessionCount > 0)}
										<form method="POST" action="?/revokeAllUserSessions" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)} class="min-w-0 max-w-full">
											<ProfileField profileId={data.user?.profile_id} />
											<input type="hidden" name="account_id" value={account.id} />
											<button
												class="btn btn-sm btn-reflow preset-tonal-error"
												type="submit"
												aria-label={`Sign out all sessions for ${headingLabel}`}
											>
												Sign out all sessions
											</button>
										</form>
									{/if}
								</div>
							{:else if data.password_enabled !== false}
								<form
									method="POST"
									action="?/confirmReauth"
									{@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)}
									class="grid min-w-0 gap-3 rounded-xl border border-surface-300-700 bg-surface-50-900 p-3"
								>
									<ProfileField profileId={data.user?.profile_id} />
									<input type="hidden" name="account_id" value={account.id} />
									<p class="text-reflow text-xs text-surface-700-300">
										Confirm your password once to sign out user sessions for the next 10 minutes.
									</p>
									<div class="flex min-w-0 flex-wrap items-end gap-2">
										<FormField
											id={`reauth-password-${account.id}`}
											label="Your password"
											srLabel={`to sign out sessions for ${headingLabel}`}
											error={fieldError(form, confirmReauthFormId, 'current_password')}
											class="grid min-w-0 flex-1 gap-1"
											labelClass="text-reflow block text-xs font-medium text-surface-800-200"
											errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
										>
											{#snippet children(field)}
												<input
													{...field}
													class="input min-w-0 text-sm"
													type="password"
													name="current_password"
													autocomplete="current-password"
													required
												/>
											{/snippet}
										</FormField>
										<button
											class="btn btn-sm btn-reflow preset-tonal-primary"
											type="submit"
											aria-label={`Confirm password to sign out sessions for ${headingLabel}`}
										>
											Confirm password
										</button>
										{#if data.has_oidc_identity}
											<a
												class="btn btn-sm btn-reflow preset-tonal-surface"
												href={buildAccountOidcStartHref('enroll', data.user?.profile_id ?? '', { next: '/admin' })}
											>
												Confirm with SSO
											</a>
										{/if}
									</div>
									<PasswordActionAlert {form} formId={confirmReauthFormId} />
								</form>
							{:else}
								<div class="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-xl border border-surface-300-700 bg-surface-50-900 p-3">
									<p class="text-reflow text-xs text-surface-700-300">
										Confirm with single sign-on within 10 minutes before signing out user sessions.
									</p>
									<a
										class="btn btn-sm btn-reflow preset-tonal-primary"
										href={buildAccountOidcStartHref('enroll', data.user?.profile_id ?? '', { next: '/admin' })}
									>
										Confirm with SSO
									</a>
								</div>
							{/if}

							{#if sessionsDrawer?.loading}
								<p class="text-reflow text-xs text-surface-700-300" role="status">
									Loading active sessions…
								</p>
							{:else if sessionsDrawer?.error}
								<div class="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-xl p-3 text-sm preset-tonal-error" role="alert">
									<span class="text-reflow">{sessionsDrawer.error}</span>
									<button
										type="button"
										class="btn btn-sm btn-reflow preset-tonal-surface"
										aria-label={`Retry loading sessions for ${headingLabel}`}
										onclick={() => void loadAccountSessions(account.id)}
									>
										Retry
									</button>
								</div>
							{:else if sessionsDrawer?.loaded}
								{#if sessionsDrawer.sessions.length > 0}
									<div class="grid min-w-0 gap-2">
										{#each sessionsDrawer.sessions as session (session.session_id)}
											<div class="flex min-w-0 flex-wrap items-start justify-between gap-3 rounded-xl border border-surface-300-700/60 bg-surface-100-800/70 px-4 py-3">
												<div class="grid min-w-0 gap-0.5">
													<p class="text-reflow text-sm font-semibold">{session.client_label}</p>
													<p class="text-reflow text-xs text-surface-700-300">
														{sessionAuthMethodLabel(session.auth_method)}{#if session.ip_prefix}{' '}<span aria-hidden="true">·</span> Network <code class="url-reflow font-mono text-xs">{session.ip_prefix}</code>{/if}
													</p>
													<p class="text-reflow text-xs text-surface-600-400">
														Signed in {formatUtcTime(session.created_at)} <span aria-hidden="true">·</span> Last active {formatUtcTime(session.last_seen_at)}
													</p>
												</div>
												<form
													method="POST"
													action="?/revokeUserSession"
													{@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)}
													class="min-w-0 max-w-full self-start sm:self-center"
												>
													<ProfileField profileId={data.user?.profile_id} />
													<input type="hidden" name="account_id" value={account.id} />
													<input type="hidden" name="session_id" value={session.session_id} />
													<button
														class="btn btn-sm btn-reflow preset-tonal-error"
														type="submit"
														disabled={!recentAuthVerified}
														aria-label={`Sign out ${session.client_label} for ${headingLabel}`}
													>
														Sign out
													</button>
												</form>
											</div>
										{/each}
									</div>
								{:else}
									<p class="text-reflow text-xs text-surface-700-300">
										No active sessions for this account.
									</p>
								{/if}
							{/if}
						</div>
					{/if}
					{#if formSuccessBanner(form, resetFormId)}
						<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, resetFormId)}</p>
					{/if}
					{#if formSuccessBanner(form, generateLinkFormId)}
						<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, generateLinkFormId)}</p>
					{/if}
					{#if formSuccessBanner(form, revokeLinkFormId)}
						<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, revokeLinkFormId)}</p>
					{/if}
					{#if hasLocalUsername}
						<div class="mt-4 flex min-w-0 flex-wrap items-start justify-between gap-3 border-t border-surface-300-700/40 pt-4">
							<div class="min-w-0">
								{#if pendingLink}
									<p class="text-reflow text-xs text-surface-700-300">
										Active {pendingLink.purpose === 'invite' ? 'invite' : 'reset'} link expires {formatUtcTime(pendingLink.expires_at)}.
									</p>
								{:else if !hasPassword}
									<p class="text-reflow text-xs text-surface-700-300">
										Reissue a single-use 24-hour invite link so this reader can set their initial password.
									</p>
								{:else}
									<p class="text-reflow text-xs text-surface-700-300">
										Generate a single-use 24-hour link to let this reader set a new password. Active sessions will be signed out.
									</p>
								{/if}
							</div>
							<div class="flex min-w-0 max-w-full flex-wrap items-start gap-2">
								<details open={generateLinkHasError} class="min-w-0 max-w-full">
									<summary
										class="btn btn-sm btn-reflow cursor-pointer preset-tonal-surface"
										aria-label={hasPassword ? `Generate reset link for ${headingLabel}` : `Reissue invite link for ${headingLabel}`}
									>
										{hasPassword ? 'Generate reset link' : 'Reissue invite link'}
									</summary>
									<form
										method="POST"
										action="?/generateSetupLink"
										{@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)}
										class="mt-3 grid max-w-xs min-w-0 gap-3 rounded-xl border border-surface-300-700 bg-surface-50-900 p-3"
									>
										<ProfileField profileId={data.user?.profile_id} />
										<input type="hidden" name="account_id" value={account.id} />
										<p class="text-reflow text-xs text-surface-700-300">
											{#if hasPassword}
												Generates a single-use 24-hour reset link, revokes any prior unused link, and signs out active sessions for this account.
											{:else}
												Generates a fresh single-use 24-hour invite link and revokes any prior unused link so this reader can set their initial password.
											{/if}
										</p>
										{#if hasPassword}
											{#if data.password_enabled !== false}
												<FormField
													id={`setup-link-password-${account.id}`}
													label="Your password"
													srLabel={`to generate a reset link for ${headingLabel}`}
													error={fieldError(form, generateLinkFormId, 'current_password')}
													class="grid min-w-0 gap-1"
													labelClass="text-reflow block text-xs font-medium text-surface-800-200"
													errorClass="text-reflow text-xs font-medium leading-5 text-error-600-400"
												>
													{#snippet children(field)}
														<input {...field} class="input min-w-0 text-sm" type="password" name="current_password" autocomplete="current-password" required />
													{/snippet}
												</FormField>
											{:else if recentAuthVerified}
												<p class="text-reflow text-xs text-surface-700-300">Single sign-on confirmed for the next 10 minutes.</p>
											{:else}
												<div class="grid min-w-0 justify-items-start gap-2">
													<p class="text-reflow text-xs text-surface-700-300">Confirm with single sign-on within 10 minutes before generating a reset link.</p>
													<a
														class="btn btn-sm btn-reflow preset-tonal-primary"
														href={buildAccountOidcStartHref('enroll', data.user?.profile_id ?? '', { next: '/admin' })}
													>Confirm with SSO</a>
												</div>
											{/if}
										{/if}
										{#if formErrorBanner(form, generateLinkFormId)}
											<p class="text-reflow rounded-xl p-2 text-xs {generateLinkRateLimited ? 'preset-tonal-warning' : 'preset-tonal-error'}" role="alert">{formErrorBanner(form, generateLinkFormId)}</p>
										{/if}
										<button
											class="btn btn-sm btn-reflow {hasPassword ? 'preset-filled-warning-500' : 'preset-filled-primary-500'} justify-self-start"
											type="submit"
											aria-label={hasPassword ? `Confirm generating reset link for ${headingLabel}` : `Confirm reissuing invite link for ${headingLabel}`}
										>
											{hasPassword ? 'Generate reset link' : 'Reissue invite link'}
										</button>
									</form>
								</details>
								{#if pendingLink}
									<form method="POST" action="?/revokeSetupLink" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)}>
										<ProfileField profileId={data.user?.profile_id} />
										<input type="hidden" name="account_id" value={account.id} />
										<button class="btn btn-sm btn-reflow preset-tonal-error" type="submit" aria-label={`Revoke setup link for ${headingLabel}`}>
											Revoke link
										</button>
									</form>
								{/if}
							</div>
						</div>
						{#if rowSetupLink}
							{const isRowInvite = $derived(rowSetupLink.purpose === 'invite')}
							<div class="mt-3 grid min-w-0 gap-3 rounded-xl border border-primary-500/30 bg-surface-100-900/70 p-4" role="region" aria-label={isRowInvite ? `Invite link for ${headingLabel}` : `Reset link for ${headingLabel}`}>
								<div class="flex min-w-0 flex-wrap items-center justify-between gap-2">
									<p class="text-reflow inline-flex items-center gap-2 text-sm font-semibold text-surface-950-50">
										<Link2 size={16} aria-hidden="true" />
										{isRowInvite ? 'Single-use invite link' : 'Single-use reset link'}
									</p>
									<span class="text-reflow text-xs text-surface-700-300">Expires {formatUtcTime(rowSetupLink.expiresAt)}</span>
								</div>
								<div class="flex min-w-0 flex-wrap items-center gap-2">
									<input
										type="text"
										readonly
										value={rowSetupLink.url}
										aria-label={isRowInvite ? `Single-use invite link for ${headingLabel}` : `Single-use reset link for ${headingLabel}`}
										class="input url-reflow min-w-0 flex-1 font-mono text-xs select-all"
									/>
									<button
										type="button"
										class="btn btn-sm btn-reflow preset-filled-primary-500"
										onclick={() => copySetupLink(rowSetupLink.url, rowSetupLink.purpose)}
									>
										{#if copiedUrl === rowSetupLink.url}
											<Check size={15} aria-hidden="true" /> Copied
										{:else}
											<Copy size={15} aria-hidden="true" /> Copy link
										{/if}
									</button>
								</div>
								{#if copyError}
									<p class="text-reflow text-xs text-error-600-400" role="alert">{copyError}</p>
								{/if}
								{#if rowSetupLink.isLocalhost}
									<InlineAlert
										tone="warning"
										message="This link uses a localhost or loopback address and will only work on this device. Set AFTERWORD_PUBLIC_URL to your Bookward address so household members can open it."
									/>
								{/if}
							</div>
						{/if}
						{#if formErrorBanner(form, revokeLinkFormId)}
							<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, revokeLinkFormId)}</p>
						{/if}
						{#if formErrorBanner(form, resetFormId)}
							<p class="text-reflow mt-3 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, resetFormId)}</p>
						{/if}
					{:else}
						<div class="mt-4 flex min-w-0 flex-wrap items-center justify-between gap-3 border-t border-surface-300-700/40 pt-4">
							<p class="text-reflow text-xs text-surface-700-300">
								SSO-only — local password reset is unavailable until this reader sets a username in Account settings.
							</p>
							<button class="btn btn-sm btn-reflow preset-tonal-surface" type="button" disabled aria-label={`Generate reset link unavailable for ${headingLabel}`}>Generate reset link</button>
						</div>
					{/if}
				{/if}
			</article>
		{/each}
		{#each unattachedProfiles as profile (profile.profile_id)}
			<article class="min-w-0 rounded-2xl border border-warning-500/40 p-5">
				<div class="min-w-0">
					<div class="flex min-w-0 flex-wrap items-center gap-2">
						<h3 class="url-reflow font-mono font-semibold">Profile {profile.profile_id}</h3>
						{#if profile.has_restore_journal}
							<span class="badge preset-tonal-warning">Restore fenced</span>
						{/if}
						{#if profile.has_recovery_hold}
							<span class="badge preset-tonal-warning">Recovery hold</span>
						{/if}
					</div>
					<p class="text-reflow text-sm text-surface-700-300">
						Unattached profile <span aria-hidden="true">·</span> {profile.profile_status || (profile.has_recovery_hold && !profile.has_restore_journal ? 'unattached' : 'disabled')}
					</p>
					{#if profile.has_recovery_hold}
						<p class="url-reflow mt-1.5 font-mono text-xs text-surface-600-400 select-all">
							Release on host CLI: python -m afterword_engine.auth_admin release-hold {profile.profile_id} --confirm
						</p>
					{/if}
				</div>
			</article>
		{/each}
	</section>
	<section class="mt-8 card preset-tonal-surface p-6" aria-labelledby="admin-backups-heading">
		<div class="flex min-w-0 flex-wrap items-start justify-between gap-4">
			<div class="min-w-0">
				<h2 id="admin-backups-heading" class="text-reflow text-xl font-semibold">Account registry backups</h2>
				<p class="text-reflow mt-1 text-sm text-surface-700-300">
					Protects user logins, role assignments, and profile mappings separately from individual reading databases.
				</p>
			</div>
			<form method="POST" action="?/createAuthBackup" {@attach fromAction(enhanceValidatedForm, () => adminEnhanceOptions)} class="min-w-0 max-w-full">
				<ProfileField profileId={data.user?.profile_id} />
				<button class="btn btn-reflow min-h-11 preset-filled-secondary-500" type="submit">
					Create registry backup now
				</button>
			</form>
		</div>
		{#if formSuccessBanner(form, 'createAuthBackup')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'createAuthBackup')}</p>
		{/if}
		{#if formErrorBanner(form, 'createAuthBackup')}
			<p class="text-reflow mt-4 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, 'createAuthBackup')}</p>
		{/if}
		{#if data.identityBackup}
			{const backup = $derived(data.identityBackup)}
			<p class="text-reflow mt-3 text-sm text-surface-700-300">
				{#if backup.recovery_hold}
					Scheduled identity-registry snapshots and retention pruning are paused to protect existing snapshots.
				{:else if backup.retention_paused}
					{backup.enabled ? `Scheduled every ${backup.interval_hours} hours` : 'Scheduled backups are off'} <span aria-hidden="true">·</span> Retention pruning paused.
				{:else}
					{backup.enabled ? `Scheduled every ${backup.interval_hours} hours.` : 'Scheduled backups are off.'}
				{/if}
				{backup.backups.length} snapshot{backup.backups.length === 1 ? '' : 's'} available.
			</p>
			{#if backup.recovery_hold}
				<div class="mt-4 min-w-0 border-l-2 border-warning-500 preset-tonal-warning p-4 text-sm leading-6" role="alert">
					{#if backup.recovery_hold_at}
						<p class="text-reflow font-semibold">Recovery hold active — scheduled identity backups are paused</p>
						<p class="text-reflow mt-1">
							Automatic snapshots and retention pruning remain paused—even after an offline restore—so {backup.backups.length === 1 ? 'the surviving snapshot in' : `all ${backup.backups.length} surviving snapshots in`} <code class="code-reflow">auth-registry</code> stay retained until a host operator releases the hold with <code class="code-reflow">afterword_engine.auth_admin release-hold auth --confirm</code>.
						</p>
					{:else}
						<p class="text-reflow font-semibold">Scheduled identity backups paused — recovery hold status could not be read</p>
						<p class="text-reflow mt-1">
							Bookward could not read recovery-hold status from the account registry, so scheduled identity snapshots and retention pruning are paused to protect existing snapshots until registry access recovers.
						</p>
					{/if}
				</div>
			{:else if backup.retention_paused}
				<div class="mt-4 border-l-2 border-warning-500 preset-tonal-warning p-4 text-sm leading-6" role="status">
					<p class="font-semibold">Retention pruning paused while profile recovery holds are active</p>
					<p class="mt-1">
						{backup.enabled ? `Scheduled ${backup.interval_hours}-hour registry backups and manual snapshots` : 'Manual registry snapshots'} continue normally, while older snapshots in <code class="url-reflow">auth-registry</code> stay retained until a host operator releases all profile holds via <code class="url-reflow">afterword_engine.auth_admin release-hold &lt;profile-id&gt; --confirm</code>.
					</p>
				</div>
			{/if}
			{#if backup.last_success_at}
				<p class="text-reflow mt-2 text-sm">Last successful backup <time datetime={backup.last_success_at}>{backupTime.format(new Date(backup.last_success_at))} UTC</time></p>
			{/if}
			{#if backup.last_restore_at}
				<p class="text-reflow mt-2 text-sm">Last restore <time datetime={backup.last_restore_at}>{backupTime.format(new Date(backup.last_restore_at))} UTC</time></p>
			{/if}
			{#if backup.last_error}
				<p class="text-reflow mt-3 p-3 preset-tonal-error" role="alert">
					{#if backup.last_attempt_at}<time datetime={backup.last_attempt_at}>{backupTime.format(new Date(backup.last_attempt_at))} UTC</time> <span aria-hidden="true">·</span> {/if}
					{backup.last_error}
				</p>
			{/if}
			{#if backup.backups.length}
				<div class="mt-4 min-w-0 divide-y divide-surface-200-800 rounded-xl border border-surface-300-700/60 bg-surface-50-950/40 px-4">
					{#each backup.backups as snapshot (snapshot.id)}
						<div class="flex min-w-0 flex-wrap items-center justify-between gap-2 py-3 text-sm">
							<code class="url-reflow max-w-full font-mono text-xs">{snapshot.id}</code>
							<span class="text-xs text-surface-700-300">
								<time datetime={snapshot.created_at}>{backupTime.format(new Date(snapshot.created_at))} UTC</time>
								<span aria-hidden="true"> · </span>
								{formatBackupBytes(snapshot.size_bytes)}
							</span>
						</div>
					{/each}
				</div>
			{:else}
			<p class="text-reflow mt-4 text-sm text-surface-600-400">No registry snapshots have been created yet.</p>
			{/if}
		{:else}
			<p class="text-reflow mt-3 text-sm text-surface-700-300">Backup status is unavailable.</p>
		{/if}
		<div class="mt-5 min-w-0 rounded-xl border border-surface-300-700/60 p-4 text-sm">
			<h3 class="text-reflow font-semibold">Offline CLI restore</h3>
			<p class="text-reflow mt-1 text-surface-700-300">
				Account-registry recovery runs offline while the engine is stopped. Restoring a registry snapshot revokes all active browser sessions and <code class="url-reflow">bkw_</code> API tokens.
			</p>
			<code class="url-reflow mt-3 block max-w-full rounded-lg bg-surface-100-900 p-3 font-mono text-xs">python -m afterword_engine.auth_admin restore &lt;snapshot-id&gt; --confirm</code>
		</div>
	</section>
</main>
