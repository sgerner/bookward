import { readFileSync } from 'node:fs';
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
		expect(body).not.toContain('name="username"');
		expect(body).toContain('action="?/unlink"');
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
			linkError: false,
			enrollConfirmed: false,
			enrollError: false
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

	it('keeps InlineAlert usages in account/+page.svelte free of p-* and text-* class overrides', () => {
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
		const alerts: ComponentNode[] = [];
		const visit = (node: unknown) => {
			if (!node || typeof node !== 'object') return;
			const record = node as Record<string, unknown>;
			if (record.type === 'Component' && record.name === 'InlineAlert') {
				alerts.push(record as unknown as ComponentNode);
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

		expect(alerts.length).toBeGreaterThanOrEqual(6);
		for (const alert of alerts) {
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
			expect(['warning', 'error', 'success', 'info']).toContain(attrMap.get('tone'));
			expect(['sm', 'md']).toContain(attrMap.get('size'));
			const cls = attrMap.get('class') ?? '';
			expect(cls).not.toMatch(/(?:^|\s)(?:p-\S+|text-\S+)(?:\s|$)/);
		}
	});
});
