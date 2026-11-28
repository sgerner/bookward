<script lang="ts">
	import { enhance, type SubmitFunction } from '$app/forms';
	import { tick } from 'svelte';
	import FormField from '#lib/components/FormField.svelte';
	import ProfileField from '#lib/components/ProfileField.svelte';
	import { formatWaitDuration } from '#lib/lockout-ui.js';
	import {
		fieldError,
		focusFirstInvalidControl,
		formErrorBanner,
		formSuccessBanner,
		formValue
	} from '#lib/form-errors.js';
	import type { ActionData, PageData } from './$types';
	let { data, form }: { data: PageData; form: ActionData } = $props();
	const backupTime = new Intl.DateTimeFormat('en', {
		dateStyle: 'medium',
		timeStyle: 'short',
		timeZone: 'UTC'
	});

	const accountsSectionError = $derived.by(() => {
		if (!form?.error || !form.formId || form.formId === 'create') return undefined;
		const renderedInRow =
			data.accounts.some(
				(account) =>
					form.formId === `setStatus-${account.id}` ||
					form.formId === `unlock-${account.id}` ||
					form.formId === `clearRestoreJournal-${account.id}` ||
					(account.id !== data.current_user_id &&
						(form.formId === `resetPassword-${account.id}` ||
							form.formId === `deleteAccount-${account.id}`))
			) ||
			(data.unattached_fenced_profiles ?? []).some(
				(profile) => form.formId === `clearRestoreJournal-profile-${profile.profile_id}`
			);
		if (renderedInRow) return undefined;
		return typeof form.message === 'string' && form.message.trim() ? form.message.trim() : undefined;
	});

	const enhanceForm: SubmitFunction = ({ formElement }) => {
		return async ({ result, update }) => {
			await update({ reset: result.type === 'success' });
			if (result.type === 'failure') {
				await tick();
				focusFirstInvalidControl(formElement);
			}
		};
	};
</script>

<svelte:head><title>Manage accounts · Bookward</title></svelte:head>

<a href="#main-content" class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500">Skip to content</a>
<main id="main-content" tabindex="-1" class="mx-auto max-w-4xl px-4 py-10 sm:px-6">
	<a href="/" class="inline-flex min-h-11 items-center text-primary-600-400">← Bookward</a>
	<h1 class="mt-6 text-3xl font-semibold">Manage accounts</h1>
	<p class="mt-2 text-surface-700-300">Each account opens one private profile. Existing data stays with the original administrator profile.</p>
	<section class="mt-8 rounded-2xl border border-surface-300-700 p-6">
		<h2 class="text-xl font-semibold">Create an account</h2>
		<p class="mt-1 text-sm text-surface-700-300">Share the temporary password privately. The new reader must set a personal password on first sign-in.</p>
		{#if formSuccessBanner(form, 'create')}
			<p class="mt-4 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'create')}</p>
		{/if}
		<form method="POST" action="?/create" use:enhance={enhanceForm} class="mt-5 grid items-start gap-4 sm:grid-cols-2">
			<ProfileField profileId={data.user?.profile_id} />
			<FormField
				id="create-username"
				label="Username"
				error={fieldError(form, 'create', 'username')}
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
				id="create-password"
				label="Temporary password"
				hint="Use at least 12 characters."
				error={fieldError(form, 'create', 'password')}
			>
				{#snippet children(field)}
					<input
						{...field}
						class="input"
						type="password"
						name="password"
						minlength="12"
						required
						autocomplete="new-password"
					/>
				{/snippet}
			</FormField>
			<FormField
				id="create-role"
				label="Role"
				error={fieldError(form, 'create', 'role')}
			>
				{#snippet children(field)}
					<select {...field} class="select" name="role">
						<option value="user" selected={formValue(form, 'create', 'role') !== 'admin'}>User</option>
						<option value="admin" selected={formValue(form, 'create', 'role') === 'admin'}>Administrator</option>
					</select>
				{/snippet}
			</FormField>
			{#if formErrorBanner(form, 'create')}
				<p class="rounded-xl p-3 text-sm preset-tonal-error sm:col-span-2" role="alert">{formErrorBanner(form, 'create')}</p>
			{/if}
			<button class="btn btn-reflow preset-filled-primary-500 justify-self-start sm:col-span-2" type="submit">Create profile</button>
		</form>
	</section>
	<section class="mt-8 grid gap-4">
		<h2 class="text-xl font-semibold">Accounts</h2>
		{#if formSuccessBanner(form, 'deleteAccount')}
			<p class="rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, 'deleteAccount')}</p>
		{/if}
		{#if accountsSectionError}
			<p class="rounded-xl p-3 text-sm preset-tonal-error" role="alert">{accountsSectionError}</p>
		{/if}
		{#each data.accounts as account}
			{@const hasLocalUsername = account.has_local_username ?? !account.username.trim().toLowerCase().startsWith('oidc:')}
			{@const loginLabel = hasLocalUsername ? account.username : 'SSO-only'}
			{@const headingLabel = account.display_name || loginLabel}
			{@const lockedCount = account.locked_bucket_count ?? 0}
			{@const failedCount = account.recent_failed_attempts ?? 0}
			{@const statusFormId = `setStatus-${account.id}`}
			{@const unlockFormId = `unlock-${account.id}`}
			{@const clearJournalFormId = `clearRestoreJournal-${account.id}`}
			{@const clearJournalHasError = Boolean(
				fieldError(form, clearJournalFormId, 'confirm') || formErrorBanner(form, clearJournalFormId)
			)}
			{@const resetFormId = `resetPassword-${account.id}`}
			{@const deleteFormId = `deleteAccount-${account.id}`}
			{@const deleteHasError = Boolean(
				fieldError(form, deleteFormId, 'current_password') ||
					fieldError(form, deleteFormId, 'confirm_username') ||
					formErrorBanner(form, deleteFormId)
			)}
			{@const deleteRateLimited = Boolean(
				form && form.formId === deleteFormId && 'rateLimited' in form && form.rateLimited
			)}
			<article class="rounded-2xl border border-surface-300-700 p-5">
				<div class="flex flex-wrap items-start justify-between gap-4">
					<div>
						<div class="flex flex-wrap items-center gap-2">
							<h3 class="font-semibold">{headingLabel}</h3>
							{#if account.has_restore_journal}
								<span class="badge preset-tonal-warning">Restore fenced</span>
							{/if}
							{#if lockedCount > 0}
								<span class="badge preset-tonal-warning">
									Rate-limited ({lockedCount} {lockedCount === 1 ? 'source' : 'sources'} <span aria-hidden="true">·</span> {formatWaitDuration(account.lockout_retry_after_seconds)} left)
								</span>
							{/if}
						</div>
						<p class="text-sm text-surface-700-300">
							{loginLabel} <span aria-hidden="true">·</span> {account.role} <span aria-hidden="true">·</span> {account.status}{#if failedCount > 0} <span aria-hidden="true">·</span> {failedCount} recent failed sign-in attempt{failedCount === 1 ? '' : 's'}{/if}
						</p>
					</div>
					<div class="flex flex-wrap items-start gap-2">
						<form method="POST" action="?/unlock" use:enhance={enhanceForm}>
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
						{#if (account.has_restore_journal || clearJournalHasError) && account.profile_id}
							<details open={clearJournalHasError} class="max-w-full">
								<summary class="btn btn-sm btn-reflow cursor-pointer preset-tonal-warning" aria-label={`Clear restore journal for ${headingLabel}`}>Clear restore journal</summary>
								<form method="POST" action="?/clearRestoreJournal" use:enhance={enhanceForm} class="mt-3 grid max-w-xs min-w-0 gap-3 rounded-xl border border-warning-500/40 bg-surface-50-900 p-3">
									<ProfileField profileId={data.user?.profile_id} />
									<input type="hidden" name="account_id" value={account.id} />
									<input type="hidden" name="profile_id" value={account.profile_id} />
									<p class="text-xs text-surface-700-300">Clearing the restore journal skips automatic rollback and exposes the current profile database files as-is. Prefer restoring a valid snapshot in Settings when one exists.</p>
									<FormField
										id={`clear-journal-confirm-${account.id}`}
										label="Confirm clear"
										srLabel={`for ${headingLabel}`}
										hint="Type CLEAR to confirm."
										error={fieldError(form, clearJournalFormId, 'confirm')}
										class="grid min-w-0 gap-1"
										labelClass="block text-xs font-medium text-surface-800-200"
									>
										{#snippet children(field)}
											<input {...field} class="input min-w-0 text-sm" name="confirm" autocomplete="off" required />
										{/snippet}
									</FormField>
									{#if formErrorBanner(form, clearJournalFormId) && !fieldError(form, clearJournalFormId, 'confirm')}
										<p class="rounded-xl p-2 text-xs preset-tonal-error" role="alert">{formErrorBanner(form, clearJournalFormId)}</p>
									{/if}
									<button class="btn btn-sm btn-reflow preset-filled-warning-500 justify-self-start" type="submit" aria-label={`Confirm clearing restore journal for ${headingLabel}`}>Confirm clear journal</button>
								</form>
							</details>
						{/if}
						{#if account.id !== data.current_user_id}
							{@const confirmTarget = hasLocalUsername ? account.username : account.display_name.trim() || 'DELETE'}
							<form method="POST" action="?/setStatus" use:enhance={enhanceForm}>
								<ProfileField profileId={data.user?.profile_id} /><input type="hidden" name="account_id" value={account.id} /><input type="hidden" name="status" value={account.status === 'active' ? 'disabled' : 'active'} /><button class="btn btn-sm btn-reflow {account.status === 'active' ? 'preset-tonal-error' : 'preset-tonal-success'}" type="submit" aria-label={`${account.status === 'active' ? 'Disable' : 'Enable'} account ${headingLabel}`}>{account.status === 'active' ? 'Disable' : 'Enable'}</button>
							</form>
							<details open={deleteHasError} class="max-w-full">
								<summary class="btn btn-sm btn-reflow cursor-pointer preset-tonal-error" aria-label={`Delete account ${headingLabel}`}>Delete</summary>
								<form method="POST" action="?/deleteAccount" use:enhance={enhanceForm} class="mt-3 grid max-w-xs min-w-0 gap-3 rounded-xl border border-surface-300-700 bg-surface-50-900 p-3">
									<ProfileField profileId={data.user?.profile_id} />
									<input type="hidden" name="account_id" value={account.id} />
									<p class="text-xs text-surface-700-300">Permanently removes this login, profile database, encryption key, and snapshots.</p>
									{#if data.password_enabled !== false}
										<FormField
											id={`delete-password-${account.id}`}
											label="Your password"
											srLabel={`to delete ${headingLabel}`}
											error={fieldError(form, deleteFormId, 'current_password')}
											class="grid min-w-0 gap-1"
											labelClass="block text-xs font-medium text-surface-800-200"
										>
											{#snippet children(field)}
												<input {...field} class="input min-w-0 text-sm" type="password" name="current_password" autocomplete="current-password" required />
											{/snippet}
										</FormField>
									{:else}
										<p class="text-xs text-surface-700-300">Deleting an account requires a sign-in within the last 10 minutes.</p>
									{/if}
									<FormField
										id={`delete-confirm-${account.id}`}
										label={hasLocalUsername ? 'Confirm username' : 'Confirm account'}
										srLabel={`for ${headingLabel}`}
										hint={`Type ${confirmTarget} to confirm.`}
										error={fieldError(form, deleteFormId, 'confirm_username')}
										class="grid min-w-0 gap-1"
										labelClass="block text-xs font-medium text-surface-800-200"
									>
										{#snippet children(field)}
											<input {...field} class="input min-w-0 text-sm" name="confirm_username" autocomplete="off" required />
										{/snippet}
									</FormField>
									{#if formErrorBanner(form, deleteFormId)}
										<p class="rounded-xl p-2 text-xs {deleteRateLimited ? 'preset-tonal-warning' : 'preset-tonal-error'}" role="alert">{formErrorBanner(form, deleteFormId)}</p>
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
					<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, unlockFormId)}</p>
				{/if}
				{#if formErrorBanner(form, unlockFormId)}
					<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, unlockFormId)}</p>
				{/if}
				{#if formSuccessBanner(form, clearJournalFormId)}
					<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, clearJournalFormId)}</p>
				{/if}
				{#if formSuccessBanner(form, statusFormId)}
					<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, statusFormId)}</p>
				{/if}
				{#if formErrorBanner(form, statusFormId)}
					<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, statusFormId)}</p>
				{/if}
				{#if account.id !== data.current_user_id}
					{#if formSuccessBanner(form, resetFormId)}
						<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, resetFormId)}</p>
					{/if}
					{#if hasLocalUsername}
						<form method="POST" action="?/resetPassword" use:enhance={enhanceForm} class="mt-4 flex flex-wrap items-start gap-3">
							<ProfileField profileId={data.user?.profile_id} />
							<input type="hidden" name="account_id" value={account.id} />
							<FormField
								id={`reset-password-${account.id}`}
								label="Set password"
								srLabel={`for ${headingLabel}`}
								hint="Use at least 12 characters."
								error={fieldError(form, resetFormId, 'password')}
								class="grid min-w-64 flex-1 gap-2"
							>
								{#snippet children(field)}
									<input
										{...field}
										class="input"
										type="password"
										name="password"
										minlength="12"
										required
										autocomplete="new-password"
									/>
								{/snippet}
							</FormField>
							<button class="btn btn-sm btn-reflow preset-tonal-surface sm:mt-7" type="submit" aria-label={`Reset password for ${headingLabel}`}>Reset password</button>
							{#if formErrorBanner(form, resetFormId)}
								<p class="w-full rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, resetFormId)}</p>
							{/if}
						</form>
					{:else}
						<div class="mt-4 flex flex-wrap items-start gap-3">
							<FormField
								id={`reset-password-${account.id}`}
								label="Set password"
								srLabel={`unavailable for SSO-only account ${headingLabel}`}
								hint="SSO-only — local password reset is unavailable until this reader sets a username in Account settings."
								class="grid min-w-64 flex-1 gap-2"
								labelClass="block text-sm font-medium text-surface-700-300"
							>
								{#snippet children(field)}
									<input {...field} class="input" type="password" disabled />
								{/snippet}
							</FormField>
							<button class="btn btn-sm btn-reflow preset-tonal-surface sm:mt-7" type="button" disabled aria-label={`Reset password unavailable for ${headingLabel}`}>Reset password</button>
							{#if formErrorBanner(form, resetFormId)}
								<p class="w-full rounded-xl p-3 text-sm preset-tonal-error" role="alert">{formErrorBanner(form, resetFormId)}</p>
							{/if}
						</div>
					{/if}
				{/if}
			</article>
		{/each}
		{#each data.unattached_fenced_profiles ?? [] as profile}
			{@const profileJournalFormId = `clearRestoreJournal-profile-${profile.profile_id}`}
			{@const profileJournalHasError = Boolean(
				fieldError(form, profileJournalFormId, 'confirm') || formErrorBanner(form, profileJournalFormId)
			)}
			<article class="rounded-2xl border border-warning-500/40 p-5">
				<div class="flex flex-wrap items-start justify-between gap-4">
					<div>
						<div class="flex flex-wrap items-center gap-2">
							<h3 class="font-semibold">Profile {profile.profile_id}</h3>
							<span class="badge preset-tonal-warning">Restore fenced</span>
						</div>
						<p class="text-sm text-surface-700-300">
							Unattached profile <span aria-hidden="true">·</span> {profile.profile_status || 'disabled'}
						</p>
					</div>
					<details open={profileJournalHasError} class="max-w-full">
						<summary class="btn btn-sm btn-reflow cursor-pointer preset-tonal-warning" aria-label={`Clear restore journal for profile ${profile.profile_id}`}>Clear restore journal</summary>
						<form method="POST" action="?/clearRestoreJournal" use:enhance={enhanceForm} class="mt-3 grid max-w-xs min-w-0 gap-3 rounded-xl border border-warning-500/40 bg-surface-50-900 p-3">
							<ProfileField profileId={data.user?.profile_id} />
							<input type="hidden" name="profile_id" value={profile.profile_id} />
							<p class="text-xs text-surface-700-300">Clearing the restore journal skips automatic rollback and exposes the current profile database files as-is.</p>
							<FormField
								id={`clear-journal-confirm-profile-${profile.profile_id}`}
								label="Confirm clear"
								srLabel={`for profile ${profile.profile_id}`}
								hint="Type CLEAR to confirm."
								error={fieldError(form, profileJournalFormId, 'confirm')}
								class="grid min-w-0 gap-1"
								labelClass="block text-xs font-medium text-surface-800-200"
							>
								{#snippet children(field)}
									<input {...field} class="input min-w-0 text-sm" name="confirm" autocomplete="off" required />
								{/snippet}
							</FormField>
							{#if formErrorBanner(form, profileJournalFormId) && !fieldError(form, profileJournalFormId, 'confirm')}
								<p class="rounded-xl p-2 text-xs preset-tonal-error" role="alert">{formErrorBanner(form, profileJournalFormId)}</p>
							{/if}
							<button class="btn btn-sm btn-reflow preset-filled-warning-500 justify-self-start" type="submit" aria-label={`Confirm clearing restore journal for profile ${profile.profile_id}`}>Confirm clear journal</button>
						</form>
					</details>
				</div>
				{#if formSuccessBanner(form, profileJournalFormId)}
					<p class="mt-3 rounded-xl p-3 text-sm preset-tonal-success" role="status">{formSuccessBanner(form, profileJournalFormId)}</p>
				{/if}
			</article>
		{/each}
	</section>
	<section class="mt-8 card preset-tonal-surface p-6">
		<h2 class="text-xl font-semibold">Account registry backups</h2>
		{#if data.identityBackup}
			{@const backup = data.identityBackup}
			<p class="mt-2 text-sm text-surface-700-300">
				{backup.enabled ? `Scheduled every ${backup.interval_hours} hours.` : 'Scheduled backups are off.'}
				{backup.backups.length} snapshot{backup.backups.length === 1 ? '' : 's'} available.
			</p>
			{#if backup.last_success_at}
				<p class="mt-2 text-sm">Last successful backup <time datetime={backup.last_success_at}>{backupTime.format(new Date(backup.last_success_at))} UTC</time></p>
			{/if}
			{#if backup.last_restore_at}
				<p class="mt-2 text-sm">Last restore <time datetime={backup.last_restore_at}>{backupTime.format(new Date(backup.last_restore_at))} UTC</time></p>
			{/if}
			{#if backup.last_error}
				<p class="mt-3 p-3 preset-tonal-error" role="alert">
					{#if backup.last_attempt_at}<time datetime={backup.last_attempt_at}>{backupTime.format(new Date(backup.last_attempt_at))} UTC</time> <span aria-hidden="true">·</span> {/if}
					{backup.last_error}
				</p>
			{/if}
		{:else}
			<p class="mt-2 text-sm text-surface-700-300">Backup status is unavailable.</p>
		{/if}
	</section>
</main>
