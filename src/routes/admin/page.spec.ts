import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import { DEFAULT_MODE, DEFAULT_THEME, getThemeColor } from '#lib/theme.js';
import AdminPage from './+page.svelte';

describe('admin page SSR', () => {
	it('labels SSO-only accounts without oidc hashes, disables SSO-only resets, and preserves legacy oidc:-prefixed local accounts', () => {
		const { body } = render(AdminPage, {
			props: {
				data: {
					theme: DEFAULT_THEME,
					mode: DEFAULT_MODE,
					themeCss: null,
					themeColor: getThemeColor(DEFAULT_THEME, 'dark'),
					user: {
						id: 'admin-1',
						profile_id: 'legacy',
						username: 'owner',
						has_local_username: true,
						display_name: 'Owner Admin',
						role: 'admin',
						must_change_password: false
					},
					current_user_id: 'admin-1',
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'legacy',
							username: 'owner',
							has_local_username: true,
							display_name: 'Owner Admin',
							role: 'admin',
							status: 'active'
						},
						{
							id: 'local-2',
							profile_id: 'profile-2',
							username: 'alice',
							has_local_username: true,
							display_name: 'Alice Local',
							role: 'user',
							status: 'active'
						},
						{
							id: 'legacy-3',
							profile_id: 'profile-3',
							username: 'oidc:legacy-reader',
							has_local_username: true,
							display_name: 'Legacy OIDC Name',
							role: 'user',
							status: 'active'
						},
						{
							id: 'sso-4',
							profile_id: 'profile-4',
							username: 'oidc:deadbeefcafebabe1234567890',
							has_local_username: false,
							display_name: 'Casey SSO',
							role: 'user',
							status: 'active'
						}
					],
					identityBackup: null,
					password_enabled: true
				},
				form: null
			}
		});

		expect(body).toContain(
			'SSO-only <span aria-hidden="true">·</span> user <span aria-hidden="true">·</span> active'
		);
		expect(body).not.toContain('oidc:deadbeefcafebabe1234567890');
		expect(body).toContain(
			'oidc:legacy-reader <span aria-hidden="true">·</span> user <span aria-hidden="true">·</span> active'
		);
		expect(body).toContain('aria-label="Reset password for Alice Local"');
		expect(body).toContain('aria-label="Reset password for Legacy OIDC Name"');
		expect(body).toContain('aria-label="Reset password unavailable for Casey SSO"');
		expect(body).toContain('Type Casey SSO to confirm.');
		expect(body).toContain('Type oidc:legacy-reader to confirm.');
	});

	it('renders Restore fenced warning badges and confirmed Clear restore journal controls for fenced accounts and unattached profiles', () => {
		const { body } = render(AdminPage, {
			props: {
				data: {
					theme: DEFAULT_THEME,
					mode: DEFAULT_MODE,
					themeCss: null,
					themeColor: getThemeColor(DEFAULT_THEME, 'dark'),
					user: {
						id: 'admin-2',
						profile_id: 'profile-admin-2',
						username: 'second-admin',
						has_local_username: true,
						display_name: 'Second Admin',
						role: 'admin',
						must_change_password: false
					},
					current_user_id: 'admin-2',
					accounts: [
						{
							id: 'admin-2',
							profile_id: 'profile-admin-2',
							username: 'second-admin',
							has_local_username: true,
							display_name: 'Second Admin',
							role: 'admin',
							status: 'active',
							has_restore_journal: false
						},
						{
							id: 'fenced-user',
							profile_id: 'profile-fenced',
							username: 'fenced-reader',
							has_local_username: true,
							display_name: 'Fenced Reader',
							role: 'user',
							status: 'disabled',
							has_restore_journal: true
						}
					],
					unattached_fenced_profiles: [
						{
							profile_id: 'legacy',
							profile_status: 'disabled',
							has_restore_journal: true
						}
					],
					identityBackup: null,
					password_enabled: true
				},
				form: null
			}
		});

		expect(body).toContain('Restore fenced');
		expect(body).toContain('aria-label="Clear restore journal for Fenced Reader"');
		expect(body).toContain('aria-label="Clear restore journal for profile legacy"');
		expect(body).toContain('action="?/clearRestoreJournal"');
		expect(body).toContain('Type CLEAR to confirm.');
		expect(body).toContain('skips automatic rollback');
		expect(body).not.toContain('aria-label="Clear restore journal for Second Admin"');
	});
});
