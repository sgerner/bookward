import { existsSync } from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import tailwindcss from '@tailwindcss/vite';
import { build, type Plugin } from 'vite';
import { describe, expect, it } from 'vitest';
import { findChromeBinary, spawnIsolatedChrome } from '../lib/test-chrome';

const ROUTES_DIR = dirname(fileURLToPath(import.meta.url));
const PROJECT_ROOT = resolve(ROUTES_DIR, '../..');

function getFreePort(): Promise<number> {
	return new Promise((resolvePort, reject) => {
		const server = net.createServer();
		server.listen(0, '127.0.0.1', () => {
			const address = server.address();
			const port = typeof address === 'object' && address ? address.port : 0;
			server.close((err) => (err ? reject(err) : resolvePort(port)));
		});
		server.on('error', reject);
	});
}

class CdpClient {
	private ws: WebSocket | null = null;
	private nextId = 1;
	private pending = new Map<
		number,
		{ resolve: (value: unknown) => void; reject: (err: Error) => void }
	>();

	constructor(private readonly wsUrl: string) {}

	async connect(): Promise<void> {
		const ws = new WebSocket(this.wsUrl);
		this.ws = ws;
		await new Promise<void>((resolveOpen, rejectOpen) => {
			ws.addEventListener('open', () => resolveOpen(), { once: true });
			ws.addEventListener('error', () => rejectOpen(new Error('CDP WebSocket error')), {
				once: true
			});
		});
		ws.addEventListener('message', (event) => {
			const payload = JSON.parse(String(event.data)) as {
				id?: number;
				result?: unknown;
				error?: unknown;
			};
			if (!payload.id) return;
			const waiter = this.pending.get(payload.id);
			if (!waiter) return;
			this.pending.delete(payload.id);
			if (payload.error) waiter.reject(new Error(JSON.stringify(payload.error)));
			else waiter.resolve(payload.result);
		});
	}

	send<T = Record<string, unknown>>(
		method: string,
		params: Record<string, unknown> = {}
	): Promise<T> {
		const id = this.nextId++;
		return new Promise<T>((resolveSend, rejectSend) => {
			this.pending.set(id, {
				resolve: resolveSend as (value: unknown) => void,
				reject: rejectSend
			});
			this.ws?.send(JSON.stringify({ id, method, params }));
		});
	}

	async eval<T>(expression: string): Promise<T> {
		const response = await this.send<{
			result?: { value?: T };
			exceptionDetails?: unknown;
		}>('Runtime.evaluate', {
			expression,
			awaitPromise: true,
			returnByValue: true
		});
		if (response.exceptionDetails) {
			throw new Error(`CDP eval error: ${JSON.stringify(response.exceptionDetails)}`);
		}
		return response.result?.value as T;
	}

	close(): void {
		this.ws?.close();
	}
}

async function buildFormGuardHarness() {
	const virtualEntryId = '\0virtual:form-guard-entry.ts';
	const virtualPageStateId = '\0virtual:kit-state.svelte.js';
	const virtualFormsId = '\0virtual:kit-forms.js';

	const plugin: Plugin = {
		name: 'virtual-form-guard-kit',
		resolveId(id) {
			if (id === 'virtual:form-guard-entry.ts') return virtualEntryId;
			if (id === '$app/state') return virtualPageStateId;
			if (id === '$app/forms') return virtualFormsId;
			if (id === '#lib') return join(PROJECT_ROOT, 'src/lib/index.js');
			if (id.startsWith('#lib/')) {
				const sub = id.slice('#lib/'.length);
				const direct = join(PROJECT_ROOT, 'src/lib', sub);
				if (existsSync(direct)) return direct;
				if (sub.endsWith('.js')) {
					const tsPath = join(PROJECT_ROOT, 'src/lib', `${sub.slice(0, -3)}.ts`);
					if (existsSync(tsPath)) return tsPath;
				}
			}
			return null;
		},
		load(id) {
			if (id === virtualPageStateId) {
				return `
					export const page = $state({
						url: new URL('http://127.0.0.1/'),
						params: {},
						route: { id: '/' },
						status: 200,
						error: null,
						data: {},
						form: null,
						state: {}
					});
				`;
			}
			if (id === virtualFormsId) {
				return `
					export function enhance(formElement, submit) {
						const onSubmit = async (event) => {
							event.preventDefault();
							const action = new URL(formElement.getAttribute('action') || window.location.href, window.location.href);
							const formData = new FormData(formElement);
							const callback = typeof submit === 'function'
								? await submit({
										action,
										formData,
										formElement,
										controller: new AbortController(),
										submitter: event.submitter ?? null,
										cancel: () => {}
								  })
								: null;
							const result = window.__nextActionResult;
							const update = async ({ reset = true } = {}) => {
								if (result.type === 'error') {
									// Simulate SvelteKit applyAction(error) unmounting the route into +error.svelte!
									window.__unmountedByErrorUpdate = true;
									window.__guardHarness.mountError(result.status ?? 500, result.error);
									return;
								}
								if (reset) formElement.reset();
							};
							if (typeof callback === 'function') {
								await callback({ action, formData, formElement, result, update });
							} else {
								await update();
							}
							window.__lastSubmitDone?.();
						};
						formElement.addEventListener('submit', onSubmit);
						return {
							destroy() {
								formElement.removeEventListener('submit', onSubmit);
							}
						};
					}
				`;
			}
			if (id === virtualEntryId) {
				return `
					import { flushSync, mount, unmount } from 'svelte';
					import { page } from '$app/state';
					import '${join(ROUTES_DIR, 'layout.css')}';
					import AccountPage from '${join(ROUTES_DIR, 'account/+page.svelte')}';
					import AdminPage from '${join(ROUTES_DIR, 'admin/+page.svelte')}';
					import LoginPage from '${join(ROUTES_DIR, 'login/+page.svelte')}';
					import ErrorPage from '${join(ROUTES_DIR, '+error.svelte')}';

					const routes = {
						account: AccountPage,
						admin: AdminPage,
						login: LoginPage
					};
					let current = null;

					window.__guardHarness = {
						mountRoute(name, props) {
							const target = document.getElementById('app');
							if (current) {
								unmount(current);
								current = null;
							}
							target.innerHTML = '';
							window.__unmountedByErrorUpdate = false;
							flushSync(() => {
								current = mount(routes[name], { target, props });
							});
						},
						mountError(status, error) {
							const target = document.getElementById('app');
							if (current) {
								unmount(current);
								current = null;
							}
							target.innerHTML = '';
							page.status = status;
							page.error = error;
							flushSync(() => {
								current = mount(ErrorPage, { target });
							});
						},
						async submitWithResult(selector, actionResult) {
							window.__nextActionResult = actionResult;
							const done = new Promise((resolveDone) => {
								window.__lastSubmitDone = resolveDone;
							});
							const form = document.querySelector(selector);
							if (!form) throw new Error('Missing form: ' + selector);
							form.dispatchEvent(new SubmitEvent('submit', { bubbles: true, cancelable: true }));
							await done;
						}
					};
				`;
			}
			return null;
		}
	};

	const result = await build({
		root: PROJECT_ROOT,
		configFile: false,
		logLevel: 'silent',
		plugins: [
			plugin,
			tailwindcss(),
			svelte({
				compilerOptions: {
					runes: ({ filename }) =>
						filename.split(/[/\\]/).includes('node_modules') ? undefined : true
				}
			})
		],
		build: {
			write: false,
			target: 'esnext',
			minify: false,
			cssCodeSplit: false,
			rollupOptions: {
				input: 'virtual:form-guard-entry.ts',
				output: {
					entryFileNames: 'assets/entry.js',
					chunkFileNames: 'assets/[name]-[hash].js',
					assetFileNames: 'assets/[name][extname]'
				}
			}
		}
	});

	const outputs = Array.isArray(result) ? result : [result];
	const files = new Map<string, { body: string | Uint8Array; contentType: string }>();
	const cssLinks: string[] = [];

	for (const bundle of outputs) {
		if (!('output' in bundle)) continue;
		for (const item of bundle.output) {
			const urlPath = `/${item.fileName}`;
			if (item.type === 'chunk') {
				files.set(urlPath, {
					body: item.code,
					contentType: 'text/javascript; charset=utf-8'
				});
			} else {
				const contentType = item.fileName.endsWith('.css')
					? 'text/css; charset=utf-8'
					: item.fileName.endsWith('.svg')
						? 'image/svg+xml'
						: 'application/octet-stream';
				files.set(urlPath, { body: item.source, contentType });
				if (item.fileName.endsWith('.css')) {
					cssLinks.push(`<link rel="stylesheet" href="${urlPath}" />`);
				}
			}
		}
	}

	files.set('/', {
		contentType: 'text/html; charset=utf-8',
		body: `<!doctype html><html lang="en" data-theme="cerberus" data-mode="dark" class="dark"><head><meta charset="utf-8" />${cssLinks.join('')}</head><body><div id="app"></div><script type="module" src="/assets/entry.js"></script></body></html>`
	});
	return files;
}

describe('secondary route enhanced-form error guards', () => {
	const chromeBinary = findChromeBinary();
	const chromeIt = chromeBinary ? it : it.skip;

	chromeIt(
		'keeps all 6 /account forms, all 5 /admin forms, and both /login forms mounted with typed input across 401, 403, 409, and 503 hook errors',
		async () => {
			const files = await buildFormGuardHarness();
			const server = http.createServer((req, res) => {
				const urlPath = new URL(req.url ?? '/', 'http://127.0.0.1').pathname;
				const asset = files.get(urlPath);
				if (!asset) {
					res.writeHead(404);
					res.end('Not found');
					return;
				}
				res.writeHead(200, { 'content-type': asset.contentType });
				res.end(asset.body);
			});
			const serverPort = await new Promise<number>((resolveListen, rejectListen) => {
				server.listen(0, '127.0.0.1', () => {
					const addr = server.address();
					resolveListen(typeof addr === 'object' && addr ? addr.port : 0);
				});
				server.on('error', rejectListen);
			});

			const binary = chromeBinary!;
			const debugPort = await getFreePort();
			let closeChrome: (() => Promise<void>) | null = null;
			let cdp: CdpClient | null = null;

			try {
				const spawned = spawnIsolatedChrome({
					binary,
					profilePrefix: 'bookward-form-guards-',
					args: [
						...(binary.includes('chrome-headless-shell') ? [] : ['--headless=new']),
						'--disable-background-networking',
						`--remote-debugging-port=${debugPort}`,
						'about:blank'
					],
					stdio: 'ignore'
				});
				closeChrome = spawned.close;
				let wsUrl = '';
				for (let attempt = 0; attempt < 80; attempt++) {
					try {
						const res = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
						if (res.ok) {
							const targets = (await res.json()) as Array<{
								type: string;
								webSocketDebuggerUrl?: string;
							}>;
							const target = targets.find((t) => t.type === 'page');
							if (target?.webSocketDebuggerUrl) {
								wsUrl = target.webSocketDebuggerUrl;
								break;
							}
						}
					} catch {
						/* wait for debugger */
					}
					await new Promise((r) => setTimeout(r, 50));
				}
				expect(wsUrl).toBeTruthy();

				cdp = new CdpClient(wsUrl);
				await cdp.connect();
				await cdp.send('Page.enable');
				await cdp.send('Runtime.enable');
				await cdp.send('Page.navigate', { url: `http://127.0.0.1:${serverPort}/` });

				for (let attempt = 0; attempt < 80; attempt++) {
					const ready = await cdp.eval<boolean>(
						"typeof window.__guardHarness?.mountRoute === 'function'"
					);
					if (ready) break;
					await new Promise((r) => setTimeout(r, 50));
				}

				// 1. /account: all 6 forms stay mounted, preserve typed input, keep <details> open, and show inline alerts on 401/403/409/503
				const accountResult = await cdp.eval<{
					formCount: number;
					unmounted: boolean;
					unlinkDetailsOpen: boolean;
					revokeSessionDetailsOpen: boolean;
					revokeOthersDetailsOpen: boolean;
					typedSnapshot: Record<string, string>;
					alertsSeen: string[];
				}>(`(async () => {
					window.__guardHarness.mountRoute('account', {
						data: {
							user: { id: 'u-1', profile_id: 'p-1', username: 'alice', has_local_username: true, display_name: 'Alice', role: 'admin', must_change_password: false },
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
							forcePasswordChange: false,
							reauthenticationRequired: false,
							identityLinked: false,
							linkError: false,
							enrollConfirmed: false,
							enrollError: false
						},
						form: null
					});

					document.querySelector('#account-current-password').value = 'Current-Pass-123!';
					document.querySelector('#account-new-password').value = 'Updated-Pass-456!';
					document.querySelector('#reset-history-current-password').value = 'Reset-Pass-123!';
					document.querySelector('#reset-history-confirm').value = 'RESET';
					document.querySelector('#delete-account-current-password').value = 'Delete-Pass-123!';
					document.querySelector('#delete-account-confirm').value = 'DELETE';
					const unlinkDetails = document.querySelector('form[action="?/unlink"]').closest('details');
					const revokeSessionDetails = document.querySelector('form[action="?/revokeSession"]').closest('details');
					const revokeOthersDetails = document.querySelector('form[action="?/revokeOtherSessions"]').closest('details');

					const cases = [
						['form[action="?/changePassword"]', 401, 'Authentication required. Sign in again to continue.'],
						['form[action="?/unlink"]', 403, 'Request origin could not be verified'],
						['form[action="?/revokeSession"]', 409, 'This page belongs to a different profile. Reload before continuing.'],
						['form[action="?/revokeOtherSessions"]', 503, "Bookward's recommendation engine is unavailable."],
						['form[action="?/resetHistory"]', 409, 'This page belongs to a different profile. Reload before continuing.'],
						['form[action="?/deleteAccount"]', 503, "Bookward's recommendation engine is unavailable."]
					];
					const alertsSeen = [];
					for (const [selector, status, detail] of cases) {
						await window.__guardHarness.submitWithResult(selector, {
							type: 'error',
							status,
							error: { detail, message: detail }
						});
						const alerts = Array.from(document.querySelectorAll('[role="alert"]')).map((el) => el.textContent.trim());
						alertsSeen.push(alerts.join(' | '));
					}

					return {
						formCount: document.querySelectorAll('form').length,
						unmounted: window.__unmountedByErrorUpdate,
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
						alertsSeen
					};
				})()`);

				expect(accountResult).toEqual({
					formCount: 6,
					unmounted: false,
					unlinkDetailsOpen: true,
					revokeSessionDetailsOpen: true,
					revokeOthersDetailsOpen: true,
					typedSnapshot: {
						changeCurrent: 'Current-Pass-123!',
						changeNew: 'Updated-Pass-456!',
						resetCurrent: 'Reset-Pass-123!',
						resetConfirm: 'RESET',
						deleteCurrent: 'Delete-Pass-123!',
						deleteConfirm: 'DELETE'
					},
					alertsSeen: [
						'Authentication required. Sign in again to continue.',
						'Request origin could not be verified',
						'This page belongs to a different profile. Reload before continuing.',
						"Bookward's recommendation engine is unavailable.",
						'This page belongs to a different profile. Reload before continuing.',
						"Bookward's recommendation engine is unavailable."
					]
				});

				// 2. /admin: all 5 forms stay mounted, preserve typed input + role selection, and keep delete <details> open
				const adminResult = await cdp.eval<{
					formCount: number;
					unmounted: boolean;
					deleteDetailsOpen: boolean;
					typedSnapshot: Record<string, string>;
					alertsSeen: string[];
				}>(`(async () => {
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
					document.querySelector('#create-password').value = 'Temporary-Pass-123!';
					document.querySelector('#create-role').value = 'admin';
					document.querySelector('#delete-password-user-2').value = 'Owner-Pass-123!';
					document.querySelector('#delete-confirm-user-2').value = 'marcus';
					document.querySelector('#reset-password-user-2').value = 'Reset-User-Pass-123!';

					const cases = [
						['form[action="?/create"]', 409, 'This page belongs to a different profile. Reload before continuing.'],
						['form[action="?/unlock"]', 401, 'Authentication required. Sign in again to continue.'],
						['form[action="?/setStatus"]', 403, 'Request origin could not be verified'],
						['form[action="?/deleteAccount"]', 503, "Bookward's recommendation engine is unavailable."],
						['form[action="?/resetPassword"]', 503, "Bookward's recommendation engine is unavailable."]
					];
					const alertsSeen = [];
					for (const [selector, status, detail] of cases) {
						await window.__guardHarness.submitWithResult(selector, {
							type: 'error',
							status,
							error: { detail, message: detail }
						});
						const alerts = Array.from(document.querySelectorAll('[role="alert"]')).map((el) => el.textContent.trim());
						alertsSeen.push(alerts.join(' | '));
					}

					// Trigger deleteAccount error again to confirm <details> stays open when deleteAccount is the active error
					await window.__guardHarness.submitWithResult('form[action="?/deleteAccount"]', {
						type: 'error',
						status: 409,
						error: { detail: 'This page belongs to a different profile. Reload before continuing.' }
					});
					const deleteDetails = document.querySelector('form[action="?/deleteAccount"]').closest('details');

					return {
						formCount: document.querySelectorAll('form').length,
						unmounted: window.__unmountedByErrorUpdate,
						deleteDetailsOpen: deleteDetails.open,
						typedSnapshot: {
							createUsername: document.querySelector('#create-username').value,
							createDisplayName: document.querySelector('#create-display-name').value,
							createPassword: document.querySelector('#create-password').value,
							createRole: document.querySelector('#create-role').value,
							deletePassword: document.querySelector('#delete-password-user-2').value,
							deleteConfirm: document.querySelector('#delete-confirm-user-2').value,
							resetPassword: document.querySelector('#reset-password-user-2').value
						},
						alertsSeen
					};
				})()`);

				expect(adminResult).toEqual({
					formCount: 5,
					unmounted: false,
					deleteDetailsOpen: true,
					typedSnapshot: {
						createUsername: 'new-reader',
						createDisplayName: 'New Reader',
						createPassword: 'Temporary-Pass-123!',
						createRole: 'admin',
						deletePassword: 'Owner-Pass-123!',
						deleteConfirm: 'marcus',
						resetPassword: 'Reset-User-Pass-123!'
					},
					alertsSeen: [
						'This page belongs to a different profile. Reload before continuing.',
						'Authentication required. Sign in again to continue.',
						'Request origin could not be verified',
						"Bookward's recommendation engine is unavailable.",
						"Bookward's recommendation engine is unavailable."
					]
				});

				// 3. /login: both setup and login forms stay mounted, reset submitting=false, and preserve typed input
				const loginResult = await cdp.eval<{
					setupUnmounted: boolean;
					setupDisabled: boolean;
					setupUsername: string;
					setupPassword: string;
					setupAlert: string;
					loginUnmounted: boolean;
					loginDisabled: boolean;
					loginUsername: string;
					loginPassword: string;
					loginAlert: string;
				}>(`(async () => {
					window.__guardHarness.mountRoute('login', {
						data: { setup_required: true, local_login_enabled: true, oidc_enabled: false, next: '/', auto_sso: false, manual_login: false, error: '' },
						form: null
					});
					document.querySelector('#setup-username').value = 'first-admin';
					document.querySelector('#setup-password').value = 'First-Admin-Pass-123!';
					await window.__guardHarness.submitWithResult('form[action="?/setup"]', {
						type: 'error',
						status: 403,
						error: { detail: 'Request origin could not be verified' }
					});
					const setupSnapshot = {
						setupUnmounted: window.__unmountedByErrorUpdate,
						setupDisabled: document.querySelector('form[action="?/setup"] button[type="submit"]').disabled,
						setupUsername: document.querySelector('#setup-username').value,
						setupPassword: document.querySelector('#setup-password').value,
						setupAlert: document.querySelector('[role="alert"]')?.textContent.trim() ?? ''
					};

					window.__guardHarness.mountRoute('login', {
						data: { setup_required: false, local_login_enabled: true, oidc_enabled: true, next: '/account', auto_sso: false, manual_login: false, error: '' },
						form: null
					});
					document.querySelector('#login-username').value = 'alice';
					document.querySelector('#login-password').value = 'Alice-Secret-Pass-123!';
					await window.__guardHarness.submitWithResult('form[action="?/login"]', {
						type: 'error',
						status: 503,
						error: { detail: "Bookward's recommendation engine is unavailable." }
					});
					return {
						...setupSnapshot,
						loginUnmounted: window.__unmountedByErrorUpdate,
						loginDisabled: document.querySelector('form[action="?/login"] button[type="submit"]').disabled,
						loginUsername: document.querySelector('#login-username').value,
						loginPassword: document.querySelector('#login-password').value,
						loginAlert: document.querySelector('[role="alert"]')?.textContent.trim() ?? ''
					};
				})()`);

				expect(loginResult).toEqual({
					setupUnmounted: false,
					setupDisabled: false,
					setupUsername: 'first-admin',
					setupPassword: 'First-Admin-Pass-123!',
					setupAlert: 'Request origin could not be verified',
					loginUnmounted: false,
					loginDisabled: false,
					loginUsername: 'alice',
					loginPassword: 'Alice-Secret-Pass-123!',
					loginAlert: "Bookward's recommendation engine is unavailable."
				});
			} finally {
				cdp?.close();
				await closeChrome?.();
				await new Promise<void>((resolveClose) => server.close(() => resolveClose()));
			}
		},
		30_000
	);
});
