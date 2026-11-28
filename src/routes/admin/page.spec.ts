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

	it('renders manual registry backup trigger, snapshot IDs and UTC times, and offline auth_admin restore command', () => {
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
						}
					],
					identityBackup: {
						enabled: true,
						interval_hours: 24,
						last_success_at: '2026-11-28T18:30:00+00:00',
						last_attempt_at: '2026-11-28T18:30:00+00:00',
						last_error: null,
						last_restore_at: null,
						backups: [
							{
								id: 'bookward-auth-20261128T183000Z-feedface',
								created_at: '2026-11-28T18:30:00+00:00',
								size_bytes: 49152
							},
							{
								id: 'bookward-auth-20261127T183000Z-cafebabe',
								created_at: '2026-11-27T18:30:00+00:00',
								size_bytes: 45056
							}
						]
					},
					password_enabled: true
				},
				form: {
					formId: 'createAuthBackup',
					error: true,
					message: 'Registry snapshot temporarily deferred.',
					fieldErrors: {}
				}
			}
		});

		expect(body).toContain('action="?/createAuthBackup"');
		expect(body).toContain('Create registry backup now');
		expect(body).toContain('bookward-auth-20261128T183000Z-feedface');
		expect(body).toContain('bookward-auth-20261127T183000Z-cafebabe');
		expect(body).toContain('Nov 28, 2026, 6:30 PM UTC');
		expect(body).toContain('48 KB');
		expect(body).toContain(
			'python -m afterword_engine.auth_admin restore &lt;snapshot-id> --confirm'
		);
		expect(body.match(/Registry snapshot temporarily deferred\./g)).toHaveLength(1);
	});
});
