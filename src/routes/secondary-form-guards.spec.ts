import { randomUUID } from 'node:crypto';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	compileSvelteClientBundle
} from '../lib/components/svelte-dom-test-harness';
import { findChromeBinary } from '../lib/test-chrome';

const HARNESS_HOST_SVELTE = `<script lang="ts">
	import { flushSync } from 'svelte';
	import { page } from '$app/state';
	import AccountPage from './account/+page.svelte';
	import AdminPage from './admin/+page.svelte';
	import LoginPage from './login/+page.svelte';
	import ErrorPage from './+error.svelte';

	let routeName = $state<'account' | 'admin' | 'login' | 'error' | null>(null);
	let routeData = $state<Record<string, unknown>>({});
	let routeForm = $state<Record<string, unknown> | null>(null);

	(window as unknown as Record<string, unknown>).__guardHarness = {
		mountRoute(name: 'account' | 'admin' | 'login', props: { data: Record<string, unknown>; form?: Record<string, unknown> | null }) {
			(window as unknown as Record<string, unknown>).__unmountedByErrorUpdate = false;
			flushSync(() => {
				routeName = name;
				routeData = props.data;
				routeForm = props.form ?? null;
			});
		},
		async submitWithResult(selector: string, actionResult: { type: string; status?: number; data?: Record<string, unknown>; error?: Record<string, unknown> }) {
			const form = document.querySelector<HTMLFormElement>(selector);
			if (!form) throw new Error('Missing form: ' + selector);
			const details = form.closest('details');
			if (details) details.open = true;
			const submitter = form.querySelector<HTMLButtonElement>('button[type="submit"]');
			submitter?.focus();

			let finishAction!: () => void;
			const actionDone = new Promise<void>((resolve) => {
				finishAction = resolve;
			});

			(window as unknown as Record<string, unknown>).__mockFormAction = async () => ({
				result: actionResult,
				apply: async () => {
					if (actionResult.type === 'error') {
						(window as unknown as Record<string, unknown>).__unmountedByErrorUpdate = true;
						page.status = actionResult.status ?? 500;
						page.error = (actionResult.error ?? { message: 'Unexpected error' }) as App.Error;
						flushSync(() => {
							routeName = 'error';
						});
						return;
					}
					if (actionResult.type === 'failure') {
						flushSync(() => {
							routeForm = actionResult.data ?? null;
						});
					} else if (actionResult.type === 'success') {
						flushSync(() => {
							routeForm = actionResult.data ?? null;
						});
					}
				}
			});

			const originalListenerDone = new Promise<void>((resolve) => {
				const prev = (window as unknown as Record<string, unknown>).__mockFormAction as () => Promise<unknown>;
				(window as unknown as Record<string, unknown>).__mockFormAction = async () => {
					const outcome = await prev();
					queueMicrotask(() => {
						setTimeout(() => {
							finishAction();
							resolve();
						}, 0);
					});
					return outcome;
				};
			});

			form.dispatchEvent(
				new SubmitEvent('submit', {
					bubbles: true,
					cancelable: true,
					submitter: submitter ?? undefined
				})
			);
			await Promise.all([actionDone, originalListenerDone]);
			await new Promise((r) => setTimeout(r, 20));
		}
	};
</script>

{#if routeName === 'account'}
	<AccountPage data={routeData as never} form={routeForm as never} />
{:else if routeName === 'admin'}
	<AdminPage data={routeData as never} form={routeForm as never} />
{:else if routeName === 'login'}
	<LoginPage data={routeData as never} form={routeForm as never} />
{:else if routeName === 'error'}
	<ErrorPage />
{/if}
`;

const HARNESS_ENTRY_TS = `
import { mount } from 'svelte';
import HarnessHost from './__GuardHarnessHost.svelte';

mount(HarnessHost, { target: document.getElementById('app')! });
`;

describe('secondary route enhanced-form error guards and nested focus preservation', () => {
	const chromeBinary = findChromeBinary();
	const chromeDescribe = chromeBinary ? describe : describe.skip;

	chromeDescribe('Chromium DOM verification', () => {
		let bundle: { js: string; css: string };
		let session: CdpBrowserSession;

		beforeAll(async () => {
			bundle = await compileSvelteClientBundle({
				entryFile: 'src/routes/__guard-harness-entry.ts',
				files: {
					'src/routes/__GuardHarnessHost.svelte': HARNESS_HOST_SVELTE,
					'src/routes/__guard-harness-entry.ts': HARNESS_ENTRY_TS
				}
			});
			session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
			await session.loadBundle(bundle);
		}, 30_000);

		afterAll(async () => {
			await session?.close();
		});

		it('keeps all 6 /account forms, all 5 /admin forms, and both /login forms mounted with typed input and focus across 401, 403, 409, and 503 hook errors', async () => {
			const inputA = `val-${randomUUID()}`;
			const inputB = `val-${randomUUID()}`;
			const inputC = `val-${randomUUID()}`;

			const accountResult = await session.evaluate<{
				formCount: number;
				unmounted: boolean;
				oidcLinkHref: string;
				unlinkDetailsOpen: boolean;
				revokeSessionDetailsOpen: boolean;
				revokeOthersDetailsOpen: boolean;
				typedSnapshot: Record<string, string>;
				alertsSeen: string[];
				focusedTagByCase: string[];
			}>(`(async () => {
				const inputA = ${JSON.stringify(inputA)};
				const inputB = ${JSON.stringify(inputB)};
				const inputC = ${JSON.stringify(inputC)};
				window.__guardHarness.mountRoute('account', {
					data: {
						user: { id: 'u-1', profile_id: 'p-1', username: 'alice', has_local_username: true, display_name: 'Alice', role: 'admin', must_change_password: true },
						methods: {
							password_enabled: true,
							has_local_username: true,
							enrollment_verified: false,
							oidc_identities: [{ id: 11, issuer: 'https://idp.example', email: 'alice@example.org', created_at: '' }]
						},
						sessions: [
							{
								session_id: 'sess_current',
								client_label: 'Firefox on macOS',
								auth_method: 'password',
								ip_prefix: '198.51.100.0/24',
								created_at: '2026-11-28T10:00:00+00:00',
								last_seen_at: '2026-11-28T11:30:00+00:00',
								expires_at: '2026-12-28T11:30:00+00:00',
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
						forcePasswordChange: true,
						reauthenticationRequired: false,
						staleProfile: false,
						identityLinked: false,
						linkError: false,
						enrollConfirmed: false,
						enrollError: false
					},
					form: null
				});

				const oidcLinkAnchor = Array.from(document.querySelectorAll('a')).find((el) =>
					(el.getAttribute('href') || '').includes('/auth/oidc/start?intent=link')
				);
				document.querySelector('#account-current-password').value = inputA;
				document.querySelector('#account-new-password').value = inputB;
				document.querySelector('#reset-history-current-password').value = inputC;
				document.querySelector('#reset-history-confirm').value = 'RESET';
				document.querySelector('#delete-account-current-password').value = inputA;
				document.querySelector('#delete-account-confirm').value = 'DELETE';
				const unlinkDetails = document.querySelector('form[action="?/unlink"]').closest('details');
				const revokeSessionDetails = document.querySelector('form[action="?/revokeSession"]').closest('details');
				const revokeOthersDetails = document.querySelector('form[action="?/revokeOtherSessions"]').closest('details');

				const cases = [
					['form[action="?/changePassword"]', 401, 'session_required', 'Authentication required. Sign in again to continue.'],
					['form[action="?/unlink"]', 403, undefined, 'Request origin could not be verified'],
					['form[action="?/revokeSession"]', 409, 'profile_mismatch', 'This page belongs to a different profile. Reload before continuing.'],
					['form[action="?/revokeOtherSessions"]', 503, 'service_auth_mismatch', "Bookward's recommendation engine is unavailable."],
					['form[action="?/resetHistory"]', 409, 'restore_fence', 'Profile restore in progress. Wait a moment and retry.'],
					['form[action="?/deleteAccount"]', 503, 'engine_unavailable', "Bookward's recommendation engine is unavailable."]
				];
				const alertsSeen = [];
				const focusedTagByCase = [];
				for (const [selector, status, code, detail] of cases) {
					await window.__guardHarness.submitWithResult(selector, {
						type: 'error',
						status,
						error: { ...(code ? { code } : {}), detail, message: detail }
					});
					const form = document.querySelector(selector);
					const activeInsideForm = form.contains(document.activeElement) && document.activeElement !== document.body;
					focusedTagByCase.push(activeInsideForm ? document.activeElement.tagName : 'OUTSIDE');
					const alerts = Array.from(document.querySelectorAll('[role="alert"]'))
						.map((el) => el.textContent.trim())
						.filter((txt) => !txt.startsWith('Set a personal password before continuing.'));
					alertsSeen.push(alerts.join(' | '));
				}

				return {
					formCount: document.querySelectorAll('form').length,
					unmounted: window.__unmountedByErrorUpdate,
					oidcLinkHref: oidcLinkAnchor?.getAttribute('href') ?? '',
					unlinkDetailsOpen: unlinkDetails.open,
					revokeSessionDetailsOpen: revokeSessionDetails.open,
					revokeOthersDetailsOpen: revokeOthersDetails.open,
					typedSnapshot: {
						changeCurrent: document.querySelector('#account-current-password').value,
						changeNew: document.querySelector('#account-new-password').value,
						resetCurrent: document.querySelector('#reset-history-current-password').value,
						resetConfirm: document.querySelector('#reset-history-confirm').value,
						deleteCurrent: document.querySelector('#delete-account-current-password').value,
						deleteConfirm: document.querySelector('#delete-account-confirm').value
					},
					alertsSeen,
					focusedTagByCase
				};
			})()`);

			expect(accountResult).toEqual({
				formCount: 6,
				unmounted: false,
				oidcLinkHref: '/auth/oidc/start?intent=link&profile_id=p-1&force_password_change=1',
				unlinkDetailsOpen: true,
				revokeSessionDetailsOpen: true,
				revokeOthersDetailsOpen: true,
				typedSnapshot: {
					changeCurrent: inputA,
					changeNew: inputB,
					resetCurrent: inputC,
					resetConfirm: 'RESET',
					deleteCurrent: inputA,
					deleteConfirm: 'DELETE'
				},
				alertsSeen: [
					'Authentication required. Sign in again to continue.',
					'Request origin could not be verified',
					'This page belongs to a different profile. Reload before continuing.',
					"Bookward's recommendation engine is unavailable.",
					'Profile restore in progress. Wait a moment and retry.',
					"Bookward's recommendation engine is unavailable."
				],
				focusedTagByCase: ['BUTTON', 'BUTTON', 'BUTTON', 'BUTTON', 'BUTTON', 'BUTTON']
			});

			// /admin: all 5 forms stay mounted and restore focus inside the submitted form
			const adminResult = await session.evaluate<{
				formCount: number;
				unmounted: boolean;
				deleteDetailsOpen: boolean;
				typedSnapshot: Record<string, string>;
				focusedTagByCase: string[];
			}>(`(async () => {
				const inputA = ${JSON.stringify(inputA)};
				const inputB = ${JSON.stringify(inputB)};
				const inputC = ${JSON.stringify(inputC)};
				window.__guardHarness.mountRoute('admin', {
					data: {
						user: { id: 'admin-1', profile_id: 'prof-admin', username: 'owner', has_local_username: true, display_name: 'Owner', role: 'admin', must_change_password: false },
						current_user_id: 'admin-1',
						accounts: [
							{ id: 'user-2', profile_id: 'prof-2', username: 'marcus', has_local_username: true, display_name: 'Marcus', role: 'user', status: 'active' }
						],
						identityBackup: null,
						password_enabled: true
					},
					form: null
				});

				document.querySelector('#create-username').value = 'new-reader';
				document.querySelector('#create-display-name').value = 'New Reader';
				document.querySelector('#create-password').value = inputA;
				document.querySelector('#create-role').value = 'admin';
				document.querySelector('#delete-password-user-2').value = inputB;
				document.querySelector('#delete-confirm-user-2').value = 'marcus';
				document.querySelector('#reset-password-user-2').value = inputC;

				const cases = [
					['form[action="?/create"]', 409, 'profile_mismatch', 'This page belongs to a different profile. Reload before continuing.'],
					['form[action="?/unlock"]', 401, 'session_required', 'Authentication required. Sign in again to continue.'],
					['form[action="?/setStatus"]', 403, undefined, 'Request origin could not be verified'],
					['form[action="?/deleteAccount"]', 503, 'service_auth_mismatch', "Bookward's recommendation engine is unavailable."],
					['form[action="?/resetPassword"]', 503, 'engine_unavailable', "Bookward's recommendation engine is unavailable."]
				];
				const focusedTagByCase = [];
				for (const [selector, status, code, detail] of cases) {
					await window.__guardHarness.submitWithResult(selector, {
						type: 'error',
						status,
						error: { ...(code ? { code } : {}), detail, message: detail }
					});
					const form = document.querySelector(selector);
					focusedTagByCase.push(form.contains(document.activeElement) ? document.activeElement.tagName : 'OUTSIDE');
				}

				const deleteDetails = document.querySelector('form[action="?/deleteAccount"]').closest('details');
				return {
					formCount: document.querySelectorAll('form').length,
					unmounted: window.__unmountedByErrorUpdate,
					deleteDetailsOpen: deleteDetails.open,
					typedSnapshot: {
						createHandle: document.querySelector('#create-username').value,
						createDisplayName: document.querySelector('#create-display-name').value,
						createEntered: document.querySelector('#create-password').value,
						createRole: document.querySelector('#create-role').value,
						deleteEntered: document.querySelector('#delete-password-user-2').value,
						deleteConfirm: document.querySelector('#delete-confirm-user-2').value,
						resetEntered: document.querySelector('#reset-password-user-2').value
					},
					focusedTagByCase
				};
			})()`);

			expect(adminResult).toEqual({
				formCount: 5,
				unmounted: false,
				deleteDetailsOpen: true,
				typedSnapshot: {
					createHandle: 'new-reader',
					createDisplayName: 'New Reader',
					createEntered: inputA,
					createRole: 'admin',
					deleteEntered: inputB,
					deleteConfirm: 'marcus',
					resetEntered: inputC
				},
				focusedTagByCase: ['BUTTON', 'BUTTON', 'BUTTON', 'BUTTON', 'BUTTON']
			});

			// /login: setup and login re-enable submit button BEFORE focus restoration
			const loginResult = await session.evaluate<{
				setupUnmounted: boolean;
				setupDisabled: boolean;
				setupFocusedTag: string;
				setupHandle: string;
				setupEntered: string;
				loginUnmounted: boolean;
				loginDisabled: boolean;
				loginFocusedTag: string;
				loginCredentialFocusId: string;
				loginHandle: string;
				loginEntered: string;
			}>(`(async () => {
				const inputA = ${JSON.stringify(inputA)};
				const inputB = ${JSON.stringify(inputB)};
				window.__guardHarness.mountRoute('login', {
					data: { setup_required: true, local_login_enabled: true, oidc_enabled: false, next: '/', auto_sso: false, manual_login: false, error: '' },
					form: null
				});
				document.querySelector('#setup-username').value = 'first-admin';
				document.querySelector('#setup-password').value = inputA;
				await window.__guardHarness.submitWithResult('form[action="?/setup"]', {
					type: 'error',
					status: 403,
					error: { detail: 'Request origin could not be verified' }
				});
				const setupButton = document.querySelector('form[action="?/setup"] button[type="submit"]');
				const setupSnapshot = {
					setupUnmounted: window.__unmountedByErrorUpdate,
					setupDisabled: setupButton.disabled,
					setupFocusedTag: document.activeElement === setupButton ? 'SUBMIT_BUTTON' : document.activeElement?.tagName ?? 'NONE',
					setupHandle: document.querySelector('#setup-username').value,
					setupEntered: document.querySelector('#setup-password').value
				};

				window.__guardHarness.mountRoute('login', {
					data: { setup_required: false, local_login_enabled: true, oidc_enabled: true, next: '/account', auto_sso: false, manual_login: false, error: '' },
					form: null
				});
				document.querySelector('#login-username').value = 'alice';
				document.querySelector('#login-password').value = inputB;
				await window.__guardHarness.submitWithResult('form[action="?/login"]', {
					type: 'error',
					status: 503,
					error: { detail: "Bookward's recommendation engine is unavailable." }
				});
				const loginButton = document.querySelector('form[action="?/login"] button[type="submit"]');
				const loginErrorFocus = document.activeElement === loginButton ? 'SUBMIT_BUTTON' : document.activeElement?.tagName ?? 'NONE';

				await window.__guardHarness.submitWithResult('form[action="?/login"]', {
					type: 'failure',
					status: 401,
					data: {
						formId: 'login',
						error: true,
						credentialError: true,
						message: 'Username or password is incorrect.',
						fieldErrors: {},
						values: { username: 'alice' }
					}
				});

				return {
					...setupSnapshot,
					loginUnmounted: window.__unmountedByErrorUpdate,
					loginDisabled: loginButton.disabled,
					loginFocusedTag: loginErrorFocus,
					loginCredentialFocusId: document.activeElement?.id ?? '',
					loginHandle: document.querySelector('#login-username').value,
					loginEntered: document.querySelector('#login-password').value
				};
			})()`);

			expect(loginResult).toEqual({
				setupUnmounted: false,
				setupDisabled: false,
				setupFocusedTag: 'SUBMIT_BUTTON',
				setupHandle: 'first-admin',
				setupEntered: inputA,
				loginUnmounted: false,
				loginDisabled: false,
				loginFocusedTag: 'SUBMIT_BUTTON',
				loginCredentialFocusId: 'login-username',
				loginHandle: 'alice',
				loginEntered: inputB
			});
		});

		it('preserves sibling form inputs, role selection, open nested details, and invalid/button focus across sequential nested form failures', async () => {
			const adminInput = `val-${randomUUID()}`;
			const multiFormResult = await session.evaluate<{
				afterCreateFocusId: string;
				afterDeleteFocusId: string;
				afterUnlockFocusInsideUnlock: boolean;
				deleteDetailsStillOpenAfterUnlock: boolean;
				createUsernameAfterSiblingFailures: string;
				createDisplayNameAfterSiblingFailures: string;
				createRoleAfterSiblingFailures: string;
				deleteConfirmAfterSiblingFailures: string;
				accountUnlinkFocusInsideUnlink: boolean;
				accountUnlinkDetailsOpen: boolean;
				accountSsoUsernamePreserved: string;
			}>(`(async () => {
				const adminInput = ${JSON.stringify(adminInput)};
				window.__guardHarness.mountRoute('admin', {
					data: {
						user: { id: 'admin-1', profile_id: 'prof-admin', username: 'owner', has_local_username: true, display_name: 'Owner', role: 'admin', must_change_password: false },
						current_user_id: 'admin-1',
						accounts: [
							{ id: 'user-2', profile_id: 'prof-2', username: 'marcus', has_local_username: true, display_name: 'Marcus', role: 'user', status: 'active' }
						],
						identityBackup: null,
						password_enabled: true
					},
					form: null
				});

				// Step 1: Submit create with short password -> server returns failure with values.role = 'admin'
				document.querySelector('#create-username').value = 'new-admin';
				document.querySelector('#create-display-name').value = 'New Admin';
				document.querySelector('#create-role').value = 'admin';
				await window.__guardHarness.submitWithResult('form[action="?/create"]', {
					type: 'failure',
					status: 400,
					data: {
						formId: 'create',
						error: true,
						message: 'Use a password between 12 and 1024 characters.',
						fieldErrors: { password: 'Use a password between 12 and 1024 characters.' },
						values: { username: 'new-admin', display_name: 'New Admin', role: 'admin' }
					}
				});
				const afterCreateFocusId = document.activeElement?.id ?? '';

				// Step 2: Open nested deleteAccount <details> and fail validation on confirm_username
				document.querySelector('#delete-password-user-2').value = adminInput;
				document.querySelector('#delete-confirm-user-2').value = 'wrong-name';
				await window.__guardHarness.submitWithResult('form[action="?/deleteAccount"]', {
					type: 'failure',
					status: 400,
					data: {
						formId: 'deleteAccount-user-2',
						error: true,
						message: 'Type the username to confirm deleting this account.',
						fieldErrors: { confirm_username: 'Type the username to confirm deleting this account.' }
					}
				});
				const afterDeleteFocusId = document.activeElement?.id ?? '';

				// Step 3: Fail sibling unlock form -> deleteAccount <details> must remain open and create values must stay intact!
				await window.__guardHarness.submitWithResult('form[action="?/unlock"]', {
					type: 'failure',
					status: 404,
					data: {
						formId: 'unlock-user-2',
						error: true,
						message: 'Account not found.',
						fieldErrors: {}
					}
				});
				const unlockForm = document.querySelector('form[action="?/unlock"]');
				const deleteDetails = document.querySelector('form[action="?/deleteAccount"]').closest('details');
				const adminSnapshot = {
					afterCreateFocusId,
					afterDeleteFocusId,
					afterUnlockFocusInsideUnlock: unlockForm.contains(document.activeElement),
					deleteDetailsStillOpenAfterUnlock: deleteDetails.open,
					createUsernameAfterSiblingFailures: document.querySelector('#create-username').value,
					createDisplayNameAfterSiblingFailures: document.querySelector('#create-display-name').value,
					createRoleAfterSiblingFailures: document.querySelector('#create-role').value,
					deleteConfirmAfterSiblingFailures: document.querySelector('#delete-confirm-user-2').value
				};

				// Step 4: On /account (SSO-only enrolling local username), fail changePassword then fail nested unlink <details>
				window.__guardHarness.mountRoute('account', {
					data: {
						user: { id: 'sso-1', profile_id: 'prof-sso', username: '', has_local_username: false, display_name: 'SSO Reader', role: 'user', must_change_password: false },
						methods: {
							password_enabled: false,
							has_local_username: false,
							enrollment_verified: true,
							oidc_identities: [
								{ id: 19, issuer: 'https://idp.example', email: 'sso@example.org', created_at: '' },
								{ id: 20, issuer: 'https://backup.example', email: 'sso2@example.org', created_at: '' }
							]
						},
						sessions: [],
						oidcEnabled: true,
						enrollmentVerified: true,
						forcePasswordChange: false,
						reauthenticationRequired: false,
						staleProfile: false,
						identityLinked: false,
						linkError: false,
						enrollConfirmed: false,
						enrollError: false
					},
					form: null
				});
				document.querySelector('#account-username').value = 'chosen-local';
				await window.__guardHarness.submitWithResult('form[action="?/changePassword"]', {
					type: 'failure',
					status: 400,
					data: {
						formId: 'changePassword',
						error: true,
						message: 'Use a password between 12 and 1024 characters.',
						fieldErrors: { new_password: 'Use a password between 12 and 1024 characters.' },
						values: { username: 'chosen-local' }
					}
				});

				await window.__guardHarness.submitWithResult('form[action="?/unlink"]', {
					type: 'failure',
					status: 400,
					data: {
						formId: 'unlink',
						error: true,
						message: 'Add a password before removing the last sign-in method.',
						fieldErrors: {}
					}
				});
				const unlinkForm = document.querySelector('form[action="?/unlink"]');
				const unlinkDetails = unlinkForm.closest('details');

				return {
					...adminSnapshot,
					accountUnlinkFocusInsideUnlink: unlinkForm.contains(document.activeElement),
					accountUnlinkDetailsOpen: unlinkDetails.open,
					accountSsoUsernamePreserved: document.querySelector('#account-username').value
				};
			})()`);

			expect(multiFormResult).toEqual({
				afterCreateFocusId: 'create-password',
				afterDeleteFocusId: 'delete-confirm-user-2',
				afterUnlockFocusInsideUnlock: true,
				deleteDetailsStillOpenAfterUnlock: true,
				createUsernameAfterSiblingFailures: 'new-admin',
				createDisplayNameAfterSiblingFailures: 'New Admin',
				createRoleAfterSiblingFailures: 'admin',
				deleteConfirmAfterSiblingFailures: 'wrong-name',
				accountUnlinkFocusInsideUnlink: true,
				accountUnlinkDetailsOpen: true,
				accountSsoUsernamePreserved: 'chosen-local'
			});
		});
	});
});
