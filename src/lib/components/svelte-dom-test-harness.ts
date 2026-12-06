import type { ChildProcess } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import type { Readable, Writable } from 'node:stream';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import tailwindcss from '@tailwindcss/vite';
import { build, type Plugin, type PluginOption, type Rollup } from 'vite';
import { resolveChromeBinary, spawnIsolatedChrome } from '../test-chrome';

export { resolveChromeBinary };

type VirtualFiles = Record<string, string>;

const SVELTEKIT_SHIM_IDS: Record<string, string> = {
	'$app/state': '\0shim:kit-app-state.svelte.js',
	'$app/navigation': '\0shim:kit-app-navigation.svelte.js',
	'$app/forms': '\0shim:kit-app-forms.js',
};

const SVELTEKIT_SHIMS_BY_ID: Record<string, string> = {
	'\0shim:kit-app-state.svelte.js': `
		let _url = $state(new URL('http://bookward.test/'));
		let _shallow = $state(null);
		let _params = $state({});
		let _route = $state({ id: '/' });
		let _status = $state(200);
		let _error = $state(null);
		let _data = $state({});
		let _form = $state(null);
		let _state = $state({});

		export const page = {
			get url() { return _url; },
			set url(next) {
				_url = next instanceof URL ? next : new URL(String(next), 'http://bookward.test/');
				_shallow = null;
			},
			get shallow() { return _shallow; },
			set shallow(next) { _shallow = next; },
			get params() { return _params; },
			set params(next) { _params = next; },
			get route() { return _route; },
			set route(next) { _route = next; },
			get status() { return _status; },
			set status(next) { _status = next; },
			get error() { return _error; },
			set error(next) { _error = next; },
			get data() { return _data; },
			set data(next) { _data = next; },
			get form() { return _form; },
			set form(next) { _form = next; },
			get state() { return _state; },
			set state(next) { _state = next; },
		};
		export const navigating = $state({
			to: null,
			from: null,
			type: null,
			willUnload: false,
			delta: null,
			complete: null,
		});
		export const updated = {
			current: false,
			check: async () => false,
		};
		export function setHarnessPage(patch = {}) {
			if (patch.url instanceof URL) {
				page.url = patch.url;
			} else if (typeof patch.href === 'string') {
				const base = typeof window !== 'undefined' ? window.location.href : page.url.href;
				page.url = new URL(patch.href, base);
			}
			if ('shallow' in patch) {
				page.shallow = patch.shallow;
			}
			if (typeof patch.status === 'number') {
				page.status = patch.status;
			}
			if ('error' in patch) {
				page.error = patch.error;
			}
			if ('data' in patch && patch.data && typeof patch.data === 'object') {
				page.data = patch.data;
			}
			if ('form' in patch) {
				page.form = patch.form;
			}
			if ('state' in patch && patch.state && typeof patch.state === 'object') {
				page.state = patch.state;
			}
		}
		if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
			window.addEventListener('popstate', (event) => {
				const resolved = new URL(window.location.href);
				page.state = event?.state ?? {};
				if (page.shallow !== null) {
					page.shallow = resolved.href === page.url.href ? null : { url: resolved };
				} else {
					page.url = resolved;
				}
			});
		}
	`,
	'\0shim:kit-app-navigation.svelte.js': `
		import { page } from '$app/state';
		export async function refreshAll() {
			if (typeof window !== 'undefined' && typeof window.__mockRefreshAll === 'function') {
				await window.__mockRefreshAll();
			}
		}
		export async function invalidate() {}
		export async function invalidateAll() {
			await refreshAll();
		}
		export function pushState(url, state = {}) {
			const base = typeof window !== 'undefined' ? window.location.href : page.url.href;
			const resolved = new URL(String(url), base);
			if (typeof window !== 'undefined' && window.history) {
				window.history.pushState(state, '', resolved);
			}
			page.state = state;
			page.shallow = { url: resolved };
		}
		export function replaceState(url, state = {}) {
			const base = typeof window !== 'undefined' ? window.location.href : page.url.href;
			const resolved = new URL(String(url), base);
			if (typeof window !== 'undefined' && window.history) {
				window.history.replaceState(state, '', resolved);
			}
			page.state = state;
			page.shallow = { url: resolved };
		}
		export async function goto(url, opts = {}) {
			if (typeof window !== 'undefined' && url !== undefined && url !== null) {
				const resolved = new URL(String(url), window.location.href);
				const state = opts?.state ?? {};
				if (opts?.replaceState || opts?.replace) {
					window.history.replaceState(state, '', resolved);
				} else {
					window.history.pushState(state, '', resolved);
				}
				page.state = state;
				if (opts?.shallow) {
					page.shallow = { url: resolved };
				} else {
					page.url = resolved;
					page.shallow = null;
				}
			}
			if (typeof window !== 'undefined' && typeof window.__mockGoto === 'function') {
				await window.__mockGoto(url, opts);
			} else if (opts?.refreshAll || opts?.invalidateAll) {
				await refreshAll();
			}
		}
		export function beforeNavigate() {}
		export function afterNavigate() {}
		export function onNavigate() {}
		export async function preloadData() {
			return { type: 'loaded', status: 200, data: {} };
		}
		export async function preloadCode() {}
	`,
	'\0shim:kit-app-forms.js': `
		import { page } from '$app/state';
		export async function applyAction(result) {
			if (!result || typeof result !== 'object') return;
			if (result.type === 'success') {
				page.status = typeof result.status === 'number' ? result.status : 200;
				page.form = result.data ?? null;
			} else if (result.type === 'failure') {
				page.status = typeof result.status === 'number' ? result.status : 400;
				page.form = result.data ?? null;
			} else if (result.type === 'error') {
				page.status = typeof result.status === 'number' ? result.status : 500;
				page.error = result.error ?? { message: 'Action failed' };
			} else if (result.type === 'redirect' && result.location && typeof window !== 'undefined') {
				const resolved = new URL(String(result.location), window.location.href);
				window.history.pushState({}, '', resolved);
				page.url = resolved;
				page.shallow = null;
			}
		}
		export function deserialize(text) {
			return JSON.parse(text);
		}
		export function enhance(formElement, submit) {
			if (typeof globalThis.__bookwardEnhance === 'function') {
				return globalThis.__bookwardEnhance(formElement, submit);
			}
			if (!formElement || typeof formElement.addEventListener !== 'function') {
				return { destroy() {} };
			}
			const handleSubmit = async (event) => {
				event.preventDefault();
				let cancelled = false;
				const action = new URL(
					formElement.getAttribute('action') || window.location.href,
					window.location.href,
				);
				const formData = new FormData(formElement);
				const submitter = event.submitter ?? null;
				const callback =
					typeof submit === 'function'
						? await submit({
								action,
								formData,
								formElement,
								controller: new AbortController(),
								submitter,
								cancel: () => {
									cancelled = true;
								},
							})
						: undefined;
				if (cancelled) return;
				const mockHandler =
					typeof window !== 'undefined' ? window.__mockFormAction : undefined;
				if (typeof mockHandler === 'function') {
					const outcome = await mockHandler({
						action,
						formData,
						formElement,
						submitter,
					});
					if (!outcome || typeof callback !== 'function') return;
					await callback({
						action,
						formData,
						formElement,
						result: outcome.result,
						update: async (opts) => {
							if (opts?.reset && typeof formElement.reset === 'function') {
								formElement.reset();
							}
							if (typeof outcome.apply === 'function') {
								await outcome.apply(opts);
							}
						},
					});
					return;
				}
				if (typeof window === 'undefined' || !window.__enableNetworkFormActions) {
					return;
				}
				if (submitter && typeof submitter.getAttribute === 'function') {
					const name = submitter.getAttribute('name');
					if (name && !formData.has(name)) {
						formData.append(name, submitter.getAttribute('value') ?? '');
					}
				}
				let result;
				try {
					const response = await fetch(action.toString(), {
						method: 'POST',
						headers: {
							accept: 'application/json',
							'x-sveltekit-action': 'true',
						},
						body: formData,
					});
					const text = await response.text();
					let parsed = null;
					try {
						parsed = text ? deserialize(text) : null;
					} catch {
						parsed = null;
					}
					if (parsed && typeof parsed === 'object' && typeof parsed.type === 'string') {
						result = {
							...parsed,
							status: typeof parsed.status === 'number' ? parsed.status : response.status,
						};
					} else if (response.ok) {
						result = { type: 'success', status: response.status, data: parsed ?? {} };
					} else if (response.status === 413) {
						result = {
							type: 'error',
							status: 413,
							error: parsed && typeof parsed === 'object' ? parsed : { message: text || 'Payload Too Large' },
						};
					} else {
						result = {
							type: 'failure',
							status: response.status,
							data: parsed && typeof parsed === 'object' ? parsed : { message: text || 'Request failed' },
						};
					}
				} catch (err) {
					result = {
						type: 'error',
						status: 500,
						error: { message: err instanceof Error ? err.message : String(err) },
					};
				}
				const runUpdate = async (opts) => {
					if (opts?.reset !== false && typeof formElement.reset === 'function') {
						formElement.reset();
					}
					await applyAction(result);
				};
				if (typeof callback === 'function') {
					await callback({
						action,
						formData,
						formElement,
						result,
						update: runUpdate,
					});
				} else {
					await runUpdate({ reset: true });
				}
			};
			formElement.addEventListener('submit', handleSubmit);
			return {
				destroy() {
					formElement.removeEventListener('submit', handleSubmit);
				},
			};
		}
	`,
};

const NON_DEFAULT_SKELETON_THEME_RE =
	/^@skeletonlabs\/skeleton\/themes\/(?!cerberus(?:$|\?))[a-z0-9-]+$/;

const ROOT_LAYOUT_HOST_VIRTUAL_ID = '\0shim:root-layout-host.svelte';

export async function compileSvelteClientBundle(options: {
	entryFile: string;
	files: VirtualFiles;
	includeTailwindAndLayoutCss?: boolean;
	mountWithRootLayout?: boolean;
	layoutData?: Record<string, unknown>;
	plugins?: Plugin[];
}): Promise<{ js: string; css: string }> {
	resolveChromeBinary();
	const rootDir = process.cwd();
	const rootLayoutPath = join(rootDir, 'src/routes/+layout.svelte');
	const layoutCssPath = join(rootDir, 'src/routes/layout.css');
	const virtualMap = new Map<string, string>();
	for (const [relPath, code] of Object.entries(options.files)) {
		virtualMap.set(join(rootDir, relPath), code);
	}
	let entryAbsPath = join(rootDir, options.entryFile);
	if (options.mountWithRootLayout && options.entryFile.endsWith('.svelte')) {
		const wrappedEntryAbs = join(rootDir, 'src/routes/__virtual_root_layout_auto_entry.ts');
		virtualMap.set(
			wrappedEntryAbs,
			`
				import { mount } from 'svelte';
				import RootLayoutHost from 'virtual:root-layout-host.svelte';
				import ChildEntry from ${JSON.stringify(entryAbsPath)};
				mount(RootLayoutHost, {
					target: document.getElementById('app')!,
					props: {
						component: ChildEntry,
						layoutData: ${JSON.stringify(options.layoutData ?? {})},
					},
				});
			`,
		);
		entryAbsPath = wrappedEntryAbs;
	}

	const rootLayoutHostCode = `
		<script lang="ts">
			import type { Component } from 'svelte';
			import RootLayout from ${JSON.stringify(rootLayoutPath)};
			let {
				component: Child,
				componentProps = {},
				layoutData = {},
			}: {
				component: Component<Record<string, unknown>>;
				componentProps?: Record<string, unknown>;
				layoutData?: Record<string, unknown>;
			} = $props();
			const mergedLayoutData = $derived({
				user: (componentProps?.data as { user?: unknown } | undefined)?.user ?? null,
				theme: 'cerberus',
				mode: 'system',
				themeColor: '#0f172a',
				themeCss: '',
				...layoutData,
			});
		</script>
		<RootLayout data={mergedLayoutData as never}>
			{#snippet children()}
				<Child {...componentProps} />
			{/snippet}
		</RootLayout>
	`;

	const virtualPlugin: Plugin = {
		name: 'bookward-virtual-svelte-dom-harness',
		enforce: 'pre',
		resolveId(source, importer) {
			if (source in SVELTEKIT_SHIM_IDS) {
				return SVELTEKIT_SHIM_IDS[source];
			}
			if (source === 'virtual:root-layout-host.svelte' || source === '$harness/root-layout-host.svelte') {
				return ROOT_LAYOUT_HOST_VIRTUAL_ID;
			}
			if (source === '#lib') {
				const tsIdx = join(rootDir, 'src/lib/index.ts');
				if (existsSync(tsIdx)) return tsIdx;
				return join(rootDir, 'src/lib/index.js');
			}
			if (source.startsWith('#lib/')) {
				const sub = source.slice('#lib/'.length);
				if (sub.endsWith('.svg')) {
					return '\0shim:svg';
				}
				const direct = join(rootDir, 'src/lib', sub);
				if (existsSync(direct)) return direct;
				if (sub.endsWith('.js')) {
					const tsPath = join(rootDir, 'src/lib', `${sub.slice(0, -3)}.ts`);
					if (existsSync(tsPath)) return tsPath;
				}
			}
			if (source.endsWith('.svg')) {
				return '\0shim:svg';
			}
			if (!options.includeTailwindAndLayoutCss) {
				if (
					source === layoutCssPath ||
					(source === './layout.css' && importer === rootLayoutPath)
				) {
					return '\0shim:empty-layout-css.css';
				}
			}
			if (
				source.endsWith('.css?raw') ||
				(NON_DEFAULT_SKELETON_THEME_RE.test(source) && !importer?.endsWith('.css'))
			) {
				return '\0shim:css-raw';
			}
			if (virtualMap.has(source)) {
				return source;
			}
			if (importer && source.startsWith('.')) {
				const importerDir = importer.slice(0, Math.max(0, importer.lastIndexOf('/')));
				const candidate = join(importerDir, source);
				if (virtualMap.has(candidate)) {
					return candidate;
				}
			}
			return null;
		},
		load(id) {
			if (id in SVELTEKIT_SHIMS_BY_ID) {
				return SVELTEKIT_SHIMS_BY_ID[id];
			}
			if (id === ROOT_LAYOUT_HOST_VIRTUAL_ID) {
				return rootLayoutHostCode;
			}
			if (id === '\0shim:svg') {
				return 'export default "data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27/%3E";';
			}
			if (id === '\0shim:empty-layout-css.css') {
				return '';
			}
			if (id === '\0shim:css-raw') {
				return 'export default "";';
			}
			const virtualCode = virtualMap.get(id);
			if (virtualCode !== undefined) {
				return virtualCode;
			}
			return null;
		},
	};

	const plugins: PluginOption[] = [
		virtualPlugin,
		...(options.includeTailwindAndLayoutCss ? tailwindcss() : []),
		svelte({
			compilerOptions: {
				dev: false,
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true,
			},
		}),
		...(options.plugins ?? []),
	];

	const result = await build({
		root: rootDir,
		configFile: false,
		logLevel: 'silent',
		plugins,
		resolve: {
			conditions: ['browser', 'import', 'module', 'default'],
		},
		build: {
			write: false,
			minify: false,
			target: 'esnext',
			rollupOptions: {
				input: entryAbsPath,
				output: {
					format: 'iife',
					name: '__BookwardTestBundle',
				},
			},
		},
	});

	const outputs = Array.isArray(result) ? result : [result];
	let js = '';
	let css = '';
	for (const output of outputs) {
		if (!('output' in output)) continue;
		for (const chunk of (output as Rollup.RollupOutput).output) {
			if (chunk.type === 'chunk') {
				js += `${chunk.code}\n`;
			} else if (typeof chunk.fileName === 'string' && chunk.fileName.endsWith('.css')) {
				css += `${String(chunk.source)}\n`;
			}
		}
	}
	return { js, css };
}

type CdpMessage = {
	id?: number;
	sessionId?: string;
	method?: string;
	params?: Record<string, unknown>;
	result?: Record<string, unknown>;
	error?: { code?: number; message?: string };
};

export type AxSummary = {
	role: string;
	name: string;
	description: string;
	checked?: string;
	pressed?: string;
	selected?: boolean;
	expanded?: boolean;
};

export type PausedFetchRequest = {
	requestId: string;
	url: URL;
	rawUrl: string;
	method: string;
	headers: Record<string, string>;
	postData?: string;
	resourceType?: string;
};

export type PausedFetchResponse = {
	status?: number;
	headers?: Record<string, string | undefined> | Array<{ name: string; value: string }>;
	body?: string | Uint8Array;
	errorReason?:
		| 'Failed'
		| 'Aborted'
		| 'TimedOut'
		| 'AccessDenied'
		| 'ConnectionClosed'
		| 'ConnectionReset'
		| 'ConnectionRefused'
		| 'InternetDisconnected';
};

export type FetchRequestHandler = (
	request: PausedFetchRequest,
) => PausedFetchResponse | null | undefined | Promise<PausedFetchResponse | null | undefined>;

export class CdpBrowserSession {
	private proc: ChildProcess;
	private pipeWrite: Writable;
	private closeProcess: () => Promise<void>;
	private nextId = 1;
	private pending = new Map<
		number,
		{ resolve: (value: Record<string, unknown>) => void; reject: (err: Error) => void }
	>();
	private listeners = new Map<string, Set<(params: Record<string, unknown>) => void>>();
	private sessionId = '';
	private terminalError: Error | null = null;
	private requestHandler: FetchRequestHandler | null = null;

	private constructor(
		proc: ChildProcess,
		pipeWrite: Writable,
		pipeRead: Readable,
		closeProcess: () => Promise<void>,
	) {
		this.proc = proc;
		this.pipeWrite = pipeWrite;
		this.closeProcess = closeProcess;

		pipeWrite.on('error', () => {});
		pipeRead.on('error', () => {});

		let buffer = '';
		pipeRead.setEncoding('utf8');
		pipeRead.on('data', (chunk: string) => {
			buffer += chunk;
			let nullIdx = buffer.indexOf('\0');
			while (nullIdx !== -1) {
				const raw = buffer.slice(0, nullIdx);
				buffer = buffer.slice(nullIdx + 1);
				if (raw.trim()) {
					this.handleMessage(JSON.parse(raw) as CdpMessage);
				}
				nullIdx = buffer.indexOf('\0');
			}
		});

		const rejectPending = (err: Error) => {
			this.terminalError ??= err;
			for (const [, waiter] of this.pending) {
				waiter.reject(this.terminalError);
			}
			this.pending.clear();
		};
		proc.on('error', (err) => {
			rejectPending(new Error(`Chrome process error: ${err.message}`));
		});
		proc.on('exit', () => {
			rejectPending(new Error('Chrome process exited unexpectedly'));
		});
	}

	static async launch(
		viewport = { width: 1280, height: 900 },
		options: { forceReducedMotion?: boolean; onRequest?: FetchRequestHandler } = {},
	): Promise<CdpBrowserSession> {
		const chromeBin = resolveChromeBinary();
		const { proc, close } = spawnIsolatedChrome({
			binary: chromeBin,
			profilePrefix: 'bookward-dom-harness-',
			args: [
				'--headless',
				'--disable-background-networking',
				...(options.forceReducedMotion === false ? [] : ['--force-prefers-reduced-motion']),
				'--remote-debugging-pipe',
				'about:blank',
			],
			stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'],
		});
		const pipeWrite = proc.stdio[3] as Writable;
		const pipeRead = proc.stdio[4] as Readable;
		const session = new CdpBrowserSession(proc, pipeWrite, pipeRead, close);
		if (options.onRequest) {
			session.setRequestHandler(options.onRequest);
		}
		try {
			await session.init(viewport);
			return session;
		} catch (err) {
			await session.close();
			throw err;
		}
	}

	setRequestHandler(handler: FetchRequestHandler | null) {
		this.requestHandler = handler;
	}

	private handleMessage(msg: CdpMessage) {
		if (typeof msg.id === 'number') {
			const waiter = this.pending.get(msg.id);
			if (!waiter) return;
			this.pending.delete(msg.id);
			if (msg.error) {
				waiter.reject(new Error(msg.error.message ?? 'CDP command failed'));
			} else {
				waiter.resolve(msg.result ?? {});
			}
			return;
		}
		if (msg.method) {
			const handlers = this.listeners.get(msg.method);
			if (handlers) {
				for (const fn of handlers) {
					fn(msg.params ?? {});
				}
			}
		}
	}

	private on(method: string, handler: (params: Record<string, unknown>) => void) {
		if (!this.listeners.has(method)) {
			this.listeners.set(method, new Set());
		}
		this.listeners.get(method)!.add(handler);
	}

	async send(
		method: string,
		params: Record<string, unknown> = {},
		useSession = true,
	): Promise<Record<string, unknown>> {
		if (this.terminalError || this.proc.exitCode !== null || this.proc.signalCode !== null) {
			return Promise.reject(
				this.terminalError ?? new Error('Chrome process exited unexpectedly'),
			);
		}
		const id = this.nextId++;
		const payload: Record<string, unknown> = { id, method, params };
		if (useSession && this.sessionId) {
			payload.sessionId = this.sessionId;
		}
		return new Promise((resolve, reject) => {
			this.pending.set(id, { resolve, reject });
			this.pipeWrite.write(`${JSON.stringify(payload)}\0`, (err) => {
				if (err) {
					const waiter = this.pending.get(id);
					if (waiter) {
						this.pending.delete(id);
						waiter.reject(
							this.terminalError ??
								new Error(`Chrome process exited unexpectedly (${err.message})`),
						);
					}
				}
			});
		});
	}

	private async init(viewport: { width: number; height: number }) {
		const created = await this.send(
			'Target.createTarget',
			{ url: 'about:blank' },
			false,
		);
		const attached = await this.send(
			'Target.attachToTarget',
			{ targetId: created.targetId, flatten: true },
			false,
		);
		this.sessionId = String(attached.sessionId);

		this.on('Fetch.requestPaused', (params) => {
			void (async () => {
				const requestId = String(params.requestId ?? '');
				const request = (params.request ?? {}) as {
					url?: string;
					method?: string;
					headers?: Record<string, string>;
					postData?: string;
				};
				const rawUrl = String(request.url ?? '');
				const method = String(request.method ?? 'GET').toUpperCase();
				const isRootDoc =
					method === 'GET' &&
					(rawUrl === 'http://bookward.test/' || rawUrl === 'http://bookward.test');

				if (this.requestHandler && !isRootDoc) {
					let parsedUrl: URL;
					try {
						parsedUrl = new URL(rawUrl, 'http://bookward.test/');
					} catch {
						parsedUrl = new URL('http://bookward.test/');
					}
					const custom = await this.requestHandler({
						requestId,
						url: parsedUrl,
						rawUrl,
						method,
						headers: request.headers ?? {},
						postData: request.postData,
						resourceType:
							typeof params.resourceType === 'string' ? params.resourceType : undefined,
					});
					if (custom) {
						if (custom.errorReason) {
							await this.send('Fetch.failRequest', {
								requestId,
								errorReason: custom.errorReason,
							}).catch(() => {});
							return;
						}
						const responseHeaders = Array.isArray(custom.headers)
							? [...custom.headers]
							: Object.entries(custom.headers ?? {}).flatMap(([name, value]) =>
									value === undefined ? [] : [{ name, value }],
								);
						if (
							!responseHeaders.some(
								(header) => header.name.toLowerCase() === 'content-type',
							)
						) {
							responseHeaders.push({
								name: 'content-type',
								value: 'application/json; charset=utf-8',
							});
						}
						const bodyBuffer =
							custom.body instanceof Uint8Array
								? Buffer.from(custom.body)
								: Buffer.from(custom.body ?? '', 'utf8');
						await this.send('Fetch.fulfillRequest', {
							requestId,
							responseCode: custom.status ?? 200,
							responseHeaders,
							body: bodyBuffer.toString('base64'),
						}).catch(() => {});
						return;
					}
				}

				const body = isRootDoc
					? '<!doctype html><html lang="en"><head><meta charset="utf-8"><style>.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border-width:0}</style></head><body><div id="app"></div></body></html>'
					: '{}';
				const contentType = isRootDoc
					? 'text/html; charset=utf-8'
					: 'application/json; charset=utf-8';
				await this.send('Fetch.fulfillRequest', {
					requestId,
					responseCode: 200,
					responseHeaders: [{ name: 'content-type', value: contentType }],
					body: Buffer.from(body, 'utf8').toString('base64'),
				}).catch(() => {});
			})();
		});

		await this.send('Fetch.enable', {
			patterns: [{ urlPattern: 'http://bookward.test*' }, { urlPattern: 'https://*' }],
		});
		await this.send('Page.enable');
		await this.send('Runtime.enable');
		await this.send('DOM.enable');
		await this.send('Accessibility.enable');
		await this.setViewport(viewport.width, viewport.height);
	}

	async setViewport(width: number, height: number) {
		await this.send('Emulation.setDeviceMetricsOverride', {
			width,
			height,
			deviceScaleFactor: 1,
			mobile: width < 640,
		});
	}

	async loadBundle(bundle: { js: string; css: string }) {
		await this.send('Page.navigate', { url: 'http://bookward.test/' });
		await this.evaluate(`
			new Promise((resolve) => {
				if (document.readyState === 'complete' || document.readyState === 'interactive') {
					resolve(true);
				} else {
					window.addEventListener('DOMContentLoaded', () => resolve(true), { once: true });
				}
			})
		`);
		if (bundle.css) {
			await this.evaluate(`
				(() => {
					const style = document.createElement('style');
					style.textContent = ${JSON.stringify(bundle.css)};
					document.head.appendChild(style);
				})()
			`);
		}
		await this.evaluate(bundle.js);
	}

	async evaluate<T = unknown>(expression: string): Promise<T> {
		const res = await this.send('Runtime.evaluate', {
			expression,
			awaitPromise: true,
			returnByValue: true,
		});
		if (res.exceptionDetails) {
			const details = res.exceptionDetails as {
				text?: string;
				exception?: { description?: string };
			};
			throw new Error(
				details.exception?.description ?? details.text ?? 'Runtime.evaluate failed',
			);
		}
		const resultObj = (res.result ?? {}) as { value?: T };
		return resultObj.value as T;
	}

	async mouseClickAt(x: number, y: number) {
		await this.send('Input.dispatchMouseEvent', {
			type: 'mousePressed',
			x,
			y,
			button: 'left',
			clickCount: 1,
		});
		await this.send('Input.dispatchMouseEvent', {
			type: 'mouseReleased',
			x,
			y,
			button: 'left',
			clickCount: 1,
		});
	}

	async pressKey(
		key: 'Tab' | 'Enter' | ' ' | 'Escape' | 'ArrowRight' | 'ArrowLeft' | 'Home' | 'End',
		options: { shiftKey?: boolean } = {},
	) {
		const keyMap: Record<
			'Tab' | 'Enter' | ' ' | 'Escape' | 'ArrowRight' | 'ArrowLeft' | 'Home' | 'End',
			{ code: string; vk: number; text?: string }
		> = {
			Tab: { code: 'Tab', vk: 9 },
			Enter: { code: 'Enter', vk: 13, text: '\r' },
			' ': { code: 'Space', vk: 32, text: ' ' },
			Escape: { code: 'Escape', vk: 27 },
			ArrowRight: { code: 'ArrowRight', vk: 39 },
			ArrowLeft: { code: 'ArrowLeft', vk: 37 },
			Home: { code: 'Home', vk: 36 },
			End: { code: 'End', vk: 35 },
		};
		const spec = keyMap[key];
		const modifiers = options.shiftKey ? 8 : 0;
		await this.send('Input.dispatchKeyEvent', {
			type: 'keyDown',
			key,
			code: spec.code,
			windowsVirtualKeyCode: spec.vk,
			nativeVirtualKeyCode: spec.vk,
			modifiers,
			...(spec.text ? { text: spec.text, unmodifiedText: spec.text } : {}),
		});
		await this.send('Input.dispatchKeyEvent', {
			type: 'keyUp',
			key,
			code: spec.code,
			windowsVirtualKeyCode: spec.vk,
			nativeVirtualKeyCode: spec.vk,
			modifiers,
		});
	}

	async captureScreenshot(): Promise<Buffer> {
		const shot = (await this.send('Page.captureScreenshot', { format: 'png' })) as {
			data?: string;
		};
		return Buffer.from(String(shot.data ?? ''), 'base64');
	}

	async getAxSummary(selector: string): Promise<AxSummary> {
		const doc = (await this.send('DOM.getDocument', { depth: 0 })) as {
			root: { nodeId: number };
		};
		const queried = (await this.send('DOM.querySelector', {
			nodeId: doc.root.nodeId,
			selector,
		})) as { nodeId: number };
		if (!queried.nodeId) {
			throw new Error(`Selector not found in DOM: ${selector}`);
		}
		const ax = (await this.send('Accessibility.getPartialAXTree', {
			nodeId: queried.nodeId,
			fetchRelatives: false,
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
		if (!target) {
			throw new Error(`No AX node returned for selector: ${selector}`);
		}
		const checkedProp = target.properties?.find((p) => p.name === 'checked')?.value?.value;
		const pressedProp = target.properties?.find((p) => p.name === 'pressed')?.value?.value;
		const selectedProp = target.properties?.find((p) => p.name === 'selected')?.value?.value;
		const expandedProp = target.properties?.find((p) => p.name === 'expanded')?.value?.value;
		return {
			role: String(target.role?.value ?? ''),
			name: String(target.name?.value ?? ''),
			description: String(target.description?.value ?? ''),
			...(checkedProp !== undefined ? { checked: String(checkedProp) } : {}),
			...(pressedProp !== undefined ? { pressed: String(pressedProp) } : {}),
			...(typeof selectedProp === 'boolean' ? { selected: selectedProp } : {}),
			...(typeof expandedProp === 'boolean' ? { expanded: expandedProp } : {}),
		};
	}

	async close() {
		this.terminalError ??= new Error('CDP session closed');
		for (const [, waiter] of this.pending) {
			waiter.reject(this.terminalError);
		}
		this.pending.clear();
		await this.closeProcess();
	}
}
