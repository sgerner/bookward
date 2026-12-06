import { render } from 'svelte/server';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import LoginPage from '../routes/login/+page.svelte';
import AccountPage from '../routes/account/+page.svelte';
import AdminPage from '../routes/admin/+page.svelte';
import { CdpBrowserSession, compileSvelteClientBundle } from './components/svelte-dom-test-harness';

function duplicateIds(html: string): string[] {
	const seen = new Set<string>();
	const duplicates = new Set<string>();
	for (const match of html.matchAll(/\bid="([^"]+)"/g)) {
		const id = match[1]!;
		if (seen.has(id)) duplicates.add(id);
		seen.add(id);
	}
	return [...duplicates];
}

function stripHtmlComments(html: string): string {
	let out = '';
	let cursor = 0;
	while (cursor < html.length) {
		const commentStart = html.indexOf('<!--', cursor);
		if (commentStart === -1) {
			out += html.slice(cursor);
			break;
		}
		out += html.slice(cursor, commentStart);
		const commentEnd = html.indexOf('-->', commentStart + 4);
		if (commentEnd === -1) {
			out += html.slice(commentStart);
			break;
		}
		cursor = commentEnd + 3;
	}
	return out;
}

function labelInnerHtml(html: string, forId: string): string | null {
	const marker = `<label for="${forId}"`;
	const start = html.indexOf(marker);
	if (start === -1) return null;
	const afterMarker = html[start + marker.length];
	if (afterMarker !== ' ' && afterMarker !== '>') return null;
	const openEnd = html.indexOf('>', start + marker.length);
	if (openEnd === -1) return null;
	const closeStart = html.indexOf('</label>', openEnd + 1);
	if (closeStart === -1) return null;
	return stripHtmlComments(html.slice(openEnd + 1, closeStart));
}

function openingTagById(html: string, id: string): string | null {
	const marker = `id="${id}"`;
	const idPos = html.indexOf(marker);
	if (idPos === -1) return null;
	const tagStart = html.lastIndexOf('<', idPos);
	if (tagStart === -1) return null;
	const tagEnd = html.indexOf('>', idPos + marker.length);
	if (tagEnd === -1) return null;
	return html.slice(tagStart, tagEnd + 1);
}

function countOpeningTags(html: string, tagName: string, requiredAttr?: string): number {
	const prefix = `<${tagName}`;
	let count = 0;
	let cursor = 0;
	while (cursor < html.length) {
		const start = html.indexOf(prefix, cursor);
		if (start === -1) break;
		const nextChar = html[start + prefix.length];
		if (nextChar === ' ' || nextChar === '>' || nextChar === '\n' || nextChar === '\t') {
			const end = html.indexOf('>', start + prefix.length);
			if (end === -1) break;
			const tag = html.slice(start, end + 1);
			if (!requiredAttr || tag.includes(requiredAttr)) {
				count += 1;
			}
			cursor = end + 1;
		} else {
			cursor = start + prefix.length;
		}
	}
	return count;
}

const baseLoginData = {
	setup_required: false,
	local_login_enabled: true,
	oidc_enabled: false,
	next: '/',
	auto_sso: false,
	manual_login: false,
	error: ''
};

describe('auth form accessibility SSR markup', () => {
	it('renders /login setup password rule outside the label and binds field errors with aria-invalid', () => {
		const html = render(LoginPage, {
			props: {
				data: { ...baseLoginData, setup_required: true },
				form: {
					formId: 'setup',
					error: true,
					message: 'Use a password between 12 and 1024 characters.',
					fieldErrors: { password: 'Use a password between 12 and 1024 characters.' },
					values: { username: 'admin' }
				}
			} as never
		}).body;

		expect(duplicateIds(html)).toEqual([]);
		expect(html).not.toMatch(/<label[^>]*>[\s\S]*12 characters[\s\S]*<\/label>/);
		expect(html).toContain('id="setup-password-hint"');
		expect(html).toContain('id="setup-password-error"');
		expect(html).toContain('aria-describedby="setup-password-error setup-password-hint"');
		expect(html).toContain('aria-invalid="true"');
		expect(html).toContain('value="admin"');
	});

	it('renders a shared #login-error-summary and marks both username and password aria-invalid on 401 credential failures', () => {
		const html = render(LoginPage, {
			props: {
				data: baseLoginData,
				form: {
					formId: 'login',
					error: true,
					credentialError: true,
					message: 'Username or password is incorrect.',
					fieldErrors: {},
					values: { username: 'reader' }
				}
			} as never
		}).body;

		expect(duplicateIds(html)).toEqual([]);
		expect(html).toContain('id="login-error-summary"');
		expect(html).toContain('Username or password is incorrect.');
		expect(html).toMatch(
			/id="login-username"[^>]*aria-describedby="login-error-summary"[^>]*aria-invalid="true"/
		);
		expect(html).toMatch(
			/id="login-password"[^>]*aria-describedby="login-error-summary"[^>]*aria-invalid="true"/
		);
		expect(html).not.toContain('id="login-password-error"');
	});

	it('renders /account 12-character password hint and normalized unlink banners', () => {
		const baseAccountData = {
			user: {
				id: 'u-1',
				profile_id: 'prof-1',
				username: 'alice',
				display_name: 'Alice',
				role: 'user',
				must_change_password: false
			},
			methods: {
				password_enabled: true,
				oidc_identities: [
					{ id: 1, issuer: 'https://sso-a.example', email: 'alice@a.example', created_at: '' },
					{ id: 2, issuer: 'https://sso-b.example', email: 'alice@b.example', created_at: '' }
				]
			},
			oidcEnabled: true,
			forcePasswordChange: false,
			reauthenticationRequired: false,
			identityLinked: false,
			linkError: false
		};

		const html = render(AccountPage, {
			props: {
				data: baseAccountData,
				form: {
					formId: 'changePassword',
					error: true,
					message: 'Use a password between 12 and 1024 characters.',
					fieldErrors: { new_password: 'Use a password between 12 and 1024 characters.' }
				}
			} as never
		}).body;

		expect(duplicateIds(html)).toEqual([]);
		for (const labelMatch of html.matchAll(/<label\b[^>]*>([\s\S]*?)<\/label>/g)) {
			expect(labelMatch[1]).not.toContain('12 characters');
		}
		expect(html).toContain('aria-describedby="account-new-password-error account-new-password-hint"');
		expect(html).not.toMatch(/id="account-current-password"[^>]*aria-invalid="true"/);

		const unlinkErrorHtml = render(AccountPage, {
			props: {
				data: baseAccountData,
				form: {
					formId: 'unlink',
					error: true,
					message: 'Add a password before removing the last sign-in method.',
					fieldErrors: {}
				}
			} as never
		}).body;
		expect(unlinkErrorHtml).toContain('Add a password before removing the last sign-in method.');
		expect((unlinkErrorHtml.match(/role="alert"/g) ?? []).length).toBe(1);

		const resetErrorHtml = render(AccountPage, {
			props: {
				data: baseAccountData,
				form: {
					formId: 'resetHistory',
					error: true,
					message: 'Type RESET to confirm resetting your reading history.',
					fieldErrors: { confirm: 'Type RESET to confirm resetting your reading history.' }
				}
			} as never
		}).body;
		expect(duplicateIds(resetErrorHtml)).toEqual([]);
		expect(resetErrorHtml).toContain(
			'id="reset-history-confirm" aria-describedby="reset-history-confirm-error reset-history-confirm-hint" aria-invalid="true"'
		);

		const deleteErrorHtml = render(AccountPage, {
			props: {
				data: baseAccountData,
				form: {
					formId: 'deleteAccount',
					error: true,
					message: 'The installation must retain an active administrator',
					fieldErrors: {}
				}
			} as never
		}).body;
		expect(duplicateIds(deleteErrorHtml)).toEqual([]);
		expect(deleteErrorHtml).toContain('The installation must retain an active administrator');
		expect((deleteErrorHtml.match(/role="alert"/g) ?? []).length).toBe(1);
	});

	it('scopes /admin resetPassword errors to the submitted account without duplicate IDs or unrelated alerts', () => {
		const html = render(AdminPage, {
			props: {
				data: {
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active'
						},
						{
							id: 'user-2',
							profile_id: 'prof-2',
							username: 'alice',
							display_name: 'Alice',
							role: 'user',
							status: 'active'
						},
						{
							id: 'user-3',
							profile_id: 'prof-3',
							username: 'bob',
							display_name: 'Bob',
							role: 'user',
							status: 'active'
						}
					]
				},
				form: {
					formId: 'resetPassword-user-2',
					error: true,
					message: 'Use a password between 12 and 1024 characters.',
					fieldErrors: { password: 'Use a password between 12 and 1024 characters.' }
				}
			} as never
		}).body;

		expect(duplicateIds(html)).toEqual([]);
		expect(html).toContain(
			'id="reset-password-user-2" aria-describedby="reset-password-user-2-error reset-password-user-2-hint" aria-invalid="true"'
		);
		expect(html).toContain('id="reset-password-user-3" aria-describedby="reset-password-user-3-hint"');
		expect(html).not.toContain('reset-password-user-3-error');
		expect((html.match(/role="alert"/g) ?? []).length).toBe(0);

		const statusAlertHtml = render(AdminPage, {
			props: {
				data: {
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active'
						},
						{
							id: 'user-2',
							profile_id: 'prof-2',
							username: 'alice',
							display_name: 'Alice',
							role: 'user',
							status: 'active'
						},
						{
							id: 'user-3',
							profile_id: 'prof-3',
							username: 'bob',
							display_name: 'Bob',
							role: 'user',
							status: 'active'
						}
					]
				},
				form: {
					formId: 'setStatus-user-2',
					error: true,
					message: 'Cannot disable account.',
					fieldErrors: {}
				}
			} as never
		}).body;
		expect((statusAlertHtml.match(/role="alert"/g) ?? []).length).toBe(1);

		const missingAccountHtml = render(AdminPage, {
			props: {
				data: {
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active'
						}
					]
				},
				form: {
					formId: 'setStatus',
					error: true,
					message: 'Choose a valid account.',
					fieldErrors: {}
				}
			} as never
		}).body;
		expect(missingAccountHtml).toContain('Choose a valid account.');
		expect((missingAccountHtml.match(/role="alert"/g) ?? []).length).toBe(1);

		const unmatchedAccountHtml = render(AdminPage, {
			props: {
				data: {
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active'
						}
					]
				},
				form: {
					formId: 'resetPassword-deleted-user',
					error: true,
					message: 'Account not found.',
					fieldErrors: {}
				}
			} as never
		}).body;
		expect(unmatchedAccountHtml).toContain('Account not found.');
		expect((unmatchedAccountHtml.match(/role="alert"/g) ?? []).length).toBe(1);
	});

	it('preserves native HTML constraints without static novalidate, adds pattern titles, and names /account and /admin landmarks in SSR HTML', () => {
		const setupHtml = render(LoginPage, {
			props: { data: { ...baseLoginData, setup_required: true }, form: null } as never
		}).body;
		const loginHtml = render(LoginPage, {
			props: { data: baseLoginData, form: null } as never
		}).body;
		const accountHtml = render(AccountPage, {
			props: {
				data: {
					user: {
						id: 'u-1',
						profile_id: 'prof-1',
						username: 'alice',
						display_name: 'Alice',
						role: 'admin',
						must_change_password: false
					},
					methods: { password_enabled: true, oidc_identities: [] },
					oidcEnabled: true,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false
				},
				form: null
			} as never
		}).body;
		const adminHtml = render(AdminPage, {
			props: {
				data: {
					user: { id: 'admin-1', profile_id: 'prof-admin' },
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active'
						},
						{
							id: 'user-2',
							profile_id: 'prof-2',
							username: 'alice',
							display_name: 'Alice',
							role: 'user',
							status: 'active'
						}
					]
				},
				form: null
			} as never
		}).body;

		for (const html of [setupHtml, loginHtml, accountHtml, adminHtml]) {
			expect(duplicateIds(html)).toEqual([]);
			expect(html).not.toMatch(/\bnovalidate\b/i);
		}

		const setupUsernameTag = openingTagById(setupHtml, 'setup-username') ?? '';
		expect(setupUsernameTag).toContain('required');
		expect(setupUsernameTag).toContain('maxlength="160"');
		const setupPasswordTag = openingTagById(setupHtml, 'setup-password') ?? '';
		expect(setupPasswordTag).toContain('minlength="12"');
		expect(setupPasswordTag).toContain('required');
		const loginUsernameTag = openingTagById(loginHtml, 'login-username') ?? '';
		expect(loginUsernameTag).toContain('required');
		expect(loginUsernameTag).toContain('maxlength="160"');
		const loginPasswordTag = openingTagById(loginHtml, 'login-password') ?? '';
		expect(loginPasswordTag).toContain('required');

		expect(labelInnerHtml(accountHtml, 'account-current-password')).toBe(
			'Current password<span class="sr-only"> to change your password</span>'
		);
		expect(labelInnerHtml(accountHtml, 'reset-history-current-password')).toBe(
			'Current password<span class="sr-only"> to reset your reading history</span>'
		);
		expect(labelInnerHtml(accountHtml, 'delete-account-current-password')).toBe(
			'Current password<span class="sr-only"> to delete your account</span>'
		);
		expect(labelInnerHtml(accountHtml, 'reset-history-confirm')).toBe(
			'Confirmation<span class="sr-only"> to reset your reading history</span>'
		);
		expect(labelInnerHtml(accountHtml, 'delete-account-confirm')).toBe(
			'Confirmation<span class="sr-only"> to delete your account</span>'
		);

		const adversarialComments =
			'<label for="account-current-password">Current password<!--' +
			'--><!--'.repeat(5000) +
			'X<span class="sr-only"> to change your password</span></label>';
		expect(labelInnerHtml(adversarialComments, 'account-current-password')).toBe(
			'Current password<!--X<span class="sr-only"> to change your password</span>'
		);

		const resetConfirmTag = openingTagById(accountHtml, 'reset-history-confirm') ?? '';
		expect(resetConfirmTag).toContain('pattern="RESET"');
		expect(resetConfirmTag).toContain('title="Type RESET in uppercase to confirm."');
		expect(resetConfirmTag).toContain('required');

		const deleteConfirmTag = openingTagById(accountHtml, 'delete-account-confirm') ?? '';
		expect(deleteConfirmTag).toContain('pattern="DELETE"');
		expect(deleteConfirmTag).toContain('title="Type DELETE in uppercase to confirm."');
		expect(deleteConfirmTag).toContain('required');

		for (const headingId of [
			'account-password-heading',
			'account-sso-heading',
			'account-sessions-heading',
			'account-reset-history-heading',
			'account-delete-heading'
		]) {
			expect(accountHtml).toContain(`aria-labelledby="${headingId}"`);
			expect(accountHtml).toContain(`id="${headingId}"`);
		}
		expect(countOpeningTags(accountHtml, 'section')).toBe(5);
		expect(countOpeningTags(accountHtml, 'section', 'aria-labelledby="')).toBe(5);

		for (const headingId of [
			'admin-create-account-heading',
			'admin-accounts-heading',
			'admin-backups-heading',
			'account-heading-admin-1',
			'account-heading-user-2'
		]) {
			expect(adminHtml).toContain(`aria-labelledby="${headingId}"`);
			expect(adminHtml).toContain(`id="${headingId}"`);
		}
		expect(countOpeningTags(adminHtml, 'section')).toBe(3);
		expect(countOpeningTags(adminHtml, 'section', 'aria-labelledby="')).toBe(3);
		expect(countOpeningTags(adminHtml, 'article')).toBe(2);
		expect(countOpeningTags(adminHtml, 'article', 'aria-labelledby="')).toBe(2);
	});
});

type RawAxNode = {
	ignored?: boolean;
	role?: { value?: string };
	name?: { value?: string };
};

describe('auth form progressive validation and landmarks in Chromium AXTree', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/__virtual_form_a11y_entry.ts',
			files: {
				'src/lib/__virtual_FormA11yHost.svelte': `
					<script lang="ts">
						import LoginPage from '../routes/login/+page.svelte';
						import AccountPage from '../routes/account/+page.svelte';
						import AdminPage from '../routes/admin/+page.svelte';

						let activeRoute = $state<'login' | 'account' | 'admin' | null>(null);
						let routeData = $state<Record<string, unknown>>({});
						let routeForm = $state<Record<string, unknown> | null>(null);

						(window as unknown as Record<string, unknown>).__setRoute = (
							nextRoute: 'login' | 'account' | 'admin' | null,
							nextData: Record<string, unknown> = {},
							nextForm: Record<string, unknown> | null = null,
						) => {
							activeRoute = nextRoute;
							routeData = nextData;
							routeForm = nextForm;
						};

						(window as unknown as Record<string, unknown>).__setForm = (
							nextForm: Record<string, unknown> | null,
						) => {
							routeForm = nextForm;
						};
					</script>

					{#if activeRoute === 'login'}
						<LoginPage data={routeData as never} form={routeForm as never} />
					{:else if activeRoute === 'account'}
						<AccountPage data={routeData as never} form={routeForm as never} />
					{:else if activeRoute === 'admin'}
						<AdminPage data={routeData as never} form={routeForm as never} />
					{/if}
				`,
				'src/lib/__virtual_form_a11y_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import { enhanceValidatedForm } from './form-errors.ts';
					import Host from './__virtual_FormA11yHost.svelte';

					mount(Host, { target: document.getElementById('app')! });
					(window as unknown as Record<string, unknown>).__flush = flushSync;
					(window as unknown as Record<string, unknown>).__enhanceValidatedForm = enhanceValidatedForm;
				`
			}
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	async function getAxNodesByRole(role: string): Promise<Array<{ role: string; name: string }>> {
		const res = (await session.send('Accessibility.getFullAXTree')) as { nodes?: RawAxNode[] };
		return (res.nodes ?? [])
			.filter((n) => !n.ignored && n.role?.value === role)
			.map((n) => ({ role: String(n.role?.value ?? ''), name: String(n.name?.value ?? '') }));
	}

	it('exposes 5 named region landmarks, unique Current password and Confirmation names, and pattern title hints on /account', async () => {
		await session.evaluate(`
			(() => {
				window.__setRoute('account', {
					user: {
						id: 'u-1',
						profile_id: 'prof-1',
						username: 'alice',
						display_name: 'Alice',
						role: 'admin',
						must_change_password: false,
					},
					methods: {
						password_enabled: true,
						oidc_identities: [
							{ id: 1, issuer: 'https://sso.example', email: 'alice@sso.example', created_at: '' },
						],
					},
					oidcEnabled: true,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
				}, null);
				window.__flush();
			})()
		`);

		const regions = await getAxNodesByRole('region');
		expect(regions.map((r) => r.name)).toEqual([
			'Password',
			'Single sign-on',
			'Active sessions',
			'Reset reading history',
			'Delete account'
		]);

		const textboxes = await getAxNodesByRole('textbox');
		const textboxNames = textboxes.map((t) => t.name);
		expect(new Set(textboxNames).size).toBe(textboxNames.length);
		expect([...textboxNames].sort()).toEqual(
			[
				'Current password to change your password',
				'New password',
				'Current password to reset your reading history',
				'Confirmation to reset your reading history',
				'Current password to delete your account',
				'Confirmation to delete your account'
			].sort()
		);

		expect(await session.getAxSummary('#account-current-password')).toEqual({
			role: 'textbox',
			name: 'Current password to change your password',
			description: ''
		});
		expect(await session.getAxSummary('#reset-history-current-password')).toEqual({
			role: 'textbox',
			name: 'Current password to reset your reading history',
			description: ''
		});
		expect(await session.getAxSummary('#delete-account-current-password')).toEqual({
			role: 'textbox',
			name: 'Current password to delete your account',
			description: ''
		});
		expect(await session.getAxSummary('#reset-history-confirm')).toEqual({
			role: 'textbox',
			name: 'Confirmation to reset your reading history',
			description: 'Type RESET in uppercase to confirm.'
		});
		expect(await session.getAxSummary('#delete-account-confirm')).toEqual({
			role: 'textbox',
			name: 'Confirmation to delete your account',
			description: 'Type DELETE in uppercase to confirm.'
		});

		for (const name of textboxNames.filter((n) => n.startsWith('Current password'))) {
			expect(name.startsWith('Current password ')).toBe(true);
		}
		for (const name of textboxNames.filter((n) => n.startsWith('Confirmation'))) {
			expect(name.startsWith('Confirmation ')).toBe(true);
		}

		const domCheck = await session.evaluate<{
			resetTitle: string | null;
			deleteTitle: string | null;
			formNoValidateStates: Record<string, boolean>;
			restoredOnDestroy: boolean;
		}>(`
			(() => {
				const forms = Array.from(document.querySelectorAll('form'));
				const formNoValidateStates = Object.fromEntries(
					forms.map((f) => [f.getAttribute('action') ?? '', f.noValidate]),
				);
				const standalone = document.createElement('form');
				const handle = window.__enhanceValidatedForm(standalone);
				const mountedTrue = standalone.noValidate === true;
				handle.destroy();
				const restoredOnDestroy = mountedTrue && standalone.noValidate === false;
				return {
					resetTitle: document.getElementById('reset-history-confirm')?.getAttribute('title') ?? null,
					deleteTitle: document.getElementById('delete-account-confirm')?.getAttribute('title') ?? null,
					formNoValidateStates,
					restoredOnDestroy,
				};
			})()
		`);

		expect(domCheck.resetTitle).toBe('Type RESET in uppercase to confirm.');
		expect(domCheck.deleteTitle).toBe('Type DELETE in uppercase to confirm.');
		expect(domCheck.formNoValidateStates['?/changePassword']).toBe(true);
		expect(domCheck.formNoValidateStates['?/resetHistory']).toBe(true);
		expect(domCheck.formNoValidateStates['?/deleteAccount']).toBe(true);
		expect(domCheck.restoredOnDestroy).toBe(true);
	});

	it('exposes 3 named region landmarks and named per-account article landmarks on /admin', async () => {
		await session.evaluate(`
			(() => {
				window.__setRoute('admin', {
					user: { id: 'admin-1', profile_id: 'prof-admin' },
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active',
						},
						{
							id: 'user-2',
							profile_id: 'prof-2',
							username: 'alice',
							display_name: 'Alice',
							role: 'user',
							status: 'active',
						},
						{
							id: 'sso-3',
							profile_id: 'prof-3',
							username: '',
							has_local_username: false,
							display_name: 'Casey SSO',
							role: 'user',
							status: 'active',
						},
					],
				}, null);
				window.__flush();
			})()
		`);

		const regions = await getAxNodesByRole('region');
		expect(regions.map((r) => r.name)).toEqual([
			'Create an account',
			'Accounts',
			'Account registry backups'
		]);

		const articles = await getAxNodesByRole('article');
		expect(articles.map((a) => a.name)).toEqual(['Admin', 'Alice', 'Casey SSO']);
	});

	it('suppresses native popups via noValidate and focuses aria-invalid controls with #id-error across all 8 FormField forms', async () => {
		async function submitFormAndInspect(options: {
			formSelector: string;
			fillValues?: Record<string, string>;
			failureFormState: Record<string, unknown>;
			expectedErrorControlId: string;
		}) {
			return session.evaluate<{
				noValidate: boolean;
				invalidEvents: number;
				ariaInvalid: string | null;
				errorElementText: string | null;
				activeElementId: string | null;
				sawBusyDuringSubmit: boolean;
			}>(`
				(async () => {
					const opts = ${JSON.stringify(options)};
					const formEl = document.querySelector(opts.formSelector);
					if (!formEl) throw new Error('Missing form: ' + opts.formSelector);
					const details = formEl.closest('details');
					if (details) details.open = true;

					let invalidEvents = 0;
					const onInvalid = () => { invalidEvents += 1; };
					formEl.addEventListener('invalid', onInvalid, true);

					for (const [selector, val] of Object.entries(opts.fillValues ?? {})) {
						const input = formEl.querySelector(selector);
						if (input) input.value = val;
					}

					let sawBusyDuringSubmit = false;
					let resolveDone;
					const donePromise = new Promise((r) => { resolveDone = r; });

					window.__mockFormAction = async ({ submitter, formElement: submittedForm }) => {
						window.__flush();
						const btn = submitter ?? submittedForm.querySelector('button[type="submit"]');
						if (
							btn &&
							btn.getAttribute('aria-busy') === 'true' &&
							!btn.disabled &&
							btn.getAttribute('aria-disabled') === 'true'
						) {
							sawBusyDuringSubmit = true;
						}
						return {
							result: { type: 'failure', status: 400, data: opts.failureFormState },
							apply: async () => {
								window.__setForm(opts.failureFormState);
								window.__flush();
							},
						};
					};

					const origSubmitListener = formEl;
					formEl.requestSubmit();
					await new Promise((r) => setTimeout(r, 30));
					window.__flush();
					resolveDone(true);
					await donePromise;
					formEl.removeEventListener('invalid', onInvalid, true);

					const ctrl = document.getElementById(opts.expectedErrorControlId);
					const errEl = document.getElementById(opts.expectedErrorControlId + '-error');
					return {
						noValidate: formEl.noValidate,
						invalidEvents,
						ariaInvalid: ctrl ? ctrl.getAttribute('aria-invalid') : null,
						errorElementText: errEl ? (errEl.textContent ?? '').trim() : null,
						activeElementId: document.activeElement ? document.activeElement.id : null,
						sawBusyDuringSubmit,
					};
				})()
			`);
		}

		// 1. /login ?/setup
		await session.evaluate(`
			(() => {
				window.__setRoute('login', {
					setup_required: true,
					local_login_enabled: true,
					oidc_enabled: false,
					next: '/',
					auto_sso: false,
					manual_login: false,
					error: '',
				}, null);
				window.__flush();
			})()
		`);
		const setupRes = await submitFormAndInspect({
			formSelector: 'form[action="?/setup"]',
			fillValues: { 'input[name="username"]': 'admin', 'input[name="password"]': 'short' },
			failureFormState: {
				formId: 'setup',
				error: true,
				message: 'Use a password between 12 and 1024 characters.',
				fieldErrors: { password: 'Use a password between 12 and 1024 characters.' },
				values: { username: 'admin' }
			},
			expectedErrorControlId: 'setup-password'
		});
		expect(setupRes).toEqual({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Use a password between 12 and 1024 characters.',
			activeElementId: 'setup-password',
			sawBusyDuringSubmit: true
		});

		// 2. /login ?/login
		await session.evaluate(`
			(() => {
				window.__setRoute('login', {
					setup_required: false,
					local_login_enabled: true,
					oidc_enabled: false,
					next: '/',
					auto_sso: false,
					manual_login: false,
					error: '',
				}, null);
				window.__flush();
			})()
		`);
		const loginRes = await submitFormAndInspect({
			formSelector: 'form[action="?/login"]',
			fillValues: { 'input[name="username"]': '', 'input[name="password"]': '' },
			failureFormState: {
				formId: 'login',
				error: true,
				message: 'Enter your username and password.',
				fieldErrors: {
					username: 'Enter your username.',
					password: 'Enter your password.'
				},
				values: { username: '' }
			},
			expectedErrorControlId: 'login-username'
		});
		expect(loginRes).toEqual({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Enter your username.',
			activeElementId: 'login-username',
			sawBusyDuringSubmit: true
		});

		// 3, 4, 5. /account ?/changePassword, ?/resetHistory, ?/deleteAccount (+ localStorage cleanup)
		await session.evaluate(`
			(() => {
				window.__setRoute('account', {
					user: {
						id: 'u-1',
						profile_id: 'prof-1',
						username: 'alice',
						display_name: 'Alice',
						role: 'user',
						must_change_password: false,
					},
					methods: { password_enabled: true, oidc_identities: [] },
					oidcEnabled: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
				}, null);
				window.__flush();
			})()
		`);

		const changePwRes = await submitFormAndInspect({
			formSelector: 'form[action="?/changePassword"]',
			fillValues: {
				'input[name="current_password"]': 'CurrentValid123!',
				'input[name="new_password"]': 'short'
			},
			failureFormState: {
				formId: 'changePassword',
				error: true,
				message: 'Use a password between 12 and 1024 characters.',
				fieldErrors: { new_password: 'Use a password between 12 and 1024 characters.' }
			},
			expectedErrorControlId: 'account-new-password'
		});
		expect(changePwRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Use a password between 12 and 1024 characters.',
			activeElementId: 'account-new-password'
		});

		await session.evaluate(`
			(() => {
				window.__setRoute('account', {
					user: {
						id: 'sso-1',
						profile_id: 'prof-sso',
						username: '',
						has_local_username: false,
						display_name: 'SSO Reader',
						role: 'user',
						must_change_password: false,
					},
					methods: {
						password_enabled: false,
						has_local_username: false,
						enrollment_verified: true,
						oidc_identities: [
							{ id: 7, issuer: 'https://idp.example', email: 'sso@idp.example', created_at: '' },
						],
					},
					oidcEnabled: true,
					enrollmentVerified: true,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
				}, null);
				window.__flush();
			})()
		`);
		const enrollUsernameRes = await submitFormAndInspect({
			formSelector: 'form[action="?/changePassword"]',
			fillValues: {
				'input[name="username"]': '',
				'input[name="new_password"]': 'ValidEnrollPass123!'
			},
			failureFormState: {
				formId: 'changePassword',
				error: true,
				message: 'Choose a username for local sign-in.',
				fieldErrors: { username: 'Choose a username for local sign-in.' },
				values: { username: '' }
			},
			expectedErrorControlId: 'account-username'
		});
		expect(enrollUsernameRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Choose a username for local sign-in.',
			activeElementId: 'account-username'
		});

		await session.evaluate(`
			(() => {
				window.__setRoute('account', {
					user: {
						id: 'u-1',
						profile_id: 'prof-1',
						username: 'alice',
						display_name: 'Alice',
						role: 'user',
						must_change_password: false,
					},
					methods: { password_enabled: true, oidc_identities: [] },
					oidcEnabled: false,
					forcePasswordChange: false,
					reauthenticationRequired: false,
					identityLinked: false,
					linkError: false,
				}, null);
				window.__flush();
			})()
		`);

		const resetHistoryRes = await submitFormAndInspect({
			formSelector: 'form[action="?/resetHistory"]',
			fillValues: {
				'input[name="current_password"]': 'CurrentValid123!',
				'input[name="confirm"]': 'reset'
			},
			failureFormState: {
				formId: 'resetHistory',
				error: true,
				message: 'Type RESET to confirm resetting your reading history.',
				fieldErrors: { confirm: 'Type RESET to confirm resetting your reading history.' }
			},
			expectedErrorControlId: 'reset-history-confirm'
		});
		expect(resetHistoryRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Type RESET to confirm resetting your reading history.',
			activeElementId: 'reset-history-confirm'
		});

		const deleteAccountRes = await submitFormAndInspect({
			formSelector: 'form[action="?/deleteAccount"]',
			fillValues: {
				'input[name="current_password"]': 'CurrentValid123!',
				'input[name="confirm"]': 'delete'
			},
			failureFormState: {
				formId: 'deleteAccount',
				error: true,
				message: 'Type DELETE to confirm deleting your account.',
				fieldErrors: { confirm: 'Type DELETE to confirm deleting your account.' }
			},
			expectedErrorControlId: 'delete-account-confirm'
		});
		expect(deleteAccountRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Type DELETE to confirm deleting your account.',
			activeElementId: 'delete-account-confirm'
		});

		const storageCleaned = await session.evaluate<boolean>(`
			(async () => {
				localStorage.setItem('bookward-active-profile', 'prof-1');
				window.__mockFormAction = async () => ({
					result: { type: 'redirect', status: 303, location: '/login?manual=1' },
					apply: async () => {},
				});
				const formEl = document.querySelector('form[action="?/deleteAccount"]');
				formEl.requestSubmit();
				await new Promise((r) => setTimeout(r, 30));
				return localStorage.getItem('bookward-active-profile') === null;
			})()
		`);
		expect(storageCleaned).toBe(true);

		// 6, 7, 8. /admin ?/create, ?/deleteAccount, ?/resetPassword
		await session.evaluate(`
			(() => {
				window.__setRoute('admin', {
					user: { id: 'admin-1', profile_id: 'prof-admin' },
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active',
						},
						{
							id: 'user-2',
							profile_id: 'prof-2',
							username: 'alice',
							display_name: 'Alice',
							role: 'user',
							status: 'active',
						},
					],
				}, null);
				window.__flush();
			})()
		`);

		const adminCreateRes = await submitFormAndInspect({
			formSelector: 'form[action="?/create"]',
			fillValues: { 'input[name="username"]': '', 'input[name="password"]': 'short' },
			failureFormState: {
				formId: 'create',
				error: true,
				message: 'Enter a valid username.',
				fieldErrors: {
					username: 'Enter a valid username.',
					password: 'Use a password between 12 and 1024 characters.'
				},
				values: { username: '', display_name: '', role: 'user' }
			},
			expectedErrorControlId: 'create-username'
		});
		expect(adminCreateRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Enter a valid username.',
			activeElementId: 'create-username'
		});

		const adminDeleteRes = await submitFormAndInspect({
			formSelector: 'form[action="?/deleteAccount"]',
			fillValues: {
				'input[name="current_password"]': 'AdminValid123!',
				'input[name="confirm_username"]': ''
			},
			failureFormState: {
				formId: 'deleteAccount-user-2',
				error: true,
				message: 'Type the username to confirm deleting this account.',
				fieldErrors: { confirm_username: 'Type the username to confirm deleting this account.' }
			},
			expectedErrorControlId: 'delete-confirm-user-2'
		});
		expect(adminDeleteRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Type the username to confirm deleting this account.',
			activeElementId: 'delete-confirm-user-2'
		});

		const adminResetRes = await submitFormAndInspect({
			formSelector: 'form[action="?/resetPassword"]',
			fillValues: { 'input[name="password"]': 'short' },
			failureFormState: {
				formId: 'resetPassword-user-2',
				error: true,
				message: 'Use a password between 12 and 1024 characters.',
				fieldErrors: { password: 'Use a password between 12 and 1024 characters.' }
			},
			expectedErrorControlId: 'reset-password-user-2'
		});
		expect(adminResetRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Use a password between 12 and 1024 characters.',
			activeElementId: 'reset-password-user-2'
		});
	});

	it('preserves keyboard focus across repeated Enter/Space presses on /login HTTP 429 lockouts and /admin <details> forms, and recovers pending state for retry', async () => {
		// 1. /login ?/login: repeated keyboard activation while pending + HTTP 429 banner focus preservation + retry
		await session.evaluate(`
			(() => {
				window.__setRoute('login', {
					setup_required: false,
					local_login_enabled: true,
					oidc_enabled: false,
					next: '/',
					auto_sso: false,
					manual_login: false,
					error: '',
				}, null);
				window.__flush();

				let loginAttempts = 0;
				let resolveLogin = null;
				window.__loginTestState = () => ({ loginAttempts });
				window.__resolveLogin = (payload) => resolveLogin?.(payload);
				window.__mockFormAction = () => {
					loginAttempts += 1;
					return new Promise((resolve) => {
						resolveLogin = resolve;
					});
				};

				const formEl = document.querySelector('form[action="?/login"]');
				formEl.querySelector('input[name="username"]').value = 'reader';
				formEl.querySelector('input[name="password"]').value = 'WrongPassword123!';
				formEl.querySelector('button[type="submit"]').focus();
			})()
		`);

		await session.pressKey('Enter');
		// Repeated Enter and Space while submitting === true must be cancelled
		await session.pressKey('Enter');
		await session.pressKey(' ');

		const loginInFlight = await session.evaluate<
			Promise<{
				attempts: number;
				focusedSubmit: boolean;
				focusVisible: boolean;
				disabled: boolean;
				ariaDisabled: string | null;
				ariaBusy: string | null;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			window.__flush();
			const btn = document.querySelector('form[action="?/login"] button[type="submit"]');
			return {
				attempts: window.__loginTestState().loginAttempts,
				focusedSubmit: document.activeElement === btn,
				focusVisible: btn.matches(':focus-visible'),
				disabled: btn.disabled,
				ariaDisabled: btn.getAttribute('aria-disabled'),
				ariaBusy: btn.getAttribute('aria-busy'),
			};
		})()`);

		expect(loginInFlight).toEqual({
			attempts: 1,
			focusedSubmit: true,
			focusVisible: true,
			disabled: false,
			ariaDisabled: 'true',
			ariaBusy: 'true'
		});

		const loginAfter429 = await session.evaluate<
			Promise<{
				focusedSubmit: boolean;
				focusVisible: boolean;
				ariaDisabled: string | null;
				ariaBusy: string | null;
				alertText: string;
			}>
		>(`(async () => {
			const lockoutForm = {
				formId: 'login',
				error: true,
				rateLimited: true,
				message: 'Too many sign-in attempts. Wait 5 minutes before trying again.',
				fieldErrors: {},
				values: { username: 'reader' },
			};
			window.__resolveLogin({
				result: { type: 'failure', status: 429, data: lockoutForm },
				apply: async () => {
					window.__setForm(lockoutForm);
					window.__flush();
				},
			});
			await new Promise((r) => setTimeout(r, 30));
			window.__flush();
			const btn = document.querySelector('form[action="?/login"] button[type="submit"]');
			const alert = document.querySelector('form[action="?/login"] [role="alert"]');
			return {
				focusedSubmit: document.activeElement === btn,
				focusVisible: btn.matches(':focus-visible'),
				ariaDisabled: btn.getAttribute('aria-disabled'),
				ariaBusy: btn.getAttribute('aria-busy'),
				alertText: (alert?.textContent ?? '').trim(),
			};
		})()`);

		expect(loginAfter429.focusedSubmit).toBe(true);
		expect(loginAfter429.focusVisible).toBe(true);
		expect(loginAfter429.ariaDisabled).toBe('false');
		expect(loginAfter429.ariaBusy).toBe('false');
		expect(loginAfter429.alertText).toContain('Too many sign-in attempts');

		// Immediate keyboard Enter retry succeeds after pending state recovery
		await session.pressKey('Enter');
		const loginAfterRetry = await session.evaluate<Promise<number>>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			window.__resolveLogin({
				result: { type: 'redirect', status: 303, location: '/' },
				apply: async () => {},
			});
			await new Promise((r) => setTimeout(r, 20));
			return window.__loginTestState().loginAttempts;
		})()`);
		expect(loginAfterRetry).toBe(2);

		// 2. /admin <details> ?/deleteAccount: per-form pending state in enhanceValidatedForm cancels repeated Enter and keeps <details> open on banner failure
		await session.evaluate(`
			(() => {
				window.__setRoute('admin', {
					user: { id: 'admin-1', profile_id: 'prof-admin' },
					current_user_id: 'admin-1',
					identityBackup: null,
					accounts: [
						{
							id: 'admin-1',
							profile_id: 'prof-admin',
							username: 'admin',
							display_name: 'Admin',
							role: 'admin',
							status: 'active',
						},
						{
							id: 'user-2',
							profile_id: 'prof-2',
							username: 'alice',
							display_name: 'Alice',
							role: 'user',
							status: 'active',
						},
					],
				}, null);
				window.__flush();

				let deleteAttempts = 0;
				let resolveDelete = null;
				window.__deleteTestState = () => ({ deleteAttempts });
				window.__resolveDelete = (payload) => resolveDelete?.(payload);
				window.__mockFormAction = () => {
					deleteAttempts += 1;
					return new Promise((resolve) => {
						resolveDelete = resolve;
					});
				};

				const formEl = document.querySelector('form[action="?/deleteAccount"]');
				const details = formEl.closest('details');
				details.open = true;
				formEl.querySelector('input[name="current_password"]').value = 'AdminValid123!';
				formEl.querySelector('input[name="confirm_username"]').value = 'alice';
				formEl.querySelector('button[type="submit"]').focus();
			})()
		`);

		await session.pressKey('Enter');
		await session.pressKey('Enter');

		const adminAfterBannerFail = await session.evaluate<
			Promise<{
				attempts: number;
				detailsOpen: boolean;
				focusedSubmit: boolean;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			const attempts = window.__deleteTestState().deleteAttempts;
			const bannerState = {
				formId: 'deleteAccount-user-2',
				error: true,
				rateLimited: true,
				message: 'Too many password checks. Try again shortly.',
				fieldErrors: {},
			};
			window.__resolveDelete({
				result: { type: 'failure', status: 429, data: bannerState },
				apply: async () => {
					window.__setForm(bannerState);
					window.__flush();
				},
			});
			await new Promise((r) => setTimeout(r, 30));
			window.__flush();
			const formEl = document.querySelector('form[action="?/deleteAccount"]');
			const btn = formEl.querySelector('button[type="submit"]');
			return {
				attempts,
				detailsOpen: formEl.closest('details').open,
				focusedSubmit: document.activeElement === btn,
			};
		})()`);

		expect(adminAfterBannerFail).toEqual({
			attempts: 1,
			detailsOpen: true,
			focusedSubmit: true
		});

		// Immediate keyboard Enter retry dispatches after per-form pending state recovery
		await session.pressKey('Enter');
		const adminRetryAttempts = await session.evaluate<Promise<number>>(`(async () => {
			await new Promise((r) => setTimeout(r, 20));
			window.__resolveDelete({
				result: { type: 'success', status: 200, data: { formId: 'deleteAccount', message: 'Deleted.' } },
				apply: async () => {},
			});
			await new Promise((r) => setTimeout(r, 20));
			return window.__deleteTestState().deleteAttempts;
		})()`);
		expect(adminRetryAttempts).toBe(2);
	});
});

describe('reader modals and reading history FormField accessibility in Chromium AXTree', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/__virtual_reader_form_a11y_entry.ts',
			files: {
				'src/lib/__virtual_ReaderFormA11yHost.svelte': `
					<script lang="ts">
						import ReadingHistoryPanel from './components/reader/ReadingHistoryPanel.svelte';
						import MarkReadModal from './components/reader/MarkReadModal.svelte';
						import LibrarrModal from './components/reader/LibrarrModal.svelte';
						import { createMarkReadSubmit } from './reader-form-actions.ts';

						let activeSurface = $state<'history' | 'markRead' | 'librarr' | null>(null);
						const cacheKey = {};
						const sessionKey = {};
						let actionErrors = $state<string[]>([]);
						let actionSuccesses = $state<string[]>([]);

						let markReadBook = $state<{
							id: number;
							title: string;
							author: string;
							cover_url?: string | null;
							status: string;
						} | null>(null);
						let markReadError = $state('');
						let markReadFieldErrors = $state<Record<string, string>>({});
						let pendingKeys = $state<Record<string, boolean>>({});

						let librarrOpen = $state(false);
						let librarrTrigger = $state(0);
						let librarrBook = $state<{ id: number; title: string; author: string } | null>(null);

						function submitMarkRead(bookId: number) {
							return createMarkReadSubmit({
								bookId,
								isPending: (key) => Boolean(pendingKeys[key]),
								setError: (msg) => {
									markReadError = msg;
								},
								setFieldErrors: (fe) => {
									markReadFieldErrors = fe;
								},
								setPending: (key, val) => {
									pendingKeys = { ...pendingKeys, [key]: val };
								},
								startOptimistic: () => ({}),
								onSuccess: () => {},
							});
						}

						(window as unknown as Record<string, unknown>).__mountHistory = () => {
							actionErrors = [];
							actionSuccesses = [];
							activeSurface = 'history';
						};
						(window as unknown as Record<string, unknown>).__mountMarkRead = () => {
							markReadError = '';
							markReadFieldErrors = {};
							markReadBook = {
								id: 42,
								title: 'The Left Hand of Darkness',
								author: 'Ursula K. Le Guin',
								cover_url: null,
								status: 'shortlist',
							};
							activeSurface = 'markRead';
						};
						(window as unknown as Record<string, unknown>).__mountLibrarr = () => {
							librarrBook = {
								id: 88,
								title: 'Piranesi',
								author: 'Susanna Clarke',
							};
							librarrTrigger += 1;
							librarrOpen = true;
							activeSurface = 'librarr';
						};
						(window as unknown as Record<string, unknown>).__getAnnouncements = () => ({
							errors: actionErrors,
							successes: actionSuccesses,
						});
					</script>

					{#if activeSurface === 'history'}
						<ReadingHistoryPanel
							{cacheKey}
							{sessionKey}
							isOpen={true}
							serverHistory={[]}
							decisionsSearch=""
							browserTimeZone="UTC"
							profileHeaders={{}}
							announceActionSuccess={(m) => (actionSuccesses = [...actionSuccesses, m])}
							announceActionError={(m) => (actionErrors = [...actionErrors, m])}
						/>
					{:else if activeSurface === 'markRead'}
						<MarkReadModal
							book={markReadBook as never}
							bind:error={markReadError}
							bind:fieldErrors={markReadFieldErrors}
							isPending={(key) => Boolean(pendingKeys[key])}
							{submitMarkRead}
							motionDuration={() => 0}
							onClose={() => (markReadBook = null)}
						/>
					{:else if activeSurface === 'librarr'}
						<LibrarrModal
							open={librarrOpen}
							book={librarrBook}
							searchTrigger={librarrTrigger}
							configuredMediaType="ebook"
							profileHeaders={{}}
							getRunId={() => ''}
							recordBookEvent={() => {}}
							announceActionSuccess={(m) => (actionSuccesses = [...actionSuccesses, m])}
							motionDuration={() => 0}
							motionDelay={() => 0}
							onClose={() => (librarrOpen = false)}
						/>
					{/if}
				`,
				'src/lib/__virtual_reader_form_a11y_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import Host from './__virtual_ReaderFormA11yHost.svelte';

					mount(Host, { target: document.getElementById('app')! });
					(window as unknown as Record<string, unknown>).__flush = flushSync;
				`
			}
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	async function getAxNodeDetails(
		selector: string
	): Promise<{ role: string; name: string; description: string; invalid?: string }> {
		const doc = (await session.send('DOM.getDocument', { depth: 0 })) as {
			root: { nodeId: number };
		};
		const queried = (await session.send('DOM.querySelector', {
			nodeId: doc.root.nodeId,
			selector
		})) as { nodeId: number };
		const ax = (await session.send('Accessibility.getPartialAXTree', {
			nodeId: queried.nodeId,
			fetchRelatives: false
		})) as {
			nodes?: Array<{
				ignored?: boolean;
				role?: { value?: string };
				name?: { value?: string };
				description?: { value?: string };
				properties?: Array<{ name?: string; value?: { value?: unknown } }>;
			}>;
		};
		const target = (ax.nodes ?? []).find((n) => !n.ignored) ?? (ax.nodes ?? [])[0];
		const invalidProp = target?.properties?.find((p) => p.name === 'invalid')?.value?.value;
		return {
			role: String(target?.role?.value ?? ''),
			name: String(target?.name?.value ?? ''),
			description: String(target?.description?.value ?? ''),
			...(invalidProp !== undefined ? { invalid: String(invalidProp) } : {})
		};
	}

	it('validates ReadingHistoryPanel dates with parseOptionalReadAtInput, links RSS warnings, recovers focus, clears on edit, and names book titles on rollback', async () => {
		await session.evaluate(`(async () => {
			window.fetch = async (url, init) => {
				const href = String(url);
				if (href.startsWith('/api/reading-history/scores')) {
					return new Response(JSON.stringify({ scores: [] }), {
						status: 200,
						headers: { 'content-type': 'application/json' },
					});
				}
				if (href === '/api/reading-history') {
					return new Response(JSON.stringify({
						items: [
							{
								id: 101,
								title: 'Station Eleven',
								author: 'Emily St. John Mandel',
								rating: 4.5,
								read_at: '2024-06-01',
								source: 'manual',
								created_at: '2024-06-01T00:00:00Z',
								algorithm_score: 91.2,
								algorithm_explanation: [],
								rank_score: null,
							},
							{
								id: 102,
								title: 'Piranesi',
								author: 'Susanna Clarke',
								rating: null,
								read_at: '2024-03',
								source: 'goodreads_rss',
								created_at: '2024-03-10T00:00:00Z',
								algorithm_score: 88.4,
								algorithm_explanation: [],
								rank_score: null,
							},
						],
					}), { status: 200, headers: { 'content-type': 'application/json' } });
				}
				if (href === '/api/reading-history/101' && init?.method === 'PUT') {
					return new Response(JSON.stringify({ message: 'Database busy, try again.' }), {
						status: 500,
						headers: { 'content-type': 'application/json' },
					});
				}
				return new Response('{}', { status: 200 });
			};
			window.__mountHistory();
			window.__flush();
			for (let i = 0; i < 30; i += 1) {
				if (document.getElementById('read-date-101')) break;
				await new Promise((r) => setTimeout(r, 15));
				window.__flush();
			}
		})()`);

		const initialDom = await session.evaluate<{
			hint101: string;
			describedBy101: string | null;
			describedBy102: string | null;
			rssWarning102: string | null;
		}>(`(() => ({
			hint101: document.getElementById('read-date-101-hint')?.textContent?.trim() ?? '',
			describedBy101: document.getElementById('read-date-101')?.getAttribute('aria-describedby') ?? null,
			describedBy102: document.getElementById('read-date-102')?.getAttribute('aria-describedby') ?? null,
			rssWarning102: document.getElementById('read-date-rss-warning-102')?.textContent?.trim() ?? null,
		}))()`);

		expect(initialDom.hint101).toContain('YYYY, YYYY-MM, or YYYY-MM-DD');
		expect(initialDom.hint101.toLowerCase()).toContain('future');
		expect(initialDom.describedBy101).toBe('read-date-101-hint');
		expect(initialDom.describedBy102).toBe('read-date-102-hint read-date-rss-warning-102');
		expect(initialDom.rssWarning102).toContain('Goodreads RSS');

		// Typing "null" renders READ_DATE_INPUT_VALIDATION_MESSAGE without mentioning "null", sets aria-invalid, prepends error id, and focuses #read-date-101
		const afterNull = await session.evaluate<
			Promise<{
				ariaInvalid: string | null;
				describedBy: string | null;
				errorText: string;
				errorRole: string | null;
				activeId: string;
			}>
		>(`(async () => {
			const input = document.getElementById('read-date-101');
			input.value = 'null';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const saveBtn = document.querySelector('[data-save-read-date="101"]');
			saveBtn.focus();
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			window.__flush();
			const errorEl = document.getElementById('read-date-101-error');
			return {
				ariaInvalid: input.getAttribute('aria-invalid'),
				describedBy: input.getAttribute('aria-describedby'),
				errorText: errorEl?.textContent?.trim() ?? '',
				errorRole: errorEl?.getAttribute('role') ?? null,
				activeId: document.activeElement?.id ?? '',
			};
		})()`);

		expect(afterNull).toEqual({
			ariaInvalid: 'true',
			describedBy: 'read-date-101-error read-date-101-hint',
			errorText: 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).',
			errorRole: 'alert',
			activeId: 'read-date-101'
		});
		expect(afterNull.errorText.toLowerCase()).not.toContain('null');

		const axAfterNull = await getAxNodeDetails('#read-date-101');
		expect(axAfterNull.invalid).toBe('true');
		expect(axAfterNull.description).toContain(
			'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).'
		);

		// Editing clears the error immediately; typing "10/2024" re-triggers validation without mentioning "null"
		const afterEditAndSlash = await session.evaluate<
			Promise<{
				clearedInvalid: string | null;
				clearedErrorExists: boolean;
				slashErrorText: string;
				slashActiveId: string;
			}>
		>(`(async () => {
			const input = document.getElementById('read-date-101');
			input.value = '10/2024';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const clearedInvalid = input.getAttribute('aria-invalid');
			const clearedErrorExists = Boolean(document.getElementById('read-date-101-error'));
			const saveBtn = document.querySelector('[data-save-read-date="101"]');
			saveBtn.focus();
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			window.__flush();
			return {
				clearedInvalid,
				clearedErrorExists,
				slashErrorText: document.getElementById('read-date-101-error')?.textContent?.trim() ?? '',
				slashActiveId: document.activeElement?.id ?? '',
			};
		})()`);

		expect(afterEditAndSlash).toEqual({
			clearedInvalid: null,
			clearedErrorExists: false,
			slashErrorText: 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).',
			slashActiveId: 'read-date-101'
		});

		// Submitting a future date on Goodreads RSS card #read-date-102 prepends error before hint and RSS warning and focuses #read-date-102
		const afterFuture102 = await session.evaluate<
			Promise<{
				ariaInvalid: string | null;
				describedBy: string | null;
				errorText: string;
				activeId: string;
			}>
		>(`(async () => {
			const input = document.getElementById('read-date-102');
			input.value = '2099-01-01';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const saveBtn = document.querySelector('[data-save-read-date="102"]');
			saveBtn.focus();
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			window.__flush();
			return {
				ariaInvalid: input.getAttribute('aria-invalid'),
				describedBy: input.getAttribute('aria-describedby'),
				errorText: document.getElementById('read-date-102-error')?.textContent?.trim() ?? '',
				activeId: document.activeElement?.id ?? '',
			};
		})()`);

		expect(afterFuture102).toEqual({
			ariaInvalid: 'true',
			describedBy: 'read-date-102-error read-date-102-hint read-date-rss-warning-102',
			errorText: 'Completion date cannot be in the future.',
			activeId: 'read-date-102'
		});

		// Valid save that fails on server rolls back and announces error containing item.title
		const rollbackAnnouncements = await session.evaluate<Promise<string[]>>(`(async () => {
			const input = document.getElementById('read-date-101');
			input.value = '2024-05-15';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const saveBtn = document.querySelector('[data-save-read-date="101"]');
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 40));
			window.__flush();
			return [...window.__getAnnouncements().errors];
		})()`);

		expect(rollbackAnnouncements.at(-1)).toContain('Station Eleven');
	});

	it('validates MarkReadModal #mark-read-date, links #mark-read-date-error, focuses #mark-read-date, and preserves #mark-read-error for server failures', async () => {
		await session.evaluate(`(() => {
			window.__mountMarkRead();
			window.__flush();
		})()`);

		const initialMarkRead = await session.evaluate<{
			hint: string;
			describedBy: string | null;
			ariaInvalid: string | null;
		}>(`(() => {
			const input = document.getElementById('mark-read-date');
			return {
				hint: document.getElementById('mark-read-date-hint')?.textContent?.trim() ?? '',
				describedBy: input?.getAttribute('aria-describedby') ?? null,
				ariaInvalid: input?.getAttribute('aria-invalid') ?? null,
			};
		})()`);

		expect(initialMarkRead.hint).toContain('YYYY, YYYY-MM, or YYYY-MM-DD');
		expect(initialMarkRead.hint.toLowerCase()).toContain('future');
		expect(initialMarkRead.describedBy).toBe('mark-read-date-hint');
		expect(initialMarkRead.ariaInvalid).toBeNull();

		// Submitting a future date sets aria-invalid="true", links #mark-read-date-error first in aria-describedby, and focuses #mark-read-date
		const afterFutureSubmit = await session.evaluate<
			Promise<{
				ariaInvalid: string | null;
				describedBy: string | null;
				errorText: string;
				activeId: string;
				formAlertExists: boolean;
			}>
		>(`(async () => {
			const input = document.getElementById('mark-read-date');
			input.value = '2099-01-01';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const form = input.closest('form');
			const submitBtn = form.querySelector('button[type="submit"]');
			submitBtn.focus();
			form.requestSubmit(submitBtn);
			await new Promise((r) => setTimeout(r, 25));
			window.__flush();
			return {
				ariaInvalid: input.getAttribute('aria-invalid'),
				describedBy: input.getAttribute('aria-describedby'),
				errorText: document.getElementById('mark-read-date-error')?.textContent?.trim() ?? '',
				activeId: document.activeElement?.id ?? '',
				formAlertExists: Boolean(document.getElementById('mark-read-error')),
			};
		})()`);

		expect(afterFutureSubmit).toEqual({
			ariaInvalid: 'true',
			describedBy: 'mark-read-date-error mark-read-date-hint',
			errorText: 'Completion date cannot be in the future.',
			activeId: 'mark-read-date',
			formAlertExists: false
		});

		const axMarkRead = await getAxNodeDetails('#mark-read-date');
		expect(axMarkRead.invalid).toBe('true');
		expect(axMarkRead.description).toContain('Completion date cannot be in the future.');

		// Non-field 503 failure renders #mark-read-error alert and keeps submit button focused
		const afterServer503 = await session.evaluate<
			Promise<{
				ariaInvalid: string | null;
				alertText: string;
				focusedSubmit: boolean;
			}>
		>(`(async () => {
			window.__mockFormAction = async () => ({
				result: {
					type: 'failure',
					status: 503,
					data: { message: 'Engine temporarily unavailable.' },
				},
			});
			const input = document.getElementById('mark-read-date');
			input.value = '2024-08-15';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const form = input.closest('form');
			const submitBtn = form.querySelector('button[type="submit"]');
			submitBtn.focus();
			form.requestSubmit(submitBtn);
			await new Promise((r) => setTimeout(r, 30));
			window.__flush();
			return {
				ariaInvalid: input.getAttribute('aria-invalid'),
				alertText: document.getElementById('mark-read-error')?.textContent?.trim() ?? '',
				focusedSubmit: document.activeElement === submitBtn,
			};
		})()`);

		expect(afterServer503).toEqual({
			ariaInvalid: null,
			alertText: 'Engine temporarily unavailable.',
			focusedSubmit: true
		});
	});

	it('exposes minlength="2" and #librarr-search-query-hint in LibrarrModal and focuses #librarr-search-query with #librarr-search-query-error on short queries', async () => {
		await session.evaluate(`(async () => {
			window.fetch = async () =>
				new Response(JSON.stringify({ results: [] }), {
					status: 200,
					headers: { 'content-type': 'application/json' },
				});
			window.__mountLibrarr();
			window.__flush();
			await new Promise((r) => setTimeout(r, 25));
			window.__flush();
		})()`);

		const initialLibrarr = await session.evaluate<{
			hasNoValidate: boolean;
			minLength: string | null;
			hintText: string;
			describedBy: string | null;
		}>(`(() => {
			const input = document.getElementById('librarr-search-query');
			const form = input?.closest('form');
			return {
				hasNoValidate: Boolean(form?.hasAttribute('novalidate')),
				minLength: input?.getAttribute('minlength') ?? null,
				hintText: document.getElementById('librarr-search-query-hint')?.textContent?.trim() ?? '',
				describedBy: input?.getAttribute('aria-describedby') ?? null,
			};
		})()`);

		expect(initialLibrarr).toEqual({
			hasNoValidate: true,
			minLength: '2',
			hintText: 'Enter at least two characters to search by title or author.',
			describedBy: 'librarr-search-query-hint'
		});

		// Submitting a 1-character query sets aria-invalid="true", links #librarr-search-query-error, and focuses #librarr-search-query
		const afterShortQuery = await session.evaluate<
			Promise<{
				ariaInvalid: string | null;
				describedBy: string | null;
				errorText: string;
				activeId: string;
			}>
		>(`(async () => {
			const input = document.getElementById('librarr-search-query');
			input.value = 'a';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const form = input.closest('form');
			const submitBtn = form.querySelector('button[type="submit"]');
			submitBtn.focus();
			form.requestSubmit(submitBtn);
			await new Promise((r) => setTimeout(r, 25));
			window.__flush();
			return {
				ariaInvalid: input.getAttribute('aria-invalid'),
				describedBy: input.getAttribute('aria-describedby'),
				errorText: document.getElementById('librarr-search-query-error')?.textContent?.trim() ?? '',
				activeId: document.activeElement?.id ?? '',
			};
		})()`);

		expect(afterShortQuery).toEqual({
			ariaInvalid: 'true',
			describedBy: 'librarr-search-query-error librarr-search-query-hint',
			errorText: 'Enter at least two characters.',
			activeId: 'librarr-search-query'
		});

		const axLibrarr = await getAxNodeDetails('#librarr-search-query');
		expect(axLibrarr.invalid).toBe('true');
		expect(axLibrarr.description).toContain('Enter at least two characters.');

		// Editing clears aria-invalid and #librarr-search-query-error
		const afterEdit = await session.evaluate<{
			ariaInvalid: string | null;
			errorExists: boolean;
			describedBy: string | null;
		}>(`(() => {
			const input = document.getElementById('librarr-search-query');
			input.value = 'ab';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			return {
				ariaInvalid: input.getAttribute('aria-invalid'),
				errorExists: Boolean(document.getElementById('librarr-search-query-error')),
				describedBy: input.getAttribute('aria-describedby'),
			};
		})()`);

		expect(afterEdit).toEqual({
			ariaInvalid: null,
			errorExists: false,
			describedBy: 'librarr-search-query-hint'
		});
	});
});
