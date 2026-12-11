import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { parse } from 'svelte/compiler';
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
		expect(body).toContain('aria-label="Generate reset link for Alice Local"');
		expect(body).toContain('aria-label="Generate reset link for Legacy OIDC Name"');
		expect(body).toContain('aria-label="Generate reset link unavailable for Casey SSO"');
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
						recovery_hold: false,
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

	it('renders Restore fenced warning badges as read-only status for fenced accounts and unattached profiles', () => {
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
		expect(body.match(/Restore fenced/g) ?? []).toHaveLength(2);
		expect(body).not.toContain('Clear restore journal');
		expect(body).not.toContain('clearRestoreJournal');
		expect(body).not.toContain('Type CLEAR to confirm.');
	});

	it('renders header Sign out and inline SSO step-up confirmation for SSO-only admins returning to /admin', () => {
		const unverifiedSsoAdmin = render(AdminPage, {
			props: {
				data: {
					theme: DEFAULT_THEME,
					mode: DEFAULT_MODE,
					themeCss: null,
					themeColor: getThemeColor(DEFAULT_THEME, 'dark'),
					user: {
						id: 'sso-admin',
						profile_id: 'sso-admin-profile',
						username: '',
						has_local_username: false,
						display_name: 'SSO Admin',
						role: 'admin',
						must_change_password: false
					},
					current_user_id: 'sso-admin',
					accounts: [
						{
							id: 'sso-admin',
							profile_id: 'sso-admin-profile',
							username: '',
							has_local_username: false,
							display_name: 'SSO Admin',
							role: 'admin',
							status: 'active'
						},
						{
							id: 'reader-2',
							profile_id: 'reader-profile',
							username: 'bob',
							has_local_username: true,
							display_name: 'Bob Reader',
							role: 'user',
							status: 'active'
						}
					],
					identityBackup: null,
					password_enabled: false,
					enrollment_verified: false,
					recent_auth_verified: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(unverifiedSsoAdmin.body).toContain('← Bookward');
		expect(unverifiedSsoAdmin.body).toContain('action="/auth/logout"');
		expect(unverifiedSsoAdmin.body).toContain('name="__profile_id" value="sso-admin-profile"');
		expect(unverifiedSsoAdmin.body).toContain(
			'/auth/oidc/start?intent=enroll&amp;profile_id=sso-admin-profile&amp;next=%2Fadmin'
		);
		expect(unverifiedSsoAdmin.body).toContain('Confirm with SSO');
		expect(unverifiedSsoAdmin.body).not.toContain(
			'Deleting an account requires a sign-in within the last 10 minutes.'
		);

		const verifiedSsoAdmin = render(AdminPage, {
			props: {
				data: {
					theme: DEFAULT_THEME,
					mode: DEFAULT_MODE,
					themeCss: null,
					themeColor: getThemeColor(DEFAULT_THEME, 'dark'),
					user: {
						id: 'sso-admin',
						profile_id: 'sso-admin-profile',
						username: '',
						has_local_username: false,
						display_name: 'SSO Admin',
						role: 'admin',
						must_change_password: false
					},
					current_user_id: 'sso-admin',
					accounts: [
						{
							id: 'sso-admin',
							profile_id: 'sso-admin-profile',
							username: '',
							has_local_username: false,
							display_name: 'SSO Admin',
							role: 'admin',
							status: 'active'
						},
						{
							id: 'reader-2',
							profile_id: 'reader-profile',
							username: 'bob',
							has_local_username: true,
							display_name: 'Bob Reader',
							role: 'user',
							status: 'active'
						}
					],
					identityBackup: null,
					password_enabled: false,
					enrollment_verified: true,
					recent_auth_verified: true,
					enrollConfirmed: true,
					enrollError: false
				},
				form: null
			}
		});

		expect(verifiedSsoAdmin.body).toContain('Single sign-on confirmed for the next 10 minutes.');
		expect(verifiedSsoAdmin.body).not.toContain('Confirm with SSO');
	});

	it('renders all 11 admin OIDC enrollment failure alerts with exact copy, tones, and shared start links', () => {
		const baseData = {
			theme: DEFAULT_THEME,
			mode: DEFAULT_MODE,
			themeCss: null,
			themeColor: getThemeColor(DEFAULT_THEME, 'dark'),
			user: {
				id: 'sso-admin',
				profile_id: 'sso-admin-profile',
				username: '',
				has_local_username: false,
				display_name: 'SSO Admin',
				role: 'admin' as const,
				must_change_password: false
			},
			current_user_id: 'sso-admin',
			accounts: [
				{
					id: 'sso-admin',
					profile_id: 'sso-admin-profile',
					username: '',
					has_local_username: false,
					display_name: 'SSO Admin',
					role: 'admin' as const,
					status: 'active' as const
				},
				{
					id: 'reader-2',
					profile_id: 'reader-profile',
					username: 'bob',
					has_local_username: true,
					display_name: 'Bob Reader',
					role: 'user' as const,
					status: 'active' as const
				}
			],
			identityBackup: null,
			password_enabled: false,
			enrollment_verified: false,
			recent_auth_verified: false,
			enrollConfirmed: false,
			enrollError: false as const
		};

		const noError = render(AdminPage, { props: { data: baseData, form: null } }).body;
		expect(noError).not.toContain('role="alert"');
		expect(
			noError.match(
				/href="\/auth\/oidc\/start\?intent=enroll&amp;profile_id=sso-admin-profile&amp;next=%2Fadmin"/g
			) ?? []
		).toHaveLength(4);

		const failureCases = [
			{
				code: 'mismatch',
				toneClass: 'preset-tonal-error',
				message:
					'That single sign-on identity is not linked to this account. Confirm using your connected SSO account.'
			},
			{
				code: 'no_identity',
				toneClass: 'preset-tonal-error',
				message: 'Link a single sign-on identity in Account settings before confirming with SSO.'
			},
			{
				code: 'stale_auth',
				toneClass: 'preset-tonal-error',
				message:
					'The SSO provider did not confirm a fresh sign-in. Sign in again at your provider when prompted.'
			},
			{
				code: 'expired',
				toneClass: 'preset-tonal-error',
				message:
					'The single sign-on confirmation expired or could not be verified. Select Confirm with SSO to try again.'
			},
			{
				code: 'rate_limited',
				toneClass: 'preset-tonal-warning',
				message:
					'Too many single sign-on attempts are in progress. Wait a moment before confirming again.'
			},
			{
				code: 'callback_https',
				toneClass: 'preset-tonal-error',
				message:
					'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL or set OIDC_REDIRECT_URI to an https:// URL before confirming with SSO.'
			},
			{
				code: 'issuer_https',
				toneClass: 'preset-tonal-error',
				message:
					'The configured SSO issuer must use HTTPS. Update OIDC_ISSUER to an https:// URL before confirming with SSO.'
			},
			{
				code: 'misconfigured',
				toneClass: 'preset-tonal-error',
				message:
					'Single sign-on is misconfigured on this server. Check your OIDC_* settings before confirming with SSO.'
			},
			{
				code: 'provider_error',
				toneClass: 'preset-tonal-error',
				message:
					'The SSO provider returned an invalid discovery, token, or key response. Verify your OIDC_ISSUER and client credentials before confirming again.'
			},
			{
				code: 'unavailable',
				toneClass: 'preset-tonal-error',
				message: 'Single sign-on confirmation is temporarily unavailable. Try again shortly.'
			},
			{
				code: '1',
				toneClass: 'preset-tonal-error',
				message:
					'Single sign-on could not be confirmed. Complete a fresh sign-in with your connected SSO account and try again.'
			}
		] as const;

		for (const { code, toneClass, message } of failureCases) {
			const { body } = render(AdminPage, {
				props: { data: { ...baseData, enrollError: code }, form: null }
			});
			expect(body).toContain(
				`<p class="text-reflow rounded-xl p-4 text-sm ${toneClass} mt-5" role="alert">${message}</p>`
			);
		}
	});

	it('renders profile IDs, recovery holds, backup controls, and step-up account role controls', () => {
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
						status: 'active',
						 has_recovery_hold: false
					},
					{
						id: 'reader-2',
						profile_id: '7f4c91e2b0484d1aa3c95f8102e4b7d1',
						username: 'maya',
						has_local_username: true,
						display_name: 'Maya Lin',
						role: 'user',
						status: 'active',
						has_recovery_hold: true
					},
					{
						id: 'sso-reader',
						profile_id: 'profile-sso',
						username: 'oidc:opaque-reader',
						has_local_username: false,
						display_name: 'Casey SSO',
						role: 'user',
						status: 'active'
					}
				],
				unattached_held_profiles: [
					{
						profile_id: '9b20d4a8e3174c058a6219f04c83e110',
						profile_status: 'unattached',
						has_recovery_hold: true
					}
				],
				identityBackup: {
					enabled: true,
					interval_hours: 24,
					retention_count: 7,
					recovery_hold: false,
					recovery_hold_at: null,
					retention_paused: true,
					last_success_at: '2026-12-04T14:00:00+00:00',
					last_attempt_at: '2026-12-04T14:00:00+00:00',
					last_error: null,
					last_restore_at: null,
					backups: [
						{
							id: 'bookward-auth-20261204T140000Z-a4c91f20',
							created_at: '2026-12-04T14:00:00+00:00',
							size_bytes: 14540
						},
						{
							id: 'bookward-auth-20261203T140000Z-81d03e7b',
							created_at: '2026-12-03T14:00:00+00:00',
							size_bytes: 14131
						}
					]
				},
					password_enabled: true
				},
				form: null
			}
		});

		expect(body).toContain('Profile ID: legacy');
		expect(body).toContain('Profile ID: 7f4c91e2b0484d1aa3c95f8102e4b7d1');
		expect(body).toContain('Profile 9b20d4a8e3174c058a6219f04c83e110');
		expect(body.match(/>Recovery hold</g) ?? []).toHaveLength(2);
		expect(body).toContain(
			'python -m afterword_engine.auth_admin release-hold 7f4c91e2b0484d1aa3c95f8102e4b7d1 --confirm'
		);
		expect(body).toContain(
			'python -m afterword_engine.auth_admin release-hold 9b20d4a8e3174c058a6219f04c83e110 --confirm'
		);
		expect(body).toContain(
			'Scheduled every 24 hours <span aria-hidden="true">·</span> Retention pruning paused.'
		);
		expect(body).toContain('Retention pruning paused while profile recovery holds are active');
		expect(body).toContain(
			'afterword_engine.auth_admin release-hold &lt;profile-id> --confirm'
		);
		expect(body).toContain('Create registry backup now');
		expect(body).not.toContain('confirmRecoveryHold');

		expect(body).toContain('action="?/setRole"');
		expect(body).toContain('aria-label="Demote Owner Admin to reader"');
		expect(body).toContain('id="role-password-admin-1"');
		expect(body).toContain('id="role-confirm-admin-1"');
		expect(body).toContain('Type owner to confirm.');
		expect(body).toContain('aria-label="Promote Casey SSO to administrator"');
		expect(body).toContain('id="role-password-sso-reader"');
		expect(body).not.toContain('id="role-confirm-sso-reader"');
	});

	it('renders copyable setup link card with localhost warning, pending invite badge, and no temporary password input', () => {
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
							id: 'invited-2',
							profile_id: 'profile-invited',
							username: 'maya',
							has_local_username: true,
							display_name: 'Maya Reader',
							role: 'user',
							status: 'active',
							pending_setup_link: {
								purpose: 'invite',
								expires_at: '2026-12-08T18:00:00+00:00',
								created_at: '2026-12-07T18:00:00+00:00'
							}
						}
					],
					identityBackup: null,
					password_enabled: true
				},
				form: {
					formId: 'create',
					message: 'Profile for maya created. Copy the single-use setup link below.',
					setupLink: {
						url: 'http://localhost:5173/setup-password/test-link-value',
						expiresAt: '2026-12-08T18:00:00+00:00',
						purpose: 'invite',
						accountId: 'invited-2',
						username: 'maya',
						isLocalhost: true
					}
				} as never
			}
		});

		expect(body).not.toContain('id="create-password"');
		expect(body).toContain('http://localhost:5173/setup-password/test-link-value');
		expect(body).toContain('Copy link');
		expect(body).toContain('Revoke link');
		expect(body).toContain('AFTERWORD_PUBLIC_URL');
		expect(body).toContain('Pending invite link');
		expect(body).toContain('Dec 8, 2026, 6:00 PM UTC');
	});

	it('renders active session counts, UTC last-active or Never signed in, Sessions (N) toggle with Label-in-Name, and self Account settings link', () => {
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
							status: 'active',
							active_session_count: 1,
							last_active_at: '2026-12-09T08:45:00+00:00'
						},
						{
							id: 'reader-maya',
							profile_id: 'profile-maya',
							username: 'maya',
							has_local_username: true,
							display_name: 'Maya Chen',
							role: 'user',
							status: 'active',
							active_session_count: 3,
							last_active_at: '2026-12-09T08:30:00+00:00'
						},
						{
							id: 'reader-new',
							profile_id: 'profile-new',
							username: 'newbie',
							has_local_username: true,
							display_name: 'New Reader',
							role: 'user',
							status: 'active',
							active_session_count: 0,
							last_active_at: null
						}
					],
					identityBackup: null,
					password_enabled: true,
					recent_auth_verified: false
				},
				form: {
					formId: 'confirmReauth-reader-maya',
					error: true,
					message: 'Current password is incorrect',
					fieldErrors: { current_password: 'Current password is incorrect' }
				} as never
			}
		});

		expect(body).toContain('1 active session');
		expect(body).toContain('Last active Dec 9, 2026, 8:45 AM UTC');
		expect(body).toContain('3 active sessions');
		expect(body).toContain('Last active Dec 9, 2026, 8:30 AM UTC');
		expect(body).toContain('0 active sessions');
		expect(body).toContain('Never signed in');
		// Managed accounts get Sessions (N) toggle with WCAG 2.5.3 Label in Name
		expect(body).toContain('aria-label="Sessions (3) for Maya Chen"');
		expect(body).toContain('aria-label="Sessions (0) for New Reader"');
		// Admin's own card does NOT get a Sessions toggle; keeps Account settings link
		expect(body).not.toContain('aria-label="Sessions (1) for Owner Admin"');
		expect(body).toContain('href="/account">Account settings</a>');
		// Expanded drawer on confirmReauth error shows inline step-up confirmation form
		expect(body).toContain('id="sessions-panel-reader-maya"');
		expect(body).toContain('action="?/confirmReauth"');
		expect(body).toContain('aria-label="Confirm password to sign out sessions for Maya Chen"');
		expect(body).toContain('Current password is incorrect');
	});

	it('renders details confirmation disclosure with password re-auth for reset links and invite-only copy without re-auth for uninitialized accounts', () => {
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
							id: 'active-2',
							profile_id: 'profile-2',
							username: 'alex',
							has_local_username: true,
							has_password: true,
							display_name: 'Alex Reader',
							role: 'user',
							status: 'active'
						},
						{
							id: 'invited-3',
							profile_id: 'profile-3',
							username: 'maya',
							has_local_username: true,
							has_password: false,
							display_name: 'Maya Invited',
							role: 'user',
							status: 'active'
						}
					],
					identityBackup: null,
					password_enabled: true
				},
				form: {
					formId: 'generateSetupLink-invited-3',
					message: 'Invite link generated; any prior unused link was revoked.',
					setupLink: {
						url: 'https://bookward.test/setup-password/reissued-invite-tok',
						expiresAt: '2026-12-10T18:00:00+00:00',
						purpose: 'invite',
						accountId: 'invited-3',
						username: 'maya',
						isLocalhost: false
					}
				} as never
			}
		});

		// Reset link for initialized account has password re-auth inside a <details> disclosure.
		expect(body).toContain('aria-label="Generate reset link for Alex Reader"');
		expect(body).toContain('id="setup-link-password-active-2"');
		expect(body).toContain('signs out active sessions for this account');

		// Uninitialized account offers Reissue invite link without password input or session-revocation warning.
		expect(body).toContain('aria-label="Reissue invite link for Maya Invited"');
		expect(body).toContain('Reissue invite link');
		expect(body).not.toContain('id="setup-link-password-invited-3"');
		expect(body).toContain('Single-use invite link');
		expect(body).toContain('aria-label="Invite link for Maya Invited"');
	});

	it('mounts a persistent visually hidden StatusRegion in main outside setup and reset link cards', () => {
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
					identityBackup: null,
					password_enabled: true
				},
				form: null
			}
		});

		expect(body).toMatch(
			/<div[^>]*class="sr-only"[^>]*role="status"[^>]*aria-live="polite"[^>]*aria-atomic="true"[^>]*><\/div>/
		);

		const source = readFileSync(
			fileURLToPath(new URL('./+page.svelte', import.meta.url)),
			'utf8'
		);
		const ast = parse(source, { modern: true });

		type AstNode = {
			type?: string;
			name?: string;
			start?: number;
			end?: number;
			attributes?: Array<{ type: string; name?: string; start?: number; end?: number }>;
			[key: string]: unknown;
		};

		function collectStatusRegions(
			node: unknown,
			ancestors: AstNode[] = []
		): Array<{ node: AstNode; ancestors: AstNode[] }> {
			if (!node || typeof node !== 'object') return [];
			const record = node as AstNode;
			const found: Array<{ node: AstNode; ancestors: AstNode[] }> = [];
			if (record.type === 'Component' && record.name === 'StatusRegion') {
				found.push({ node: record, ancestors });
			}
			const nextAncestors = record.type ? [...ancestors, record] : ancestors;
			for (const [key, value] of Object.entries(record)) {
				if (key === 'attributes') continue;
				if (Array.isArray(value)) {
					for (const child of value) {
						found.push(...collectStatusRegions(child, nextAncestors));
					}
				} else if (value && typeof value === 'object') {
					found.push(...collectStatusRegions(value, nextAncestors));
				}
			}
			return found;
		}

		const statusRegions = collectStatusRegions(ast.fragment);
		expect(statusRegions).toHaveLength(1);

		const [{ node, ancestors }] = statusRegions;
		const mainAncestor = ancestors.find(
			(ancestor) => ancestor.type === 'RegularElement' && ancestor.name === 'main'
		);
		expect(mainAncestor).toBeDefined();
		expect(ancestors.some((ancestor) => ancestor.type === 'IfBlock')).toBe(false);

		const attrRaw = (name: string) => {
			const attr = node.attributes?.find(
				(item) => item.type === 'Attribute' && item.name === name
			);
			return attr && typeof attr.start === 'number' && typeof attr.end === 'number'
				? source.slice(attr.start, attr.end)
				: '';
		};

		expect(attrRaw('message')).toContain('copyStatusMessage');
		expect(attrRaw('immediate')).toBeTruthy();
		expect(attrRaw('announceOnMount')).toBeTruthy();
		expect(attrRaw('contextKey')).toContain('String(copyStatusSeq)');
	});
});
