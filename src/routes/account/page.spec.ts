import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { parse } from 'svelte/compiler';
import { render } from 'svelte/server';
import { DEFAULT_MODE, DEFAULT_THEME, getThemeColor } from '#lib/theme.js';
import AccountPage from './+page.svelte';

const layoutThemeData = {
	theme: DEFAULT_THEME,
	mode: DEFAULT_MODE,
	themeCss: null,
	themeColor: getThemeColor(DEFAULT_THEME, 'dark')
} as const;

describe('account page SSR', () => {
	it('requires SSO confirmation before rendering the local credential enrollment form and disables disconnecting the sole SSO login', () => {
		const { body } = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'sso-1',
						profile_id: 'sso-profile',
						username: '',
						has_local_username: false,
						display_name: 'SSO Reader',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: false,
						has_local_username: false,
						enrollment_verified: false,
						oidc_identities: [
							{
								id: 7,
								issuer: 'https://idp.example',
								email: 'sso@example.test',
								created_at: '2026-10-01T00:00:00Z'
							}
						]
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(body).toContain('/auth/oidc/start?intent=enroll&amp;profile_id=sso-profile');
		expect(body).toContain('Confirm with SSO');
		expect(body).not.toContain('name="username"');
		expect(body).not.toContain('name="new_password"');
		expect(body).toContain('disabled');
		expect(body).not.toContain('action="?/unlink"');
	});

	it('renders the inline username + password enrollment form once SSO confirmation succeeds', () => {
		const { body } = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'sso-1',
						profile_id: 'sso-profile',
						username: '',
						has_local_username: false,
						display_name: 'SSO Reader',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: false,
						has_local_username: false,
						enrollment_verified: true,
						oidc_identities: [
							{
								id: 7,
								issuer: 'https://idp.example',
								email: 'sso@example.test',
								created_at: '2026-10-01T00:00:00Z'
							}
						]
					},
					oidcEnabled: true,
					enrollmentVerified: true,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: true,
					enrollError: false
				},
				form: null
			}
		});

		expect(body).toContain('Single sign-on confirmed.');
		expect(body).toContain('name="username"');
		expect(body).toContain('name="new_password"');
		expect(body).not.toContain('name="current_password"');
		expect(body).not.toContain('Confirm with SSO');
	});

	it('renders standard password change and allows SSO disconnect for legacy oidc:-prefixed local accounts', () => {
		const { body } = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'legacy-1',
						profile_id: 'legacy-profile',
						username: 'oidc:legacy-reader',
						has_local_username: true,
						display_name: '',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						oidc_identities: [
							{
								id: 9,
								issuer: 'https://idp.example',
								email: 'legacy@example.test',
								created_at: '2026-10-01T00:00:00Z'
							}
						]
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(body).toContain('oidc:legacy-reader');
		expect(body).toContain('name="current_password"');
		expect(body).not.toContain('id="account-username"');
		expect(body).toContain('action="?/changeUsername"');
		expect(body).toContain('id="account-rename-username"');
		expect(body).toContain('action="?/unlink"');
	});

	it('renders distinct cause-specific recovery alerts for link and enrollment SSO errors', () => {
		const baseData = {
			...layoutThemeData,
			user: {
				id: 'sso-1',
				profile_id: 'sso-profile',
				username: '',
				has_local_username: false,
				display_name: 'SSO Reader',
				role: 'user' as const,
				must_change_password: false
			},
			methods: {
				password_enabled: false,
				has_local_username: false,
				enrollment_verified: false,
				oidc_identities: [
					{
						id: 7,
						issuer: 'https://idp.example',
						email: 'sso@example.test',
						created_at: '2026-10-01T00:00:00Z'
					}
				]
			},
			oidcEnabled: true,
			enrollmentVerified: false,
			forcePasswordChange: false,
			reauthenticationRequired: false,
			identityLinked: false,
			linkError: false as const,
			enrollConfirmed: false,
			enrollError: false as const
		};

		const renderMessages = [
			render(AccountPage, { props: { data: { ...baseData, linkError: 'conflict' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, linkError: 'expired' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, linkError: 'rate_limited' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, linkError: 'unavailable' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'mismatch' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'no_identity' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'stale_auth' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'expired' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'rate_limited' }, form: null } }).body,
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'unavailable' }, form: null } }).body
		];

		expect(renderMessages[0]).toContain('already linked to another Bookward account');
		expect(renderMessages[1]).toContain('link attempt expired');
		expect(renderMessages[2]).toContain('Too many single sign-on attempts');
		expect(renderMessages[3]).toContain('Single sign-on is temporarily unavailable');
		expect(renderMessages[4]).toContain('not linked to this account');
		expect(renderMessages[5]).toContain('Link a single sign-on identity to this account before confirming');
		expect(renderMessages[6]).toContain('did not confirm a fresh sign-in');
		expect(renderMessages[7]).toContain('confirmation expired');
		expect(renderMessages[8]).toContain('Too many single sign-on attempts');
		expect(renderMessages[9]).toContain('Single sign-on confirmation is temporarily unavailable');

		expect(
			render(AccountPage, { props: { data: { ...baseData, linkError: 'callback_https' }, form: null } }).body
		).toContain('The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL');
		expect(
			render(AccountPage, { props: { data: { ...baseData, linkError: 'issuer_https' }, form: null } }).body
		).toContain('The configured SSO issuer must use HTTPS');
		expect(
			render(AccountPage, { props: { data: { ...baseData, linkError: 'misconfigured' }, form: null } }).body
		).toContain('Single sign-on is misconfigured on this server');
		expect(
			render(AccountPage, { props: { data: { ...baseData, linkError: 'provider_error' }, form: null } }).body
		).toContain('The SSO provider returned an invalid discovery');
		expect(
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'callback_https' }, form: null } }).body
		).toContain('The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL');
		expect(
			render(AccountPage, { props: { data: { ...baseData, enrollError: 'provider_error' }, form: null } }).body
		).toContain('The SSO provider returned an invalid discovery');
	});

	it('renders updated Reset reading history copy with unchanged confirmation inputs and dispatches bookward:logout on delete redirect', () => {
		const { body } = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'reader-1',
						profile_id: 'reader-profile',
						username: 'reader',
						has_local_username: true,
						display_name: 'Reader',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						oidc_identities: []
					},
					oidcEnabled: false,
					enrollmentVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(body).toContain('curation feedback');
		expect(body).toContain('disconnect automatic Goodreads RSS polling');
		expect(body).toContain('queue fresh recommendations');
		expect(body).toContain('keeping your Shortlist, login account, configured sources, and profile backup snapshots');
		expect(body).toContain('id="reset-history-current-password"');
		expect(body).toContain('id="reset-history-confirm"');
		expect(body).toContain('pattern="RESET"');

		const source = readFileSync(resolve(import.meta.dirname, '+page.svelte'), 'utf8');
		expect(source).toContain("window.dispatchEvent(new CustomEvent('bookward:logout'))");
	});

	it('marks the current session without a self-revoke button and hides Sign out other sessions when only one session exists', () => {
		const { body } = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'reader-1',
						profile_id: 'reader-profile',
						username: 'reader',
						has_local_username: true,
						display_name: 'Reader',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						oidc_identities: []
					},
					sessions: [
						{
							session_id: 'sess_current_only',
							client_label: 'Firefox on macOS',
							auth_method: 'password',
							ip_prefix: '198.51.100.0/24',
							created_at: '2026-11-28T10:00:00+00:00',
							last_seen_at: '2026-11-28T11:30:00+00:00',
							expires_at: '2026-12-28T11:30:00+00:00',
							is_current: true
						}
					],
					oidcEnabled: false,
					enrollmentVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(body).toContain('Active sessions');
		expect(body).toContain('Firefox on macOS');
		expect(body).toContain('Current session');
		expect(body).toContain('198.51.100.0/24');
		expect(body).not.toContain('action="?/revokeSession"');
		expect(body).not.toContain('action="?/revokeOtherSessions"');
		expect(body).not.toContain('Sign out other sessions');
	});

	it('renders per-row Revoke and Sign out other sessions controls with profile bindings and opaque session IDs for multi-session SSO accounts', () => {
		const { body } = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'sso-2',
						profile_id: 'sso-multi-profile',
						username: '',
						has_local_username: false,
						display_name: 'SSO Reader',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: false,
						has_local_username: false,
						enrollment_verified: false,
						oidc_identities: [
							{
								id: 12,
								issuer: 'https://idp.example',
								email: 'sso@example.test',
								created_at: '2026-10-01T00:00:00Z'
							}
						]
					},
					sessions: [
						{
							session_id: 'sess_current_sso',
							client_label: 'Safari on iPhone',
							auth_method: 'oidc',
							ip_prefix: '2001:db8:abcd::/48',
							created_at: '2026-11-28T14:00:00+00:00',
							last_seen_at: '2026-11-28T14:05:00+00:00',
							expires_at: '2026-12-28T14:05:00+00:00',
							is_current: true
						},
						{
							session_id: 'sess_other_kobo',
							client_label: 'Kobo e-reader',
							auth_method: 'oidc',
							ip_prefix: '',
							created_at: '2026-11-25T09:00:00+00:00',
							last_seen_at: '2026-11-27T20:15:00+00:00',
							expires_at: '2026-12-27T20:15:00+00:00',
							is_current: false
						}
					],
					oidcEnabled: true,
					enrollmentVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(body).toContain('Safari on iPhone');
		expect(body).toContain('Kobo e-reader');
		expect(body).toContain('Current session');
		expect(body).toContain('Single sign-on');
		expect(body).toContain('2001:db8:abcd::/48');
		expect(body).toContain('action="?/revokeSession"');
		expect(body).toContain('name="session_id" value="sess_other_kobo"');
		expect(body).not.toContain('name="session_id" value="sess_current_sso"');
		expect(body).toContain('action="?/revokeOtherSessions"');
		expect(body).toContain('Sign out other sessions');
		expect(body).toContain('name="__profile_id" value="sso-multi-profile"');
		expect(body).not.toContain('token_hash');
	});

	it('renders InlineAlert warning banners with formatted wait duration and recovery help on HTTP 429 across changePassword, resetHistory, and deleteAccount', () => {
		const baseData = {
			...layoutThemeData,
			user: {
				id: 'reader-1',
				profile_id: 'reader-profile',
				username: 'reader',
				has_local_username: true,
				display_name: 'Reader',
				role: 'user' as const,
				must_change_password: false
			},
			methods: {
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			},
			oidcEnabled: false,
			enrollmentVerified: false,
			forcePasswordChange: false,
			reauthenticationRequired: false,
			identityLinked: false,
			linkError: false as const,
			enrollConfirmed: false,
			enrollError: false as const
		};

		for (const formId of ['changePassword', 'resetHistory', 'deleteAccount'] as const) {
			const { body } = render(AccountPage, {
				props: {
					data: baseData,
					form: {
						error: true,
						formId,
						message: '',
						fieldErrors: {},
						rateLimited: true,
						retryAfterSeconds: 420
					}
				}
			});
			expect(body).toContain('preset-tonal-warning');
			expect(body).toContain('Too many password attempts. Wait 7 minutes before trying again.');
			expect(body).toContain('Manage accounts');
			expect(body).toContain('auth_admin unlock');
		}

		// Also verify unconfirmed SSO branch renders rate-limit recovery guidance when rateLimited is set.
		const unconfirmedSso = render(AccountPage, {
			props: {
				data: {
					...baseData,
					user: {
						...baseData.user,
						username: '',
						has_local_username: false
					},
					methods: {
						password_enabled: false,
						has_local_username: false,
						enrollment_verified: false,
						oidc_identities: [
							{
								id: 1,
								issuer: 'https://idp.example',
								email: 'reader@example.test',
								created_at: '2026-10-01T00:00:00Z'
							}
						]
					},
					oidcEnabled: true
				},
				form: {
					error: true,
					formId: 'changePassword',
					message: '',
					fieldErrors: {},
					rateLimited: true,
					retryAfterSeconds: 90
				}
			}
		});
		expect(unconfirmedSso.body).toContain('preset-tonal-warning');
		expect(unconfirmedSso.body).toContain(
			'Too many password attempts. Wait 2 minutes before trying again.'
		);
		expect(unconfirmedSso.body).toContain('Manage accounts');
		expect(unconfirmedSso.body).toContain('auth_admin unlock');

		// Non-429 errors render error tone without lockout recovery guidance.
		const standardError = render(AccountPage, {
			props: {
				data: baseData,
				form: {
					error: true,
					formId: 'deleteAccount',
					message: 'Password verification is busy. Try again shortly.',
					fieldErrors: {},
					retryAfterSeconds: 1
				}
			}
		});
		expect(standardError.body).toContain('preset-tonal-error');
		expect(standardError.body).toContain('Password verification is busy. Try again shortly.');
		expect(standardError.body).not.toContain('auth_admin unlock');
	});

	it('keeps InlineAlert and PasswordActionAlert usages in account/+page.svelte free of p-* and text-* class overrides', () => {
		const source = readFileSync(
			fileURLToPath(new URL('./+page.svelte', import.meta.url)),
			'utf8'
		);
		const ast = parse(source, { modern: true });

		type ComponentNode = {
			name: string;
			attributes: Array<{
				type: string;
				name?: string;
				value?: true | Array<{ data?: string }>;
			}>;
		};
		const inlineAlerts: ComponentNode[] = [];
		const passwordAlerts: ComponentNode[] = [];
		const visit = (node: unknown) => {
			if (!node || typeof node !== 'object') return;
			const record = node as Record<string, unknown>;
			if (record.type === 'Component' && record.name === 'InlineAlert') {
				inlineAlerts.push(record as unknown as ComponentNode);
			} else if (record.type === 'Component' && record.name === 'PasswordActionAlert') {
				passwordAlerts.push(record as unknown as ComponentNode);
			}
			for (const [key, value] of Object.entries(record)) {
				if (key === 'attributes') continue;
				if (Array.isArray(value)) {
					for (const item of value) visit(item);
				} else if (value && typeof value === 'object') {
					visit(value);
				}
			}
		};
		visit(ast.fragment);

		expect(inlineAlerts.length).toBeGreaterThanOrEqual(4);
		expect(passwordAlerts).toHaveLength(6);
		for (const alert of [...inlineAlerts, ...passwordAlerts]) {
			const attrMap = new Map(
				alert.attributes
					.filter((attr) => attr.type === 'Attribute' && attr.name)
					.map((attr) => [
						attr.name!,
						Array.isArray(attr.value)
							? attr.value.map((part) => part.data ?? '').join('')
							: ''
					])
			);
			const cls = attrMap.get('class') ?? '';
			expect(cls).not.toMatch(/(?:^|\s)(?:p-\S+|text-\S+)(?:\s|$)/);
		}
	});

	it('isolates forced-password updates by hiding the back link and secondary sections while preserving next and header Sign out', () => {
		const { body } = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'temp-admin',
						profile_id: 'temp-admin-profile',
						username: 'temp-admin',
						has_local_username: true,
						display_name: 'Temp Admin',
						role: 'admin',
						must_change_password: true
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						recent_auth_verified: true,
						oidc_identities: []
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					recentAuthVerified: true,
					forcePasswordChange: true,
					next: '/admin',
					reauthenticationRequired: false,
					staleProfile: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(body).toContain('action="/auth/logout"');
		expect(body).toContain('Sign out');
		expect(body).toContain('name="next" value="/admin"');
		expect(body).toContain('Set a personal password before continuing.');
		expect(body).not.toContain('← Bookward');
		expect(body).not.toContain('Single sign-on');
		expect(body).not.toContain('Active sessions');
		expect(body).not.toContain('Reset reading history');
		expect(body).not.toContain('Delete account');
		expect(body).not.toContain('Manage accounts');
	});

	it('renders header Sign out and inline password or SSO step-up prompts without sign-out-and-back-in instructions', () => {
		const staleLocal = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'local-1',
						profile_id: 'local-profile',
						username: 'alice',
						has_local_username: true,
						display_name: 'Alice',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						recent_auth_verified: false,
						oidc_identities: []
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					recentAuthVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: true,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(staleLocal.body).toContain('← Bookward');
		expect(staleLocal.body).toContain('action="/auth/logout"');
		expect(staleLocal.body).toContain('action="?/confirmReauth"');
		expect(staleLocal.body).toContain('Confirm your password below before linking single sign-on.');
		expect(staleLocal.body).toContain('Confirm password');
		expect(staleLocal.body).not.toContain('sign out and sign back in');
		expect(staleLocal.body).not.toContain('Sign out and back in');

		const confirmedLocal = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'local-1',
						profile_id: 'local-profile',
						username: 'alice',
						has_local_username: true,
						display_name: 'Alice',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						recent_auth_verified: false,
						oidc_identities: []
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					recentAuthVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: true,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: {
					formId: 'confirmReauth',
					message: 'Password confirmed for the next 10 minutes.'
				}
			}
		});
		expect(confirmedLocal.body).toContain('Password confirmed for the next 10 minutes.');
		expect(confirmedLocal.body).toContain('Link SSO identity');
		expect(confirmedLocal.body).not.toContain('action="?/confirmReauth"');
	});

	it('preserves forced-password isolation, next target, and OIDC recovery alerts across link, enroll, and stale-profile returns', () => {
		const failedForcedLink = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'alice-1',
						profile_id: 'alice-profile',
						username: 'alice',
						has_local_username: true,
						display_name: 'Alice',
						role: 'admin',
						must_change_password: true
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						recent_auth_verified: true,
						oidc_identities: []
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					recentAuthVerified: true,
					forcePasswordChange: true,
					next: '/admin',
					reauthenticationRequired: false,
					staleProfile: false,
					identityLinked: false,
					linkError: 'conflict',
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(failedForcedLink.body).toContain('Set a personal password before continuing.');
		expect(failedForcedLink.body).toContain('already linked to another Bookward account');
		expect(failedForcedLink.body).toContain('action="?/changePassword"');
		expect(failedForcedLink.body).toContain('name="next" value="/admin"');
		expect(failedForcedLink.body).not.toContain('← Bookward');
		expect(failedForcedLink.body).not.toContain('Single sign-on');
		expect(failedForcedLink.body).not.toContain('Manage accounts');

		const expiredForcedEnroll = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'sso-forced-1',
						profile_id: 'sso-forced-profile',
						username: '',
						has_local_username: false,
						display_name: 'SSO Reader',
						role: 'admin',
						must_change_password: true
					},
					methods: {
						password_enabled: false,
						has_local_username: false,
						enrollment_verified: false,
						recent_auth_verified: false,
						oidc_identities: [
							{
								id: 1,
								issuer: 'https://idp.example',
								email: 'sso@example.test',
								created_at: '2026-10-01T00:00:00Z'
							}
						]
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					recentAuthVerified: false,
					forcePasswordChange: true,
					next: '/admin',
					reauthenticationRequired: false,
					staleProfile: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: 'expired'
				},
				form: null
			}
		});

		expect(expiredForcedEnroll.body).toContain('Set a personal password before continuing.');
		expect(expiredForcedEnroll.body).toContain(
			'The single sign-on confirmation expired or could not be verified.'
		);
		expect(expiredForcedEnroll.body).toContain(
			'/auth/oidc/start?intent=enroll&amp;profile_id=sso-forced-profile&amp;force_password_change=1&amp;next=%2Faccount%3Fnext%3D%252Fadmin'
		);
		expect(expiredForcedEnroll.body).not.toContain('← Bookward');
		expect(expiredForcedEnroll.body).not.toContain('Active sessions');

		const staleProfileReturn = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'alice-1',
						profile_id: 'active-alice-profile',
						username: 'alice',
						has_local_username: true,
						display_name: 'Alice Active',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						recent_auth_verified: true,
						oidc_identities: []
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					recentAuthVerified: true,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					staleProfile: true,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});

		expect(staleProfileReturn.body).toContain('different profile');
		expect(staleProfileReturn.body).toContain('Reload');
		expect(staleProfileReturn.body).toContain(
			'/auth/oidc/start?intent=link&amp;profile_id=active-alice-profile'
		);
	});

	it('renders self-service Profile display name and step-up Username sections while hiding Username for SSO-only accounts and hiding both during forced password change', () => {
		const localBlankDisplay = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'alice-1',
						profile_id: 'alice-profile',
						username: 'alice',
						has_local_username: true,
						display_name: '',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						oidc_identities: []
					},
					oidcEnabled: false,
					enrollmentVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});
		expect(localBlankDisplay.body).toContain('Signed in as <strong>alice</strong>.');
		expect(localBlankDisplay.body).toContain('action="?/updateProfile"');
		expect(localBlankDisplay.body).toContain('id="account-display-name"');
		expect(localBlankDisplay.body).toContain('Leave blank to display your username (alice).');
		expect(localBlankDisplay.body).toContain('action="?/changeUsername"');
		expect(localBlankDisplay.body).toContain('id="account-rename-username"');
		expect(localBlankDisplay.body).toContain('id="account-username-current-password"');

		const ssoBlankDisplay = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'sso-1',
						profile_id: 'sso-profile',
						username: 'oidc:opaque-id',
						has_local_username: false,
						display_name: '',
						role: 'user',
						must_change_password: false
					},
					methods: {
						password_enabled: false,
						has_local_username: false,
						enrollment_verified: false,
						oidc_identities: [
							{
								id: 3,
								issuer: 'https://idp.example',
								email: 'sso@example.test',
								created_at: '2026-10-01T00:00:00Z'
							}
						]
					},
					oidcEnabled: true,
					enrollmentVerified: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});
		expect(ssoBlankDisplay.body).toContain('Signed in as <strong>SSO user</strong>.');
		expect(ssoBlankDisplay.body).not.toContain('oidc:opaque-id');
		expect(ssoBlankDisplay.body).toContain('action="?/updateProfile"');
		expect(ssoBlankDisplay.body).not.toContain('action="?/changeUsername"');

		const forcedChange = render(AccountPage, {
			props: {
				data: {
					...layoutThemeData,
					user: {
						id: 'forced-1',
						profile_id: 'forced-profile',
						username: 'forced-reader',
						has_local_username: true,
						display_name: 'Forced Reader',
						role: 'user',
						must_change_password: true
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						enrollment_verified: false,
						oidc_identities: []
					},
					oidcEnabled: false,
					enrollmentVerified: false,
					forcePasswordChange: true,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
					enrollConfirmed: false,
					enrollError: false
				},
				form: null
			}
		});
		expect(forcedChange.body).not.toContain('action="?/updateProfile"');
		expect(forcedChange.body).not.toContain('action="?/changeUsername"');
	});
});
