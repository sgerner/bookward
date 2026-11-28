import { describe, expect, it } from 'vitest';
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
		expect(body).not.toContain('name="username"');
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
	});
});
