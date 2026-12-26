import { render } from 'svelte/server';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import LoginPage from '../routes/login/+page.svelte';
import AccountPage from '../routes/account/+page.svelte';
import AdminPage from '../routes/admin/+page.svelte';
import MarkReadModal from './components/reader/MarkReadModal.svelte';
import {
	FUTURE_READ_DATE_MESSAGE,
	READ_DATE_INPUT_VALIDATION_MESSAGE
} from './reading-history-dates';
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
		for (const labelMatch of html.matchAll(/<label\b[^>]*>([\s\S]*?)<\/label>/g)) {
			expect(labelMatch[1]).not.toContain('12 characters');
		}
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

	it('scopes /admin account row errors to the submitted account without duplicate IDs or unrelated alerts', () => {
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
					formId: 'deleteAccount-user-2',
					error: true,
					message: 'Type the username to confirm deleting this account.',
					fieldErrors: {
						confirm_username: 'Type the username to confirm deleting this account.'
					}
				}
			} as never
		}).body;

		expect(duplicateIds(html)).toEqual([]);
		expect(html).toContain(
			'id="delete-confirm-user-2" aria-describedby="delete-confirm-user-2-error delete-confirm-user-2-hint" aria-invalid="true"'
		);
		expect(html).toContain(
			'id="delete-confirm-user-3" aria-describedby="delete-confirm-user-3-hint"'
		);
		expect(html).not.toContain('delete-confirm-user-3-error');
		expect((html.match(/role="alert"/g) ?? []).length).toBe(0);

		const setupLinkAlertHtml = render(AdminPage, {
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
					formId: 'generateSetupLink-user-2',
					error: true,
					message: 'Could not create setup link.',
					fieldErrors: {}
				}
			} as never
		}).body;
		expect(duplicateIds(setupLinkAlertHtml)).toEqual([]);
		expect(setupLinkAlertHtml).toContain('Could not create setup link.');
		expect((setupLinkAlertHtml.match(/role="alert"/g) ?? []).length).toBe(1);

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
			'account-profile-heading',
			'account-username-heading',
			'account-password-heading',
			'account-sso-heading',
			'account-sessions-heading',
			'account-reset-history-heading',
			'account-delete-heading'
		]) {
			expect(accountHtml).toContain(`aria-labelledby="${headingId}"`);
			expect(accountHtml).toContain(`id="${headingId}"`);
		}
		expect(countOpeningTags(accountHtml, 'section')).toBe(7);
		expect(countOpeningTags(accountHtml, 'section', 'aria-labelledby="')).toBe(7);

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

	it('omits inputmode="numeric" on #mark-read-date and links date validation errors to the date field', () => {
		const sampleBook = {
			id: 55,
			title: 'Piranesi',
			author: 'Susanna Clarke',
			status: 'shortlist'
		};

		const validHtml = render(MarkReadModal, {
			props: {
				book: sampleBook as never,
				error: '',
				isPending: () => false,
				submitMarkRead: () => () => {},
				motionDuration: () => 0,
				onClose: () => {}
			}
		}).body;
		expect(duplicateIds(validHtml)).toEqual([]);
		const validDateTag = openingTagById(validHtml, 'mark-read-date') ?? '';
		expect(validDateTag).not.toContain('inputmode=');
		expect(validDateTag).not.toContain('aria-invalid');
		expect(validDateTag).toContain('aria-describedby="mark-read-date-hint"');

		const serverBannerHtml = render(MarkReadModal, {
			props: {
				book: sampleBook as never,
				error: 'Database busy, try again.',
				isPending: () => false,
				submitMarkRead: () => () => {},
				motionDuration: () => 0,
				onClose: () => {}
			}
		}).body;
		const bannerDateTag = openingTagById(serverBannerHtml, 'mark-read-date') ?? '';
		expect(bannerDateTag).not.toContain('aria-invalid');
		expect(bannerDateTag).toContain('aria-describedby="mark-read-date-hint"');
		expect(serverBannerHtml).toContain('id="mark-read-error"');

		for (const dateErrorMessage of [
			READ_DATE_INPUT_VALIDATION_MESSAGE,
			FUTURE_READ_DATE_MESSAGE
		]) {
			const invalidHtml = render(MarkReadModal, {
				props: {
					book: sampleBook as never,
					error: dateErrorMessage,
					isPending: () => false,
					submitMarkRead: () => () => {},
					motionDuration: () => 0,
					onClose: () => {}
				}
			}).body;
			expect(duplicateIds(invalidHtml)).toEqual([]);
			const invalidDateTag = openingTagById(invalidHtml, 'mark-read-date') ?? '';
			expect(invalidDateTag).not.toContain('inputmode=');
			expect(invalidDateTag).toContain('aria-invalid="true"');
			expect(invalidDateTag).toContain(
				'aria-describedby="mark-read-date-error mark-read-date-hint"'
			);
			expect(invalidHtml).toContain('id="mark-read-date-error"');
		}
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
						import MarkReadModal from './components/reader/MarkReadModal.svelte';
						import ReadingHistoryPanel from './components/reader/ReadingHistoryPanel.svelte';
						import { createMarkReadSubmit } from './mark-read-form-action.ts';

						let activeRoute = $state<'login' | 'account' | 'admin' | 'reader-dates' | null>(null);
						let routeData = $state<Record<string, unknown>>({});
						let routeForm = $state<Record<string, unknown> | null>(null);

						let markReadBook = $state<Record<string, unknown> | null>(null);
						let markReadError = $state('');
						let markReadPending = $state(false);
						let historyCacheKey = $state<object>({});
						let historySessionKey = $state<object>({});
						let historyStatusMessage = $state('');
						let historyAnnouncedErrors = $state<string[]>([]);

						const submitMarkRead = (bookId: number) =>
							createMarkReadSubmit({
								bookId,
								isPending: () => markReadPending,
								setError: (msg) => {
									markReadError = msg;
								},
								setPending: (_key, pending) => {
									markReadPending = pending;
								},
								startOptimistic: () => ({}),
								onSuccess: () => {
									markReadBook = null;
									markReadError = '';
								}
							});

						(window as unknown as Record<string, unknown>).__setRoute = (
							nextRoute: 'login' | 'account' | 'admin' | 'reader-dates' | null,
							nextData: Record<string, unknown> = {},
							nextForm: Record<string, unknown> | null = null,
						) => {
							activeRoute = nextRoute;
							routeData = nextData;
							routeForm = nextForm;
							if (nextRoute === 'reader-dates') {
								historyCacheKey = {};
								historySessionKey = {};
								historyStatusMessage = '';
								historyAnnouncedErrors = [];
								markReadError = '';
								markReadBook = (nextData.markReadBook as Record<string, unknown> | null) ?? null;
							}
						};

						(window as unknown as Record<string, unknown>).__getReaderDateState = () => ({
							markReadError,
							historyStatusMessage,
							historyAnnouncedErrors
						});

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
					{:else if activeRoute === 'reader-dates'}
						<h1 data-view-heading tabindex="-1">Read books</h1>
						<ReadingHistoryPanel
							cacheKey={historyCacheKey}
							sessionKey={historySessionKey}
							serverHistory={[]}
							decisionsSearch=""
							bind:statusMessage={historyStatusMessage}
							browserTimeZone="UTC"
							profileHeaders={{}}
							announceActionSuccess={(msg) => {
								historyStatusMessage = msg;
							}}
							announceActionError={(msg) => {
								historyAnnouncedErrors = [...historyAnnouncedErrors, msg];
							}}
						/>
						{#if markReadBook}
							<MarkReadModal
								book={markReadBook as never}
								bind:error={markReadError}
								isPending={() => markReadPending}
								{submitMarkRead}
								motionDuration={() => 0}
								onClose={() => {
									markReadBook = null;
									markReadError = '';
								}}
							/>
						{/if}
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

	it('exposes 7 named region landmarks, unique Current password and Confirmation names, and pattern title hints on /account', async () => {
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
			'Profile',
			'Username',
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
				'Display name',
				'New username',
				'Current password to change your username',
				'Current password to change your password',
				'New password',
				'Confirm new password',
				'Current password to reset your reading history',
				'Confirmation to reset your reading history',
				'Current password to delete your account',
				'Confirmation to delete your account'
			].sort()
		);

		expect(await session.getAxSummary('#account-username-current-password')).toEqual({
			role: 'textbox',
			name: 'Current password to change your username',
			description: ''
		});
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
		expect(domCheck.formNoValidateStates['?/updateProfile']).toBe(true);
		expect(domCheck.formNoValidateStates['?/changeUsername']).toBe(true);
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

		const adminRoleRes = await submitFormAndInspect({
			formSelector: 'form[action="?/setRole"]',
			fillValues: {
				'input[name="current_password"]': 'AdminValid123!',
				'input[name="confirm_username"]': ''
			},
			failureFormState: {
				formId: 'setRole-admin-1',
				error: true,
				message: 'Type the account identifier to confirm demoting this administrator.',
				fieldErrors: {
					confirm_username: 'Type the account identifier to confirm demoting this administrator.'
				}
			},
			expectedErrorControlId: 'role-confirm-admin-1'
		});
		expect(adminRoleRes).toMatchObject({
			noValidate: true,
			invalidEvents: 0,
			ariaInvalid: 'true',
			errorElementText: 'Type the account identifier to confirm demoting this administrator.',
			activeElementId: 'role-confirm-admin-1'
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

	it('validates completion dates, handles Enter vs IME composition, exposes AXTree error descriptions, and resets stale source filters in MarkReadModal and ReadingHistoryPanel', async () => {
		await session.evaluate(`
			(() => {
				const initialItems = [
					{
						id: 301,
						title: 'Piranesi',
						author: 'Susanna Clarke',
						rating: 5,
						source: 'manual',
						read_at: '2025-04-10',
						created_at: '2025-04-10T00:00:00Z',
						algorithm_score: 91.2,
						algorithm_explanation: [],
						rank_score: null,
						completions: [
							{
								id: 3010,
								read_id: 301,
								read_at: '2025-04-10',
								rating: 5,
								review: '',
								source: 'manual',
								created_at: '2025-04-10T00:00:00Z'
							}
						]
					},
					{
						id: 302,
						title: 'The Left Hand of Darkness',
						author: 'Ursula K. Le Guin',
						rating: 4.5,
						source: 'goodreads_csv',
						read_at: '2024-08',
						created_at: '2024-08-01T00:00:00Z',
						algorithm_score: 88.4,
						algorithm_explanation: [],
						rank_score: null,
						completions: [
							{
								id: 3020,
								read_id: 302,
								read_at: '2024-08',
								rating: 4.5,
								review: '',
								source: 'goodreads_csv',
								created_at: '2024-08-01T00:00:00Z'
							}
						]
					}
				];
				const putCalls = [];
				window.__putCalls = putCalls;
				window.fetch = async (input, init) => {
					const url = typeof input === 'string' ? input : input.url;
					if (url.startsWith('/api/reading-history/scores')) {
						return new Response(JSON.stringify({ scores: [] }), {
							status: 200,
							headers: { 'Content-Type': 'application/json' }
						});
					}
					if (url === '/api/reading-history') {
						return new Response(JSON.stringify({ items: initialItems }), {
							status: 200,
							headers: { 'Content-Type': 'application/json' }
						});
					}
					if (url.startsWith('/api/reading-history/') && init?.method === 'PUT') {
						const body = JSON.parse(String(init.body ?? '{}'));
						putCalls.push({ url, body });
						const nextReadAt = body.read_at ?? null;
						const nextSource = nextReadAt === null ? 'manual_history' : 'manual';
						const updatedCompletion = {
							id: 3010,
							read_id: 301,
							read_at: nextReadAt,
							rating: body.rating ?? 5,
							review: body.review ?? '',
							source: nextSource,
							created_at: '2025-04-10T00:00:00Z'
						};
						return new Response(
							JSON.stringify({
								completion: updatedCompletion,
								item: {
									...initialItems[0],
									read_at: nextReadAt,
									source: nextSource,
									completions: [updatedCompletion]
								}
							}),
							{ status: 200, headers: { 'Content-Type': 'application/json' } }
						);
					}
					throw new Error('Unexpected fetch: ' + url);
				};

				window.__setRoute('reader-dates', {
					markReadBook: { id: 401, title: 'Station Eleven', author: 'Emily St. John Mandel', status: 'shortlist' }
				}, null);
				window.__flush();
			})()
		`);

		// Wait for ReadingHistoryPanel initial fetch to reach ready state
		await session.evaluate(`(async () => {
			for (let i = 0; i < 30; i += 1) {
				if (document.querySelector('[data-read-card="301"]')) break;
				await new Promise((r) => setTimeout(r, 15));
			}
			window.__flush();
		})()`);

		// 1. MarkReadModal omits inputmode="numeric", validates via parseOptionalReadAtInput, and exposes #mark-read-error in AXTree description
		const markReadInputMode = await session.evaluate<string | null>(
			`document.getElementById('mark-read-date')?.getAttribute('inputmode') ?? null`
		);
		expect(markReadInputMode).toBeNull();

		await session.evaluate(`
			(() => {
				const input = document.getElementById('mark-read-date');
				input.value = '202406';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
				document.querySelector('dialog[aria-labelledby="mark-read-title"] button[type="submit"]').click();
				window.__flush();
			})()
		`);

		const markReadInvalidAx = await session.getAxSummary('#mark-read-date');
		expect(markReadInvalidAx.description).toContain(
			'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).'
		);
		expect(markReadInvalidAx.description).toContain(
			'Enter YYYY, YYYY-MM, or YYYY-MM-DD. Future dates are not allowed.'
		);

		// Editing #mark-read-date clears date error and aria-invalid immediately
		await session.evaluate(`
			(() => {
				const input = document.getElementById('mark-read-date');
				input.value = '2024/06';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
			})()
		`);
		const markReadAfterEdit = await session.evaluate<{
			ariaInvalid: string | null;
			hasError: boolean;
		}>(`
			(() => ({
				ariaInvalid: document.getElementById('mark-read-date')?.getAttribute('aria-invalid') ?? null,
				hasError: Boolean(document.getElementById('mark-read-error'))
			}))()
		`);
		expect(markReadAfterEdit).toEqual({ ariaInvalid: null, hasError: false });

		// Close MarkReadModal so ReadingHistoryPanel controls are un-inerted
		await session.pressKey('Escape');
		await session.evaluate(`window.__flush()`);

		// 2. ReadingHistoryPanel #edit-completion-date-301-3010 omits inputmode="numeric", ignores IME composing Enter, validates on Enter, and saves valid slash-separated dates on Enter
		await session.openDetails(301);
		await session.evaluate(`
			(() => {
				document.querySelector('[data-read-history-toggle="301"]').click();
				window.__flush();
				document.querySelector('[data-edit-completion="3010"]').click();
				window.__flush();
			})()
		`);
		const historyInputMode = await session.evaluate<string | null>(
			`document.getElementById('edit-completion-date-301-3010')?.getAttribute('inputmode') ?? null`
		);
		expect(historyInputMode).toBeNull();

		const imeAndInvalidResult = await session.evaluate<{
			putCountAfterIme: number;
			putCountAfterInvalid: number;
			ariaInvalid: string | null;
			ariaDescribedby: string | null;
			errorText: string;
		}>(`
			(() => {
				const input = document.getElementById('edit-completion-date-301-3010');
				input.focus();
				input.value = '202406';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();

				// IME composing Enter must NOT trigger submitEditCompletion
				input.dispatchEvent(
					new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, isComposing: true })
				);
				window.__flush();
				const putCountAfterIme = window.__putCalls.length;
				const hasErrorAfterIme = Boolean(document.getElementById('edit-completion-date-301-3010-error'));
				if (hasErrorAfterIme) {
					throw new Error('IME Enter should not validate or submit');
				}

				// Non-composing Enter triggers client validation and blocks PUT
				input.dispatchEvent(
					new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
				);
				window.__flush();
				return {
					putCountAfterIme,
					putCountAfterInvalid: window.__putCalls.length,
					ariaInvalid: input.getAttribute('aria-invalid'),
					ariaDescribedby: input.getAttribute('aria-describedby'),
					errorText: document.getElementById('edit-completion-date-301-3010-error')?.textContent?.trim() ?? ''
				};
			})()
		`);
		expect(imeAndInvalidResult).toEqual({
			putCountAfterIme: 0,
			putCountAfterInvalid: 0,
			ariaInvalid: 'true',
			ariaDescribedby: 'edit-completion-date-301-3010-error edit-completion-date-301-3010-hint',
			errorText: 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).'
		});

		const historyInvalidAx = await session.getAxSummary('#edit-completion-date-301-3010');
		expect(historyInvalidAx.description).toContain(
			'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).'
		);

		// Typing a valid YYYY/MM date clears the inline error, and pressing Enter normalizes & saves '2024-06'
		await session.evaluate(`
			(() => {
				const input = document.getElementById('edit-completion-date-301-3010');
				input.focus();
				input.value = '2024/06';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
			})()
		`);
		await session.pressKey('Enter');

		const afterEnterSave = await session.evaluate<
			Promise<{ putBody: Record<string, unknown>; hasError: boolean; panelText: string }>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 30));
			window.__flush();
			return {
				putBody: window.__putCalls.at(-1)?.body ?? {},
				hasError: Boolean(document.getElementById('edit-completion-date-301-3010-error')),
				panelText: document.getElementById('read-history-panel-301')?.textContent ?? ''
			};
		})()`);
		expect(afterEnterSave.putBody).toMatchObject({ read_at: '2024-06', timezone: 'UTC' });
		expect(afterEnterSave.hasError).toBe(false);
		expect(afterEnterSave.panelText).toContain('2024-06');

		// 3. Stale source filter reset + fallback focus: filter by source="manual", then clear date on 301 -> source transitions to "manual_history", source filter resets to "all", and cards stay visible without dropping focus to BODY
		await session.evaluate(`
			(() => {
				document.querySelector('[data-reading-history-more-filters]').click();
				window.__flush();
				const sourceSelect = document.getElementById('reading-history-source-filter');
				sourceSelect.value = 'manual';
				sourceSelect.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				document.querySelector('[data-edit-completion="3010"]').click();
				window.__flush();
				const input = document.getElementById('edit-completion-date-301-3010');
				input.focus();
				input.value = '';
				input.dispatchEvent(new Event('input', { bubbles: true }));
				window.__flush();
			})()
		`);
		await session.pressKey('Enter');

		const afterSourceTransition = await session.evaluate<
			Promise<{
				sourceFilterValue: string;
				visibleCount: number;
				activeTag: string;
				activeEditAttr: string | null;
			}>
		>(`(async () => {
			await new Promise((r) => setTimeout(r, 40));
			window.__flush();
			const sourceSelect = document.getElementById('reading-history-source-filter');
			return {
				sourceFilterValue: sourceSelect?.value ?? '',
				visibleCount: document.querySelectorAll('[data-read-card]').length,
				activeTag: document.activeElement?.tagName ?? '',
				activeEditAttr: document.activeElement?.getAttribute('data-edit-completion') ?? null
			};
		})()`);
		expect(afterSourceTransition.sourceFilterValue).toBe('all');
		expect(afterSourceTransition.visibleCount).toBe(2);
		expect(afterSourceTransition.activeTag).not.toBe('BODY');
		expect(afterSourceTransition.activeEditAttr).toBe('3010');
	});

	it('exposes AX disabled: true and busy: true across all 13 enhanced submit buttons on /account and /admin while pending, blocks repeat Enter/click POSTs, and keeps focus', async () => {
		async function getAxButtonState(selector: string): Promise<{
			disabled: boolean;
			busy: boolean;
		}> {
			const doc = (await session.send('DOM.getDocument', { depth: 0 })) as {
				root: { nodeId: number };
			};
			const queried = (await session.send('DOM.querySelector', {
				nodeId: doc.root.nodeId,
				selector
			})) as { nodeId: number };
			if (!queried.nodeId) throw new Error(`Missing button selector: ${selector}`);
			const ax = (await session.send('Accessibility.getPartialAXTree', {
				nodeId: queried.nodeId,
				fetchRelatives: false
			})) as {
				nodes?: Array<{
					ignored?: boolean;
					properties?: Array<{ name?: string; value?: { value?: unknown } }>;
				}>;
			};
			const node = (ax.nodes ?? []).find((n) => !n.ignored) ?? (ax.nodes ?? [])[0];
			const propVal = (name: string) =>
				Boolean(node?.properties?.find((p) => p.name === name)?.value?.value);
			return {
				disabled: propVal('disabled'),
				busy: propVal('busy')
			};
		}

		async function verifyPendingSubmitButton(formSelector: string) {
			const btnSelector = `${formSelector} button[type="submit"]`;
			const rect = await session.evaluate<{ x: number; y: number }>(`
				(() => {
					let attempts = 0;
					let resolver = null;
					window.__pendingAuditAttempts = () => attempts;
					window.__resolvePendingAudit = () =>
						resolver?.({
							result: { type: 'failure', status: 400, data: { formId: '__noop__', error: true, fieldErrors: {} } },
							apply: async () => {},
						});
					window.__mockFormAction = () => {
						attempts += 1;
						return new Promise((resolve) => {
							resolver = resolve;
						});
					};
					const formEl = document.querySelector(${JSON.stringify(formSelector)});
					if (!formEl) throw new Error('Missing form ' + ${JSON.stringify(formSelector)});
					const details = formEl.closest('details');
					if (details) details.open = true;
					const btn = formEl.querySelector('button[type="submit"]');
					btn.scrollIntoView({ block: 'center' });
					btn.focus();
					const box = btn.getBoundingClientRect();
					return { x: Math.round(box.left + box.width / 2), y: Math.round(box.top + box.height / 2) };
				})()
			`);

			await session.pressKey('Enter');
			// Repeat Enter and pointer click while pending must dispatch zero duplicate POST requests and keep focus
			await session.pressKey('Enter');
			await session.mouseClickAt(rect.x, rect.y);

			const inFlightDom = await session.evaluate<{
				attempts: number;
				ariaDisabled: string | null;
				ariaBusy: string | null;
				nativeDisabled: boolean;
				focused: boolean;
			}>(`
				(async () => {
					await new Promise((r) => setTimeout(r, 15));
					window.__flush();
					const btn = document.querySelector(${JSON.stringify(btnSelector)});
					return {
						attempts: window.__pendingAuditAttempts(),
						ariaDisabled: btn.getAttribute('aria-disabled'),
						ariaBusy: btn.getAttribute('aria-busy'),
						nativeDisabled: btn.disabled,
						focused: document.activeElement === btn,
					};
				})()
			`);
			const inFlightAx = await getAxButtonState(btnSelector);

			await session.evaluate(`
				(async () => {
					window.__resolvePendingAudit();
					await new Promise((r) => setTimeout(r, 20));
					window.__flush();
				})()
			`);

			const settledDom = await session.evaluate<{
				ariaDisabled: string | null;
				ariaBusy: string | null;
				focused: boolean;
			}>(`
				(() => {
					const btn = document.querySelector(${JSON.stringify(btnSelector)});
					return {
						ariaDisabled: btn.getAttribute('aria-disabled'),
						ariaBusy: btn.getAttribute('aria-busy'),
						focused: document.activeElement === btn,
					};
				})()
			`);
			const settledAx = await getAxButtonState(btnSelector);

			expect(inFlightDom, `${formSelector} DOM while pending`).toEqual({
				attempts: 1,
				ariaDisabled: 'true',
				ariaBusy: 'true',
				nativeDisabled: false,
				focused: true
			});
			expect(inFlightAx, `${formSelector} AXTree while pending`).toEqual({
				disabled: true,
				busy: true
			});
			expect(settledDom, `${formSelector} DOM after settle`).toEqual({
				ariaDisabled: null,
				ariaBusy: null,
				focused: true
			});
			expect(settledAx, `${formSelector} AXTree after settle`).toEqual({
				disabled: false,
				busy: false
			});
		}

		// Mount /account with all 7 enhanced forms active
		await session.evaluate(`
			(() => {
				window.__setRoute('account', {
					user: {
						id: 'u-1',
						profile_id: 'prof-1',
						username: 'alice',
						has_local_username: true,
						display_name: 'Alice',
						role: 'admin',
						must_change_password: false,
					},
					methods: {
						password_enabled: true,
						has_local_username: true,
						recent_auth_verified: false,
						oidc_identities: [
							{ id: 1, issuer: 'https://sso.example', email: 'alice@sso.example', created_at: '' },
						],
					},
					sessions: [
						{
							session_id: 'sess-current',
							client_label: 'Current Browser',
							auth_method: 'password',
							created_at: '2026-10-01T00:00:00Z',
							last_seen_at: '2026-10-01T00:00:00Z',
							is_current: true,
						},
						{
							session_id: 'sess-other',
							client_label: 'Other Device',
							auth_method: 'password',
							created_at: '2026-10-01T00:00:00Z',
							last_seen_at: '2026-10-01T00:00:00Z',
							is_current: false,
						},
					],
					oidcEnabled: true,
					forcePasswordChange: false,
					reauthenticationRequired: true,
					identityLinked: false,
					linkError: false,
				}, null);
				window.__flush();
			})()
		`);

		const accountForms = [
			'form[action="?/changePassword"]',
			'form[action="?/unlink"]',
			'form[action="?/confirmReauth"]',
			'form[action="?/revokeSession"]',
			'form[action="?/revokeOtherSessions"]',
			'form[action="?/resetHistory"]',
			'form[action="?/deleteAccount"]'
		];
		expect(accountForms).toHaveLength(7);
		for (const formSelector of accountForms) {
			await verifyPendingSubmitButton(formSelector);
		}

		// Mount /admin with all 6 enhanced form actions active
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
							has_local_username: true,
							display_name: 'Admin',
							role: 'admin',
							status: 'active',
						},
						{
							id: 'user-2',
							profile_id: 'prof-2',
							username: 'alice',
							has_local_username: true,
							display_name: 'Alice',
							role: 'user',
							status: 'active',
						},
					],
				}, null);
				window.__flush();
			})()
		`);

		const adminForms = [
			'form[action="?/create"]',
			'article[aria-labelledby="account-heading-user-2"] form[action="?/unlock"]',
			'form[action="?/setStatus"]',
			'form[action="?/deleteAccount"]',
			'form[action="?/generateSetupLink"]',
			'form[action="?/createAuthBackup"]'
		];
		expect(adminForms).toHaveLength(6);
		for (const formSelector of adminForms) {
			await verifyPendingSubmitButton(formSelector);
		}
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
						import { createMarkReadSubmit } from './mark-read-form-action.ts';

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
								completions: [
									{
										id: 1010,
										read_id: 101,
										read_at: '2024-06-01',
										rating: 4.5,
										review: '',
										source: 'manual',
										created_at: '2024-06-01T00:00:00Z',
									},
								],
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
								completions: [
									{
										id: 1020,
										read_id: 102,
										read_at: '2024-03',
										rating: null,
										review: '',
										source: 'goodreads_rss',
										created_at: '2024-03-10T00:00:00Z',
									},
								],
							},
						],
					}), { status: 200, headers: { 'content-type': 'application/json' } });
				}
				if (href.startsWith('/api/reading-history/101') && init?.method === 'PUT') {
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
				if (document.querySelector('[data-read-card="101"]')) break;
				await new Promise((r) => setTimeout(r, 15));
				window.__flush();
			}
		})()`);
		const openDateForm = async (readId: number, completionId: number) => {
			await session.openDetails(readId);
			await session.evaluate(`(() => {
				document.querySelector('[data-read-history-toggle="${readId}"]')?.getAttribute('aria-expanded') === 'false' &&
					document.querySelector('[data-read-history-toggle="${readId}"]').click();
				window.__flush();
				document.querySelector('[data-edit-completion="${completionId}"]')?.click();
				window.__flush();
			})()`);
		};
		await openDateForm(102, 1020);
		const describedBy102 = await session.evaluate<string | null>(
			`document.getElementById('edit-completion-date-102-1020')?.getAttribute('aria-describedby') ?? null`
		);
		const rssWarning102 = await session.evaluate<string | null>(
			`document.getElementById('read-date-rss-warning-102')?.textContent?.trim() ?? null`
		);
		await openDateForm(101, 1010);

		const initialDom = await session.evaluate<{
			hint101: string;
			describedBy101: string | null;
		}>(`(() => ({
			hint101: document.getElementById('edit-completion-date-101-1010-hint')?.textContent?.trim() ?? '',
			describedBy101: document.getElementById('edit-completion-date-101-1010')?.getAttribute('aria-describedby') ?? null,
		}))()`);

		expect(initialDom.hint101).toContain('YYYY, YYYY-MM, or YYYY-MM-DD');
		expect(initialDom.hint101.toLowerCase()).toContain('future');
		expect(initialDom.describedBy101).toBe('edit-completion-date-101-1010-hint');
		expect(describedBy102).toBe('edit-completion-date-102-1020-hint read-date-rss-warning-102');
		expect(rssWarning102).toContain('Goodreads RSS');

		// Typing "null" renders READ_DATE_INPUT_VALIDATION_MESSAGE without mentioning "null", sets aria-invalid, prepends error id, and focuses #edit-completion-date-101-1010
		const afterNull = await session.evaluate<
			Promise<{
				ariaInvalid: string | null;
				describedBy: string | null;
				errorText: string;
				errorRole: string | null;
				activeId: string;
			}>
		>(`(async () => {
			const input = document.getElementById('edit-completion-date-101-1010');
			input.value = 'null';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const saveBtn = document.querySelector('[data-save-edit-completion="1010"]');
			saveBtn.focus();
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			window.__flush();
			const errorEl = document.getElementById('edit-completion-date-101-1010-error');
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
			describedBy: 'edit-completion-date-101-1010-error edit-completion-date-101-1010-hint',
			errorText: 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).',
			errorRole: 'alert',
			activeId: 'edit-completion-date-101-1010'
		});
		expect(afterNull.errorText.toLowerCase()).not.toContain('null');

		const axAfterNull = await getAxNodeDetails('#edit-completion-date-101-1010');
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
			const input = document.getElementById('edit-completion-date-101-1010');
			input.value = '10/2024';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const clearedInvalid = input.getAttribute('aria-invalid');
			const clearedErrorExists = Boolean(document.getElementById('edit-completion-date-101-1010-error'));
			const saveBtn = document.querySelector('[data-save-edit-completion="1010"]');
			saveBtn.focus();
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			window.__flush();
			return {
				clearedInvalid,
				clearedErrorExists,
				slashErrorText: document.getElementById('edit-completion-date-101-1010-error')?.textContent?.trim() ?? '',
				slashActiveId: document.activeElement?.id ?? '',
			};
		})()`);

		expect(afterEditAndSlash).toEqual({
			clearedInvalid: null,
			clearedErrorExists: false,
			slashErrorText: 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).',
			slashActiveId: 'edit-completion-date-101-1010'
		});

		await openDateForm(102, 1020);
		// Submitting a future date on Goodreads RSS card #edit-completion-date-102-1020 prepends error before hint and RSS warning and focuses #edit-completion-date-102-1020
		const afterFuture102 = await session.evaluate<
			Promise<{
				ariaInvalid: string | null;
				describedBy: string | null;
				errorText: string;
				activeId: string;
			}>
		>(`(async () => {
			const input = document.getElementById('edit-completion-date-102-1020');
			input.value = '2099-01-01';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const saveBtn = document.querySelector('[data-save-edit-completion="1020"]');
			saveBtn.focus();
			saveBtn.click();
			await new Promise((r) => setTimeout(r, 20));
			window.__flush();
			return {
				ariaInvalid: input.getAttribute('aria-invalid'),
				describedBy: input.getAttribute('aria-describedby'),
				errorText: document.getElementById('edit-completion-date-102-1020-error')?.textContent?.trim() ?? '',
				activeId: document.activeElement?.id ?? '',
			};
		})()`);

		expect(afterFuture102).toEqual({
			ariaInvalid: 'true',
			describedBy: 'edit-completion-date-102-1020-error edit-completion-date-102-1020-hint read-date-rss-warning-102',
			errorText: 'Completion date cannot be in the future.',
			activeId: 'edit-completion-date-102-1020'
		});

		await openDateForm(101, 1010);
		// Valid save that fails on server rolls back and announces error containing item.title
		const rollbackAnnouncements = await session.evaluate<Promise<string[]>>(`(async () => {
			const input = document.getElementById('edit-completion-date-101-1010');
			input.value = '2024-05-15';
			input.dispatchEvent(new Event('input', { bubbles: true }));
			window.__flush();
			const saveBtn = document.querySelector('[data-save-edit-completion="1010"]');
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
